"""Figures of a batch for its overview, read in one snapshot so that they agree with each other."""

import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import Database
from app.engines.types import MatchStatus
from app.models import (
    BankTransaction,
    Batch,
    DocStatus,
    DocType,
    Document,
    ExceptionRecord,
    ExceptionStatus,
    Invoice,
    MatchGroup,
    MatchGroupItem,
    MatchingRun,
    MatchingRunStatus,
    Receipt,
    ReconciliationStatus,
    TransactionSource,
)
from app.pipelines.normalise import minor_to_text
from app.schemas.matching import (
    BatchSummary,
    DocumentSummary,
    ExceptionSummary,
    InvoiceSummary,
    MatchingRunOut,
    MatchingSummary,
    MatchSummary,
    ReceiptSummary,
    RunStats,
    TransactionSummary,
)
from app.services.batches import get_or_404 as get_batch
from app.services.exception_views import users_by_id
from app.services.facts import ALLOCATING
from app.services.job_queue import JobQueue, to_schema

_IN_PROGRESS = (DocStatus.UPLOADED, DocStatus.QUEUED, DocStatus.OCR_RUNNING, DocStatus.EXTRACTING)
# Both wait for a person.
_NEEDS_REVIEW = (DocStatus.NEEDS_REVIEW, DocStatus.MAPPING_REQUIRED)


class SummaryService:
    def __init__(self, db: Database, queue: JobQueue) -> None:
        self._db = db
        self._queue = queue

    def summary(self, batch_id: int) -> BatchSummary:
        with self._db.read() as session:
            return batch_summary(session, self._queue, get_batch(session, batch_id))


def batch_summary(session: Session, queue: JobQueue, batch: Batch) -> BatchSummary:
    """Also what exports show, so that their figures equal the overview's."""
    job = queue.active_batch_job(session, batch.id)
    return BatchSummary(
        documents=_documents(session, batch.id),
        invoices=_invoices(session, batch),
        transactions=_transactions(session, batch.id),
        receipts=_receipts(session, batch.id),
        matches=_matches(session, batch.id),
        exceptions=_exceptions(session, batch.id),
        matching=MatchingSummary(
            last_run=last_run(session, batch.id),
            is_stale=is_stale(session, batch),
            job=to_schema(job) if job else None,
        ),
    )


def _counts(session: Session, column: Any, *conditions: Any) -> dict[Any, int]:
    query = select(column, func.count()).where(*conditions).group_by(column)
    return dict(session.execute(query).tuples().all())


def _documents(session: Session, batch_id: int) -> DocumentSummary:
    by_status = _counts(session, Document.status, Document.batch_id == batch_id)
    by_type = _counts(session, Document.doc_type, Document.batch_id == batch_id)
    return DocumentSummary(
        total=sum(by_status.values()),
        by_type={kind: by_type.get(kind, 0) for kind in DocType},
        needs_review=sum(by_status.get(status, 0) for status in _NEEDS_REVIEW),
        failed=by_status.get(DocStatus.FAILED, 0),
        in_progress=sum(by_status.get(status, 0) for status in _IN_PROGRESS),
    )


def _invoices(session: Session, batch: Batch) -> InvoiceSummary:
    by_status = _counts(session, Invoice.reconciliation_status, Invoice.batch_id == batch.id)
    # Amounts in other currencies cannot be added up.
    in_currency = (Invoice.batch_id == batch.id) & (
        Invoice.currency.is_(None) | (Invoice.currency == batch.currency)
    )
    total = session.scalar(
        select(func.coalesce(func.sum(Invoice.total_minor), 0)).where(in_currency)
    )
    reconciled = session.scalar(
        select(func.coalesce(func.sum(Invoice.total_minor), 0)).where(
            in_currency, Invoice.reconciliation_status == ReconciliationStatus.RECONCILED
        )
    )
    total_minor = int(total or 0)
    reconciled_minor = int(reconciled or 0)
    return InvoiceSummary(
        total=sum(by_status.values()),
        reconciled=by_status.get(ReconciliationStatus.RECONCILED, 0),
        suggested=by_status.get(ReconciliationStatus.SUGGESTED, 0),
        partially_matched=by_status.get(ReconciliationStatus.PARTIALLY_MATCHED, 0),
        unmatched=by_status.get(ReconciliationStatus.UNMATCHED, 0),
        total_minor=total_minor,
        total_amount=minor_to_text(total_minor),
        reconciled_minor=reconciled_minor,
        reconciled_amount=minor_to_text(reconciled_minor),
    )


