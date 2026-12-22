"""Turns findings of the validation engine into exceptions and keeps their life cycle.

A new finding is stored as OPEN. An OPEN exception that is no longer found is RESOLVED by the
system. A decided one keeps its decision while its evidence stays the same; a finding with other
evidence, or one whose exception was RESOLVED, opens it again.
"""

import json
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Select, delete, or_, select
from sqlalchemy.orm import Session

from app.engines import validation as rules
from app.engines.types import Finding, MatchStatus, SubjectType
from app.models import (
    BankTransaction,
    Batch,
    Document,
    ExceptionRecord,
    ExceptionStatus,
    Invoice,
    MatchGroup,
    MatchingRun,
    MatchingRunStatus,
    Receipt,
)
from app.repositories.audit import next_entity_id
from app.services import audit, facts
from app.services import settings as settings_service
from app.services.audit import SYSTEM, Action, Actor, EntityType
from app.timeutil import utc_now

DUP_4 = "DUP-4"
_DECIDED = (ExceptionStatus.APPROVED, ExceptionStatus.REJECTED)


@dataclass(frozen=True, slots=True)
class Justification:
    """A note a person gave when approving a match that fails a gate. It also accepts the match's
    AMOUNT_MISMATCH exception (contract, section 7).
    """

    user_id: int
    note: str
    # Also when the exception is already OPEN, i.e. at the moment of approval.
    applies_to_open: bool = False


@dataclass(slots=True)
class Outcome:
    raised: int = 0
    resolved: int = 0
    reopened: int = 0
    entries: list[audit.Entry] = field(default_factory=list)


def details_of(record: ExceptionRecord) -> dict[str, Any]:
    content: dict[str, Any] = json.loads(record.details_json)
    return content


def message_of(record: ExceptionRecord) -> str:
    return str(details_of(record).get("message", ""))


def evidence_of(record: ExceptionRecord) -> dict[str, Any]:
    evidence = details_of(record).get("evidence")
    return evidence if isinstance(evidence, dict) else {}


def _details(finding: Finding) -> str:
    return json.dumps(
        {"message": finding.message, "evidence": dict(finding.evidence)},
        ensure_ascii=False,
        sort_keys=True,
    )


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def snapshot(record: ExceptionRecord) -> dict[str, Any]:
    return {
        "status": record.status,
        "exception_type": record.exception_type,
        "rule_code": record.rule_code,
        "severity": record.severity,
        "entity_type": record.entity_type,
        "entity_id": record.entity_id,
        "related_entity_type": record.related_entity_type,
        "related_entity_id": record.related_entity_id,
        "message": message_of(record),
        "evidence": evidence_of(record),
        "resolution_note": record.resolution_note,
        "resolved_by": record.resolved_by,
    }


def store_findings(
    session: Session,
    batch_id: int,
    found: Iterable[Finding],
    *,
    in_scope: Callable[[ExceptionRecord], bool],
    justified: Mapping[int, Justification] | None = None,
) -> Outcome:
    """Bring the stored exceptions in line with ``found``. Only stored exceptions ``in_scope``
    were looked for, so only they can be resolved for not being found.
    """
    findings = {finding.dedupe_key: finding for finding in found}
    stored = {
        record.dedupe_key: record
        for record in session.scalars(
            select(ExceptionRecord).where(ExceptionRecord.batch_id == batch_id)
        )
    }
    outcome = Outcome()
    now = utc_now()
    new: list[ExceptionRecord] = []
    for key, finding in findings.items():
        record = stored.get(key)
        if record is None:
            record = _new(batch_id, finding, now)
            new.append(record)
            continue
        _found_again(record, finding, outcome)

    if new:
        first = next_entity_id(session, ExceptionRecord, EntityType.EXCEPTION)
        for number, record in enumerate(new, first):
            record.id = number
        session.add_all(new)
        session.flush()
        for record in new:
            outcome.raised += 1
            outcome.entries.append(
                audit.Entry(
                    SYSTEM,
                    Action.EXCEPTION_RAISED,
                    EntityType.EXCEPTION,
                    record.id,
                    batch_id,
                    after=snapshot(record),
                    metadata={"dedupe_key": record.dedupe_key},
                )
            )

    for key, record in stored.items():
        if key in findings or record.status != ExceptionStatus.OPEN or not in_scope(record):
            continue
        before = snapshot(record)
        record.status = ExceptionStatus.RESOLVED.value
        record.resolved_by = None
        record.resolved_at = now
        record.resolution_note = None
        outcome.resolved += 1
        outcome.entries.append(_change(record, Action.EXCEPTION_RESOLVED, SYSTEM, before))

    for justification_target in _justifiable(new, stored, findings, justified or {}):
        record, justification = justification_target
        before = snapshot(record)
        record.status = ExceptionStatus.APPROVED.value
        record.resolution_note = justification.note
        record.resolved_by = justification.user_id
        record.resolved_at = now
        outcome.entries.append(
            _change(
                record,
                Action.EXCEPTION_APPROVED,
                Actor.user(justification.user_id),
                before,
                {"reason": "The justification given for the match accepts this difference."},
            )
        )
    session.flush()
    audit.record_many(session, outcome.entries)
    return outcome


