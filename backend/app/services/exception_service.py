"""What reviewers do with exceptions: list, look at the evidence, approve, reject and reopen."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass

from sqlalchemy import Select, case, func, select
from sqlalchemy.orm import Session

from app.db import Database
from app.engines.types import Severity, SubjectType
from app.errors import ApiError, ErrorCode, not_found
from app.models import Batch, Document, ExceptionRecord, ExceptionStatus, MatchGroup
from app.repositories import jobs
from app.repositories.paging import PageRequest, fetch_page
from app.schemas.common import Page
from app.schemas.exceptions import ExceptionRow
from app.schemas.matching import ExceptionDetail
from app.services import findings, statuses
from app.services import settings as settings_service
from app.services.audit import Action, Actor
from app.services.batches import get_or_404 as get_batch
from app.services.batches import require_not_closed
from app.services.document_views import document_out
from app.services.events import Change, EventHub
from app.services.exception_views import exception_rows, subject_documents
from app.services.match_views import match_outs
from app.services.record_views import (
    invoice_rows,
    load_invoices,
    load_receipts,
    load_transactions,
    receipt_rows,
    transaction_rows,
)
from app.timeutil import utc_now

RULE_DESCRIPTIONS = {
    "DUP-1": "Two invoices of the same supplier carry the same invoice number.",
    "DUP-2": "Two invoices of the same supplier have the same total and date but different or "
    "missing numbers.",
    "DUP-3": "Two invoices of the same supplier and total have numbers that differ in one "
    "character, which can be a reading error.",
    "DUP-4": "Two different files contain almost the same text.",
    "SUS-1": "Two payments of the same amount to the same counterparty within a few days.",
    "SUS-2": "The payment is dated before the invoice.",
    "SUS-3": "A large round amount that matches no invoice.",
    "SUS-4": "A payment to a counterparty that appears on no invoice of the batch.",
    "SUS-5": "The amount is far from what this supplier usually charges.",
    "SUS-6": "A further payment names an invoice that is already fully paid.",
    "SUS-7": "The payment is larger than the invoice total.",
    "AMT-1": "The payments of a match do not add up to what its invoices still owe.",
    "ARI-1": "The invoice's subtotal, tax, total or line items do not add up.",
    "ARI-2": "The statement's balances do not agree with its transactions.",
    "MIS-1": "An invoice that is due has no payment.",
    "MIS-2": "A payment to a supplier-like counterparty has no invoice.",
    "MIS-3": "A reconciled payment has no receipt, and receipts are expected.",
    "DOC-1": "Some values of the document could not be read with confidence.",
    "DOC-2": "The document could not be read.",
    "DAT-1": "A date is implausible, or the due date is before the invoice date.",
    "CUR-1": "The document is in another currency than the batch.",
}
_SEVERITY_ORDER = case(
    (ExceptionRecord.severity == Severity.HIGH, 0),
    (ExceptionRecord.severity == Severity.MEDIUM, 1),
    else_=2,
)


@dataclass(frozen=True, slots=True)
class ExceptionFilter:
    types: Collection[str] = ()
    severities: Collection[Severity] = ()
    statuses: Collection[ExceptionStatus] = ()
    search: str = ""


class ExceptionService:
    def __init__(self, db: Database, events: EventHub) -> None:
        self._db = db
        self._events = events

    def list_exceptions(
        self, batch_id: int, paging: PageRequest, wanted: ExceptionFilter
    ) -> Page[ExceptionRow]:
        with self._db.read() as session:
            get_batch(session, batch_id)
            records, total = fetch_page(session, exception_query(batch_id, wanted), paging)
            items = exception_rows(session, records)
        return Page(items=items, page=paging.page, page_size=paging.page_size, total=total)

    def get_exception(self, exception_id: int) -> ExceptionDetail:
        with self._db.read() as session:
            return _detail(session, _get_or_404(session, exception_id))

    def approve(self, actor: Actor, exception_id: int, note: str) -> ExceptionDetail:
        return self._decide_one(actor, exception_id, ExceptionStatus.APPROVED, note)

    def reject(self, actor: Actor, exception_id: int, note: str) -> ExceptionDetail:
        return self._decide_one(actor, exception_id, ExceptionStatus.REJECTED, note)

    def reopen(self, actor: Actor, exception_id: int, note: str) -> ExceptionDetail:
        with self._db.write() as session:
            record = _get_or_404(session, exception_id)
            batch = session.get_one(Batch, record.batch_id)
            require_not_closed(batch)
            if record.status not in (ExceptionStatus.APPROVED, ExceptionStatus.REJECTED):
                raise ApiError(
                    ErrorCode.INVALID_STATE_TRANSITION,
                    "Only an approved or rejected exception can be reopened.",
                )
            before = findings.snapshot(record)
            record.status = ExceptionStatus.OPEN.value
            record.resolution_note = None
            record.resolved_by = None
            record.resolved_at = None
            session.flush()
            findings.record_change(
                session, record, Action.EXCEPTION_REOPENED, actor, before, {"note": note}
            )
            # If the condition is gone meanwhile, the system resolves it at once.
            self._after_decision(session, batch)
            return _detail(session, record)

    def decide(
        self, actor: Actor, batch_id: int, ids: Sequence[int], decision: str, note: str
    ) -> int:
        """All of them or none."""
        status = ExceptionStatus.APPROVED if decision == "APPROVE" else ExceptionStatus.REJECTED
        wanted = sorted(set(ids))
        with self._db.write() as session:
            batch = get_batch(session, batch_id)
            require_not_closed(batch)
            records = list(
                session.scalars(
                    select(ExceptionRecord).where(
                        ExceptionRecord.batch_id == batch_id, ExceptionRecord.id.in_(wanted)
                    )
                )
            )
            if len(records) != len(wanted):
                raise not_found("Exception")
            for record in records:
                _set_decision(session, record, actor, status, note)
            self._after_decision(session, batch)
            return len(records)

    def _decide_one(
        self, actor: Actor, exception_id: int, status: ExceptionStatus, note: str
    ) -> ExceptionDetail:
        with self._db.write() as session:
            record = _get_or_404(session, exception_id)
            batch = session.get_one(Batch, record.batch_id)
            require_not_closed(batch)
            _set_decision(session, record, actor, status, note)
            self._after_decision(session, batch)
            return _detail(session, record)

    def _after_decision(self, session: Session, batch: Batch) -> None:
        statuses.recompute_statuses(session, batch.id, settings_service.load(session))
        findings.validate_batch(session, batch)
        self._events.announce(session, Change(batch.id))


def _set_decision(
    session: Session, record: ExceptionRecord, actor: Actor, status: ExceptionStatus, note: str
) -> None:
    if record.status != ExceptionStatus.OPEN:
        raise ApiError(
            ErrorCode.INVALID_STATE_TRANSITION,
            "Only an open exception can be decided. Reopen it first to decide again.",
        )
    before = findings.snapshot(record)
    record.status = status.value
    record.resolution_note = note
    record.resolved_by = actor.user_id
    record.resolved_at = utc_now()
    session.flush()
    action = (
        Action.EXCEPTION_APPROVED
        if status is ExceptionStatus.APPROVED
        else Action.EXCEPTION_REJECTED
    )
    findings.record_change(session, record, action, actor, before)


def _get_or_404(session: Session, exception_id: int) -> ExceptionRecord:
    record = session.get(ExceptionRecord, exception_id)
    if record is None:
        raise not_found("Exception")
    return record


def exception_query(batch_id: int, wanted: ExceptionFilter) -> Select[tuple[ExceptionRecord]]:
    query = select(ExceptionRecord).where(ExceptionRecord.batch_id == batch_id)
    if wanted.types:
        query = query.where(ExceptionRecord.exception_type.in_(wanted.types))
    if wanted.severities:
        query = query.where(ExceptionRecord.severity.in_(wanted.severities))
    if wanted.statuses:
        query = query.where(ExceptionRecord.status.in_(wanted.statuses))
    if wanted.search:
        message = func.json_extract(ExceptionRecord.details_json, "$.message")
        query = query.where(message.icontains(wanted.search, autoescape=True))
    open_first = case((ExceptionRecord.status == ExceptionStatus.OPEN, 0), else_=1)
    return query.order_by(open_first, _SEVERITY_ORDER, ExceptionRecord.id.desc())


def _detail(session: Session, record: ExceptionRecord) -> ExceptionDetail:
    row = exception_rows(session, [record])[0]
    subjects = [(record.entity_type, record.entity_id)]
    if record.related_entity_type is not None and record.related_entity_id is not None:
        subjects.append((record.related_entity_type, record.related_entity_id))
    wanted: dict[str, list[int]] = {kind: [] for kind in SubjectType}
    for kind, number in subjects:
        wanted[kind].append(number)

    groups = [
        group
        for number in wanted[SubjectType.MATCH_GROUP]
        if (group := session.get(MatchGroup, number)) is not None
    ]
    match = match_outs(session, groups[:1])[0] if groups else None
    invoices = invoice_rows(
        session, list(load_invoices(session, wanted[SubjectType.INVOICE]).values())
    )
    receipts = receipt_rows(list(load_receipts(session, wanted[SubjectType.RECEIPT]).values()))
    lines = transaction_rows(
        session,
        list(load_transactions(session, wanted[SubjectType.BANK_TRANSACTION]).values()),
    )
    document_ids = set(subject_documents(session, subjects).values())
    if match is not None:
        document_ids |= {item.document_id for item in match.invoices}
        document_ids |= {item.document_id for item in match.transactions}
        document_ids |= {item.document_id for item in match.receipts}
    documents = (
        list(
            session.scalars(
                select(Document).where(Document.id.in_(document_ids)).order_by(Document.id)
            )
        )
        if document_ids
        else []
    )
    active = jobs.active_by_document(session, record.batch_id)
    return ExceptionDetail(
        **dict(row),
        evidence=findings.evidence_of(record),
        rule_description=RULE_DESCRIPTIONS.get(record.rule_code, ""),
        documents=[document_out(document, active.get(document.id)) for document in documents],
        invoices=invoices,
        receipts=receipts,
        transactions=lines,
        match=match,
    )