def _transactions(session: Session, batch_id: int) -> TransactionSummary:
    rows = session.execute(
        select(
            BankTransaction.id,
            BankTransaction.source_type,
            BankTransaction.direction,
            BankTransaction.reconciliation_status,
            BankTransaction.cross_source_twin_id,
        ).where(BankTransaction.batch_id == batch_id)
    ).tuples()
    lines = list(rows)
    in_both = {line for line, _, _, _, twin in lines if twin is not None}
    in_both |= {twin for _, _, _, _, twin in lines if twin is not None}
    sources = {source for _, source, _, _, _ in lines}
    both_sources = sources >= {
        TransactionSource.BANK_STATEMENT,
        TransactionSource.TRANSACTION_LISTING,
    }
    counted = [line for line in lines if line[4] is None]
    status_of = [line[3] for line in counted]

    def only_in(source: TransactionSource) -> int:
        if not both_sources:
            return 0
        return sum(1 for line in lines if line[1] == source and line[0] not in in_both)

    return TransactionSummary(
        total=len(lines),
        debits=sum(1 for line in counted if line[2] == "DEBIT"),
        reconciled=status_of.count(ReconciliationStatus.RECONCILED),
        suggested=status_of.count(ReconciliationStatus.SUGGESTED),
        partially_matched=status_of.count(ReconciliationStatus.PARTIALLY_MATCHED),
        unmatched_debits=sum(
            1
            for line in counted
            if line[2] == "DEBIT" and line[3] == ReconciliationStatus.UNMATCHED
        ),
        twins=len(lines) - len(counted),
        only_in_statement=only_in(TransactionSource.BANK_STATEMENT),
        only_in_listing=only_in(TransactionSource.TRANSACTION_LISTING),
    )


def _receipts(session: Session, batch_id: int) -> ReceiptSummary:
    total = session.scalar(select(func.count()).where(Receipt.batch_id == batch_id)) or 0
    linked = session.scalar(
        select(func.count(func.distinct(MatchGroupItem.receipt_id)))
        .join(MatchGroup, MatchGroup.id == MatchGroupItem.match_group_id)
        .where(MatchGroup.batch_id == batch_id, MatchGroup.status.in_(ALLOCATING))
    )
    return ReceiptSummary(total=total, linked=linked or 0)


def _matches(session: Session, batch_id: int) -> MatchSummary:
    by_status = _counts(session, MatchGroup.status, MatchGroup.batch_id == batch_id)
    return MatchSummary(
        auto_matched=by_status.get(MatchStatus.AUTO_MATCHED, 0),
        approved=by_status.get(MatchStatus.APPROVED, 0),
        suggested=by_status.get(MatchStatus.SUGGESTED, 0),
        rejected=by_status.get(MatchStatus.REJECTED, 0),
    )


def _exceptions(session: Session, batch_id: int) -> ExceptionSummary:
    is_open = (ExceptionRecord.batch_id == batch_id) & (
        ExceptionRecord.status == ExceptionStatus.OPEN
    )
    by_type = _counts(session, ExceptionRecord.exception_type, is_open)
    by_severity = _counts(session, ExceptionRecord.severity, is_open)
    return ExceptionSummary(open=sum(by_type.values()), by_type=by_type, by_severity=by_severity)


def last_run(session: Session, batch_id: int) -> MatchingRunOut | None:
    run = session.scalar(
        select(MatchingRun)
        .where(MatchingRun.batch_id == batch_id)
        .order_by(MatchingRun.id.desc())
        .limit(1)
    )
    if run is None:
        return None
    users = users_by_id(session, [run.started_by])
    return MatchingRunOut(
        id=run.id,
        status=MatchingRunStatus(run.status),
        started_by=users.get(run.started_by) if run.started_by else None,
        started_at=run.started_at,
        finished_at=run.finished_at,
        stats=_stats(run.stats_json),
    )


def _stats(stored: str | None) -> RunStats | None:
    if not stored:
        return None
    try:
        return RunStats.model_validate(json.loads(stored))
    except ValueError:
        return None  # A failed run has only some of the figures.


def is_stale(session: Session, batch: Batch) -> bool:
    """The data changed after the last successful matching run."""
    version = session.scalar(
        select(MatchingRun.data_version)
        .where(MatchingRun.batch_id == batch.id, MatchingRun.status == MatchingRunStatus.SUCCEEDED)
        .order_by(MatchingRun.id.desc())
        .limit(1)
    )
    return version is not None and version != batch.data_version