def _new(batch_id: int, finding: Finding, now: str) -> ExceptionRecord:
    return ExceptionRecord(
        batch_id=batch_id,
        exception_type=finding.type.value,
        rule_code=finding.rule_code,
        severity=finding.severity.value,
        entity_type=finding.subject_type.value,
        entity_id=finding.subject_id,
        related_entity_type=finding.related_type.value if finding.related_type else None,
        related_entity_id=finding.related_id,
        details_json=_details(finding),
        status=ExceptionStatus.OPEN.value,
        dedupe_key=finding.dedupe_key,
        created_at=now,
    )


def _found_again(record: ExceptionRecord, finding: Finding, outcome: Outcome) -> None:
    status = ExceptionStatus(record.status)
    before = snapshot(record)
    same_evidence = record.rule_code == finding.rule_code and _canonical(
        evidence_of(record)
    ) == _canonical(dict(finding.evidence))
    reopen = status is ExceptionStatus.RESOLVED or (status in _DECIDED and not same_evidence)
    if status in _DECIDED and not reopen:
        return  # What a person decided stays as long as it was decided on these facts.
    record.exception_type = finding.type.value
    record.rule_code = finding.rule_code
    record.severity = finding.severity.value
    record.entity_type = finding.subject_type.value
    record.entity_id = finding.subject_id
    record.related_entity_type = finding.related_type.value if finding.related_type else None
    record.related_entity_id = finding.related_id
    record.details_json = _details(finding)
    if reopen:
        record.status = ExceptionStatus.OPEN.value
        record.resolution_note = None
        record.resolved_by = None
        record.resolved_at = None
        outcome.reopened += 1
        reason = (
            "Found again." if status is ExceptionStatus.RESOLVED else "The evidence has changed."
        )
        outcome.entries.append(
            _change(record, Action.EXCEPTION_REOPENED, SYSTEM, before, {"reason": reason})
        )


def _justifiable(
    new: Sequence[ExceptionRecord],
    stored: Mapping[str, ExceptionRecord],
    findings: Mapping[str, Finding],
    justified: Mapping[int, Justification],
) -> Iterable[tuple[ExceptionRecord, Justification]]:
    if not justified:
        return
    fresh = {record.dedupe_key for record in new}
    for key, finding in findings.items():
        if finding.subject_type is not SubjectType.MATCH_GROUP or finding.type.value != (
            "AMOUNT_MISMATCH"
        ):
            continue
        justification = justified.get(finding.subject_id)
        if justification is None:
            continue
        record = next((item for item in new if item.dedupe_key == key), None) or stored.get(key)
        if record is None or record.status != ExceptionStatus.OPEN:
            continue
        if key in fresh or justification.applies_to_open:
            yield record, justification


def _change(
    record: ExceptionRecord,
    action: Action,
    actor: Actor,
    before: dict[str, Any],
    metadata: dict[str, Any] | None = None,
) -> audit.Entry:
    return audit.Entry(
        actor,
        action,
        EntityType.EXCEPTION,
        record.id,
        record.batch_id,
        before=before,
        after=snapshot(record),
        metadata=metadata,
    )


# --- Running the rules ---


def has_matching(session: Session, batch_id: int) -> bool:
    query = select(MatchingRun.id).where(
        MatchingRun.batch_id == batch_id, MatchingRun.status == MatchingRunStatus.SUCCEEDED
    )
    return session.scalar(query.limit(1)) is not None


def justifications(session: Session, batch_id: int) -> dict[int, Justification]:
    """Approved matches that fail a gate and carry the note that justified them."""
    query = select(MatchGroup.id, MatchGroup.decided_by, MatchGroup.decision_note).where(
        MatchGroup.batch_id == batch_id,
        MatchGroup.status == MatchStatus.APPROVED,
        MatchGroup.all_gates_passed == 0,
        MatchGroup.decision_note.is_not(None),
        MatchGroup.decided_by.is_not(None),
    )
    return {
        number: Justification(user, note)
        for number, user, note in session.execute(query).tuples()
        if user is not None and note
    }


