"""How exceptions look in API responses, built in bulk."""

from collections import defaultdict
from collections.abc import Iterable, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.engines.types import Severity, SubjectType
from app.models import BankTransaction, ExceptionRecord, ExceptionStatus, Invoice, Receipt, User
from app.repositories.bulk import chunks, fetch
from app.schemas.common import UserRef
from app.schemas.exceptions import ExceptionRow
from app.services.findings import message_of


def users_by_id(session: Session, ids: Iterable[int | None]) -> dict[int, UserRef]:
    wanted = {number for number in ids if number is not None}
    return {
        user.id: UserRef.model_validate(user)
        for user in fetch(session, select(User), User.id, wanted)
    }


def subject_documents(
    session: Session, subjects: Iterable[tuple[str | None, int | None]]
) -> dict[tuple[str, int], int]:
    """The document of each record that an exception is about."""
    wanted: dict[str, set[int]] = defaultdict(set)
    for kind, number in subjects:
        if kind is not None and number is not None:
            wanted[kind].add(number)
    found: dict[tuple[str, int], int] = {
        (SubjectType.DOCUMENT, number): number for number in wanted[SubjectType.DOCUMENT]
    }
    for kind, model in (
        (SubjectType.INVOICE, Invoice),
        (SubjectType.RECEIPT, Receipt),
        (SubjectType.BANK_TRANSACTION, BankTransaction),
    ):
        for part in chunks(wanted[kind]):
            query = select(model.id, model.document_id).where(model.id.in_(part))
            for number, document_id in session.execute(query).tuples():
                found[(kind, number)] = document_id
    return found


def exception_rows(session: Session, records: Sequence[ExceptionRecord]) -> list[ExceptionRow]:
    documents = subject_documents(
        session,
        [(record.entity_type, record.entity_id) for record in records]
        + [(record.related_entity_type, record.related_entity_id) for record in records],
    )
    users = users_by_id(session, [record.resolved_by for record in records])
    result = []
    for record in records:
        document_id = documents.get((record.entity_type, record.entity_id))
        if document_id is None and record.related_entity_type and record.related_entity_id:
            # A match group has no document; its invoice has.
            document_id = documents.get((record.related_entity_type, record.related_entity_id))
        result.append(
            ExceptionRow(
                id=record.id,
                batch_id=record.batch_id,
                exception_type=record.exception_type,
                rule_code=record.rule_code,
                severity=Severity(record.severity),
                message=message_of(record),
                entity_type=record.entity_type,
                entity_id=record.entity_id,
                related_entity_type=record.related_entity_type,
                related_entity_id=record.related_entity_id,
                document_id=document_id,
                status=ExceptionStatus(record.status),
                resolution_note=record.resolution_note,
                resolved_by=users.get(record.resolved_by) if record.resolved_by else None,
                resolved_at=record.resolved_at,
                created_at=record.created_at,
            )
        )
    return result
