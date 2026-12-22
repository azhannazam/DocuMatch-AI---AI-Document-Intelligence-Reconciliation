import json
from collections.abc import Collection
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models import Batch, DocStatus, Document, Job, JobStatus, JobType

ACTIVE = (JobStatus.QUEUED, JobStatus.RUNNING)
# Exports only read a batch, so they neither make it busy nor wait for its other jobs.
_READS_ONLY = (JobType.GENERATE_EXPORT,)
_IN_PROGRESS = (
    DocStatus.UPLOADED,
    DocStatus.QUEUED,
    DocStatus.OCR_RUNNING,
    DocStatus.EXTRACTING,
)


def get(session: Session, job_id: int) -> Job | None:
    return session.get(Job, job_id)


def payload(job: Job) -> dict[str, Any]:
    content: dict[str, Any] = json.loads(job.payload_json)
    return content


def document_id(job: Job) -> int | None:
    value = payload(job).get("document_id")
    return value if isinstance(value, int) else None


def has_due(session: Session, now: str, job_types: Collection[str]) -> bool:
    query = select(Job.id).where(
        Job.status == JobStatus.QUEUED, Job.run_after <= now, Job.job_type.in_(job_types)
    )
    return session.scalar(query.limit(1)) is not None


def claim_next(session: Session, now: str, job_types: Collection[str]) -> Job | None:
    """Take the oldest due job. One statement, so two workers cannot take the same one."""
    due = (
        select(Job.id)
        .where(Job.status == JobStatus.QUEUED, Job.run_after <= now, Job.job_type.in_(job_types))
        .order_by(Job.run_after, Job.id)
        .limit(1)
        .scalar_subquery()
    )
    return session.scalar(
        update(Job)
        .where(Job.id == due, Job.status == JobStatus.QUEUED)
        .values(status=JobStatus.RUNNING, attempts=Job.attempts + 1, locked_at=now, progress=0)
        .returning(Job)
        .execution_options(populate_existing=True)
    )


def running(session: Session) -> list[Job]:
    return list(session.scalars(select(Job).where(Job.status == JobStatus.RUNNING)))


def active_in_batch(session: Session, batch_id: int) -> list[Job]:
    """Queued and running jobs that work on the batch, oldest first."""
    # The index on status keeps this small however many finished jobs there are.
    query = (
        select(Job)
        .where(Job.status.in_(ACTIVE), Job.batch_id == batch_id, Job.job_type.not_in(_READS_ONLY))
        .order_by(Job.id)
    )
    return list(session.scalars(query))


def active_by_document(session: Session, batch_id: int) -> dict[int, Job]:
    return {
        number: job
        for job in active_in_batch(session, batch_id)
        if (number := document_id(job)) is not None
    }


def documents_without_a_job(session: Session, batch_id: int | None = None) -> list[Document]:
    """Documents that wait for processing although nothing is going to process them."""
    query = (
        select(Document)
        .join(Batch, Batch.id == Document.batch_id)
        .where(Document.status.in_(_IN_PROGRESS), Batch.closed_at.is_(None))
        .order_by(Document.id)
    )
    if batch_id is not None:
        query = query.where(Document.batch_id == batch_id)
    active: Collection[int | None] = {
        document_id(job) for job in session.scalars(select(Job).where(Job.status.in_(ACTIVE)))
    }
    return [document for document in session.scalars(query) if document.id not in active]


def open_batches(session: Session) -> list[Batch]:
    return list(session.scalars(select(Batch).where(Batch.closed_at.is_(None))))