def validate_batch(
    session: Session,
    batch: Batch,
    *,
    duplicates: Sequence[Finding] | None = None,
    justified: Mapping[int, Justification] | None = None,
) -> Outcome:
    """Run every rule but DUP-4 on the batch as it is in this transaction and store the result.

    ``duplicates`` are DUP-4 findings worked out beforehand from the page texts. Given, they
    replace the stored ones; otherwise those stay as they are.
    """
    session.flush()
    config = settings_service.engine_config(settings_service.load(session))
    records = facts.load_records(session, batch)
    data = facts.validation_input(
        session, batch, records, has_matching=has_matching(session, batch.id)
    )
    found = {finding.dedupe_key: finding for finding in rules.validate(data, config)}
    for finding in duplicates or ():
        found.setdefault(finding.dedupe_key, finding)
    notes = justifications(session, batch.id) | dict(justified or {})

    def in_scope(record: ExceptionRecord) -> bool:
        return duplicates is not None or record.rule_code != DUP_4

    return store_findings(session, batch.id, found.values(), in_scope=in_scope, justified=notes)


def validate_documents(session: Session, batch: Batch, document_ids: Collection[int]) -> Outcome:
    """Only the rules about single documents. For processing, which must not take long."""
    session.flush()
    documents = facts.document_facts(session, batch, document_ids)
    invoices = {
        invoice.document_id: invoice
        for invoice in facts.invoice_facts(
            session, batch, select(Invoice.id).where(Invoice.document_id.in_(document_ids))
        )
    }
    found = [
        finding
        for document in documents
        for finding in rules.validate_document(document, invoices.get(document.id), batch.currency)
    ]
    wanted = set(document_ids)

    def in_scope(record: ExceptionRecord) -> bool:
        return record.entity_type == SubjectType.DOCUMENT and record.entity_id in wanted

    return store_findings(session, batch.id, found, in_scope=in_scope)


# --- Removing ---


def forget(
    session: Session,
    batch_id: int,
    subjects: Mapping[SubjectType, Collection[int] | Select[tuple[int]]],
    reason: str,
    actor: Actor,
) -> None:
    """Delete the exceptions about records that are deleted. The audit log keeps them."""
    conditions = []
    for kind, ids in subjects.items():
        if not isinstance(ids, Select) and not ids:
            continue
        conditions.append(
            (ExceptionRecord.entity_type == kind) & ExceptionRecord.entity_id.in_(ids)
        )
        conditions.append(
            (ExceptionRecord.related_entity_type == kind)
            & ExceptionRecord.related_entity_id.in_(ids)
        )
    if not conditions:
        return
    query = select(ExceptionRecord).where(ExceptionRecord.batch_id == batch_id, or_(*conditions))
    records = list(session.scalars(query))
    if not records:
        return
    audit.record_many(
        session,
        [
            audit.Entry(
                actor,
                Action.EXCEPTION_RESOLVED,
                EntityType.EXCEPTION,
                record.id,
                batch_id,
                before=snapshot(record),
                metadata={"reason": reason, "removed": True},
            )
            for record in records
        ],
    )
    ids = [record.id for record in records]
    for start in range(0, len(ids), 500):
        session.execute(
            delete(ExceptionRecord).where(ExceptionRecord.id.in_(ids[start : start + 500]))
        )
    for record in records:
        session.expunge(record)


def resolve_for_group(session: Session, group: MatchGroup, actor: Actor, reason: str) -> None:
    """A person undid a match: what was accepted together with it no longer stands."""
    query = select(ExceptionRecord).where(
        ExceptionRecord.batch_id == group.batch_id,
        ExceptionRecord.entity_type == SubjectType.MATCH_GROUP,
        ExceptionRecord.entity_id == group.id,
        ExceptionRecord.status != ExceptionStatus.RESOLVED,
    )
    entries = []
    now = utc_now()
    for record in session.scalars(query):
        before = snapshot(record)
        record.status = ExceptionStatus.RESOLVED.value
        record.resolved_by = actor.user_id
        record.resolved_at = now
        record.resolution_note = reason
        entries.append(_change(record, Action.EXCEPTION_RESOLVED, actor, before))
    session.flush()
    audit.record_many(session, entries)


def document_subjects(
    document_ids: Collection[int], *, with_documents: bool
) -> dict[SubjectType, Select[tuple[int]]]:
    """The records of documents, and the documents themselves, as subjects for ``forget``."""
    subjects = {
        SubjectType.INVOICE: select(Invoice.id).where(Invoice.document_id.in_(document_ids)),
        SubjectType.RECEIPT: select(Receipt.id).where(Receipt.document_id.in_(document_ids)),
        SubjectType.BANK_TRANSACTION: select(BankTransaction.id).where(
            BankTransaction.document_id.in_(document_ids)
        ),
    }
    if with_documents:
        subjects[SubjectType.DOCUMENT] = select(Document.id).where(Document.id.in_(document_ids))
    return subjects


def record_change(
    session: Session,
    record: ExceptionRecord,
    action: Action,
    actor: Actor,
    before: dict[str, Any],
    metadata: dict[str, Any] | None = None,
) -> None:
    """Audit what a person did to an exception."""
    audit.record_many(session, [_change(record, action, actor, before, metadata)])
