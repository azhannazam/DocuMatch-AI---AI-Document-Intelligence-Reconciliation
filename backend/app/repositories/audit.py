from collections.abc import Iterator
from dataclasses import dataclass

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.models import (
    AuditEntry,
    Batch,
    Document,
    ExceptionRecord,
    Export,
    MatchGroup,
    MatchingRun,
)


def last_hash(session: Session) -> str | None:
    return session.scalar(select(AuditEntry.entry_hash).order_by(AuditEntry.id.desc()).limit(1))


def count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(AuditEntry)) or 0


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
    | type[MatchingRun]
    | type[Export],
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


@dataclass(frozen=True, slots=True)
class AuditFilter:
    """``occurred_from`` and ``occurred_to`` are timestamps; the second is exclusive."""

    batch_id: int | None = None
    entity_type: str | None = None
    entity_id: int | None = None
    actor_type: str | None = None
    actor_user_id: int | None = None
    action: str | None = None
    occurred_from: str | None = None
    occurred_to: str | None = None


def query(wanted: AuditFilter, *, newest_first: bool = True) -> Select[tuple[AuditEntry]]:
    """Ordered by id, which is the order of the chain."""
    found = select(AuditEntry)
    for column, value in (
        (AuditEntry.batch_id, wanted.batch_id),
        (AuditEntry.entity_type, wanted.entity_type),
        (AuditEntry.entity_id, wanted.entity_id),
        (AuditEntry.actor_type, wanted.actor_type),
        (AuditEntry.actor_user_id, wanted.actor_user_id),
        (AuditEntry.action, wanted.action),
    ):
        if value is not None:
            found = found.where(column == value)
    if wanted.occurred_from is not None:
        found = found.where(AuditEntry.occurred_at >= wanted.occurred_from)
    if wanted.occurred_to is not None:
        found = found.where(AuditEntry.occurred_at < wanted.occurred_to)
    return found.order_by(AuditEntry.id.desc() if newest_first else AuditEntry.id)


def batch_names(session: Session, batch_ids: set[int]) -> dict[int, str]:
    rows = session.execute(select(Batch.id, Batch.name).where(Batch.id.in_(batch_ids)))
    return dict(rows.tuples().all())
