from collections.abc import Iterator

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditEntry, Batch, Document, ExceptionRecord, MatchGroup, MatchingRun


def last_hash(session: Session) -> str | None:
    return session.scalar(select(AuditEntry.entry_hash).order_by(AuditEntry.id.desc()).limit(1))


def iterate(session: Session) -> Iterator[AuditEntry]:
    return iter(
        session.scalars(select(AuditEntry).order_by(AuditEntry.id).execution_options(yield_per=500))
    )


def next_entity_id(
    session: Session,
    model: type[Batch]
    | type[Document]
    | type[MatchGroup]
    | type[ExceptionRecord]
    | type[MatchingRun],
    entity_type: str,
) -> int:
    """An id never used before, even by a deleted row.

    SQLite reuses the highest rowid after a delete. A new batch could then inherit the audit
    history and file path of a deleted one, and a reviewer who approves a match that was just
    replaced would approve another one. Call inside a write transaction.
    """
    highest_row = session.scalar(select(func.max(model.id))) or 0
    highest_audited = (
        session.scalar(
            select(func.max(AuditEntry.entity_id)).where(AuditEntry.entity_type == entity_type)
        )
        or 0
    )
    return max(highest_row, highest_audited) + 1
