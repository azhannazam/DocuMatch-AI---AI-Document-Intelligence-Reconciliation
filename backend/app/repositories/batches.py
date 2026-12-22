from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    Batch,
    BatchStatus,
    Document,
    ExceptionRecord,
    ExceptionStatus,
    Job,
    JobStatus,
    JobType,
)
from app.repositories.paging import PageRequest, fetch_page


def get(session: Session, batch_id: int) -> Batch | None:
    return session.get(Batch, batch_id)


def list_page(
    session: Session, paging: PageRequest, status: BatchStatus | None, name_contains: str
) -> tuple[list[Batch], int]:
    query = select(Batch).order_by(Batch.id.desc())
    if status is not None:
        query = query.where(Batch.status == status)
    if name_contains:
        query = query.where(Batch.name.icontains(name_contains, autoescape=True))
    return fetch_page(session, query, paging)


def document_counts(session: Session, batch_ids: Sequence[int]) -> dict[int, int]:
    query = (
        select(Document.batch_id, func.count())
        .where(Document.batch_id.in_(batch_ids))
        .group_by(Document.batch_id)
    )
    return dict(session.execute(query).tuples().all())


def has_running_jobs(session: Session, batch_id: int) -> bool:
    query = select(Job.id).where(
        Job.batch_id == batch_id,
        Job.status == JobStatus.RUNNING,
        # A running export is told by its own transaction when its batch has gone.
        Job.job_type != JobType.GENERATE_EXPORT,
    )
    return session.scalar(query.limit(1)) is not None


def open_exception_counts(session: Session, batch_ids: Sequence[int]) -> dict[int, int]:
    query = (
        select(ExceptionRecord.batch_id, func.count())
        .where(
            ExceptionRecord.batch_id.in_(batch_ids),
            ExceptionRecord.status == ExceptionStatus.OPEN,
        )
        .group_by(ExceptionRecord.batch_id)
    )
    return dict(session.execute(query).tuples().all())
