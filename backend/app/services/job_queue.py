"""Creating, claiming and finishing background jobs, and the states that follow from them."""

import json
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.db import Database
from app.errors import ApiError, ErrorCode, not_found
from app.models import (
    Batch,
    BatchStatus,
    DocStatus,
    Document,
    Job,
    JobStatus,
    JobType,
)
from app.repositories import jobs as repository
from app.schemas.job import JobOut, JobRef
from app.services import audit
from app.services.audit import SYSTEM, Action, Actor, EntityType
from app.services.events import Change, EventHub
from app.timeutil import format_utc

logger = logging.getLogger(__name__)

RETRY_DELAYS = (timedelta(seconds=5), timedelta(seconds=30), timedelta(seconds=120))
# The first try and one after each delay.
MAX_ATTEMPTS = len(RETRY_DELAYS) + 1
# A document that stops the whole process gets fewer chances than one that waits for Ollama.
MAX_CRASHES = 3

CANCELLED_CODE = "CANCELLED"
_CANCELLED_MESSAGE = "Processing was cancelled. Process the document again when you are ready."


@dataclass(slots=True)
class ClaimedJob:
    """A job this process is working on. ``lease`` tells it apart from a later claim."""

    id: int
    document_id: int
    batch_id: int
    attempt: int
    max_attempts: int
    lease: str
    pages_stored: bool
    # Set when the worker gives the job up while its thread may still be running.
    abandoned: threading.Event = field(default_factory=threading.Event)

    @property
    def log_context(self) -> dict[str, int]:
        return {"job_id": self.id, "document_id": self.document_id, "batch_id": self.batch_id}


def derive_batch_status(*, is_closed: bool, has_active_jobs: bool) -> BatchStatus:
    """The only place that decides a batch's status (contract, section 3)."""
    if is_closed:
        return BatchStatus.CLOSED
    return BatchStatus.PROCESSING if has_active_jobs else BatchStatus.OPEN


def fail_document(document: Document, code: str, message: str) -> None:
    document.status = DocStatus.FAILED.value
    document.error_code = code
    document.error_message = message
    document.version += 1


def to_ref(job: Job) -> JobRef:
    return JobRef(
        id=job.id,
        status=JobStatus(job.status),
        progress=job.progress,
        run_after=job.run_after,
        attempts=job.attempts,
        last_error=job.last_error,
    )


def _to_schema(job: Job) -> JobOut:
    return JobOut(
        id=job.id,
        job_type=JobType(job.job_type),
        status=JobStatus(job.status),
        progress=job.progress,
        attempts=job.attempts,
        last_error=job.last_error,
        batch_id=job.batch_id,
    )


class JobQueue:
    """Methods that take a session belong to the caller's write transaction."""

    def __init__(
        self,
        db: Database,
        events: EventHub,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._db = db
        self._events = events
        self.clock = clock
        # Set when there may be something to claim.
        self.work_available = threading.Event()

    def _now(self) -> str:
        return format_utc(self.clock())

    # --- For services ---

    def enqueue(self, session: Session, document: Document) -> Job:
        """Queue a document. A job that is still waiting is replaced, so there is only one."""
        self.require_not_running(session, document)
        self.cancel_queued(session, document)
        now = self._now()
        job = Job(
            job_type=JobType.PROCESS_DOCUMENT.value,
            payload_json=json.dumps({"document_id": document.id}),
            batch_id=document.batch_id,
            status=JobStatus.QUEUED.value,
            attempts=0,
            max_attempts=MAX_ATTEMPTS,
            run_after=now,
            progress=0,
            created_at=now,
        )
        session.add(job)
        document.status = DocStatus.QUEUED.value
        document.error_code = None
        document.error_message = None
        session.flush()
        self.refresh_batch(session, document.batch_id)
        self._events.announce_document(session, document, 0)
        event.listen(session, "after_commit", lambda _: self.work_available.set(), once=True)
        return job

    def require_not_running(self, session: Session, document: Document) -> None:
        job = repository.active_by_document(session, document.batch_id).get(document.id)
        if job is not None and job.status == JobStatus.RUNNING:
            raise ApiError(
                ErrorCode.INVALID_STATE_TRANSITION,
                "This document is being processed. Wait until that has finished.",
            )

    def cancel_queued(self, session: Session, document: Document) -> None:
        job = repository.active_by_document(session, document.batch_id).get(document.id)
        if job is not None and job.status == JobStatus.QUEUED:
            self._finish(job, JobStatus.CANCELLED)
            session.flush()

    def cancel_all_queued(self, session: Session, batch: Batch) -> int:
        """For closing or deleting a batch. The documents can be processed again later."""
        jobs = repository.active_in_batch(session, batch.id)
        for job in jobs:
            self._cancel(session, job)
        session.flush()
        return len(jobs)

    def _cancel(self, session: Session, job: Job) -> Document | None:
        self._finish(job, JobStatus.CANCELLED)
        document = _document_of(session, job)
        if document is not None:
            fail_document(document, CANCELLED_CODE, _CANCELLED_MESSAGE)
            session.flush()
            self._events.announce_document(session, document, 0)
        return document

    def refresh_batch(self, session: Session, batch_id: int) -> None:
        """Bring the batch's status in line with its jobs and tell the clients if it changed."""
        batch = session.get(Batch, batch_id)
        if batch is None:
            return
        status = derive_batch_status(
            is_closed=batch.closed_at is not None,
            has_active_jobs=bool(repository.active_in_batch(session, batch_id)),
        )
        if batch.status != status:
            batch.status = status.value
            session.flush()
            self._events.announce(session, Change(batch_id))

    def enqueue_waiting(self, session: Session, batch_id: int | None = None) -> int:
        """Queue documents without a job: uploads from Phase 1, or from before a batch closed."""
        documents = repository.documents_without_a_job(session, batch_id)
        for document in documents:
            document.version += 1
            self.enqueue(session, document)
        return len(documents)

    # --- For the API ---

    def get_job(self, job_id: int) -> JobOut:
        with self._db.read() as session:
            return _to_schema(_get_or_404(session, job_id))

    def cancel_job(self, actor: Actor, job_id: int) -> JobOut:
        with self._db.write() as session:
            job = _get_or_404(session, job_id)
            batch = session.get(Batch, job.batch_id) if job.batch_id is not None else None
            if batch is not None and batch.closed_at is not None:
                raise ApiError(ErrorCode.BATCH_CLOSED, "This batch is closed.")
            if job.status != JobStatus.QUEUED:
                raise ApiError(
                    ErrorCode.INVALID_STATE_TRANSITION,
                    "This has already started and cannot be cancelled."
                    if job.status == JobStatus.RUNNING
                    else "This has already finished.",
                )
            document = self._cancel(session, job)
            if document is not None:
                audit.record(
                    session,
                    actor,
                    Action.PROCESSING_CANCELLED,
                    EntityType.DOCUMENT,
                    document.id,
                    batch_id=document.batch_id,
                    after={"status": document.status, "error_code": document.error_code},
                    metadata={"job_id": job.id},
                )
                self.refresh_batch(session, document.batch_id)
            return _to_schema(job)

    # --- For the worker ---

    def claim(self) -> ClaimedJob | None:
        now = self._now()
        with self._db.read() as session:  # Looking does not need the write lock.
            if not repository.has_due(session, now):
                return None
        with self._db.write() as session:
            job = repository.claim_next(session, now)
            if job is None:
                return None
            document = _document_of(session, job)
            if document is None:
                self._finish(job, JobStatus.CANCELLED)
                return None
            document.status = DocStatus.OCR_RUNNING.value
            session.flush()
            self._events.announce_document(session, document, 0)
            return ClaimedJob(
                id=job.id,
                document_id=document.id,
                batch_id=document.batch_id,
                attempt=job.attempts,
                max_attempts=job.max_attempts,
                lease=now,
                pages_stored=repository.payload(job).get("pages_stored", False),
            )

    def lock_current(self, session: Session, claimed: ClaimedJob) -> tuple[Job, Document] | None:
        """The rows to store a result in, or None when the result is no longer wanted."""
        return None if claimed.abandoned.is_set() else self._find_current(session, claimed)

    def _find_current(self, session: Session, claimed: ClaimedJob) -> tuple[Job, Document] | None:
        job = session.get(Job, claimed.id)
        if job is None or job.status != JobStatus.RUNNING or job.locked_at != claimed.lease:
            return None
        document = session.get(Document, claimed.document_id)
        batch = session.get(Batch, claimed.batch_id)
        if document is None or batch is None or batch.closed_at is not None:
            self._cancel(session, job)
            self.refresh_batch(session, claimed.batch_id)
            return None
        return job, document

    def report_progress(self, claimed: ClaimedJob, status: DocStatus, progress: float) -> None:
        with self._db.write() as session:
            current = self.lock_current(session, claimed)
            if current is None:
                return
            job, document = current
            job.progress = progress
            document.status = status.value
            session.flush()
            self._events.announce_document(session, document, progress)

    def succeed(self, session: Session, job: Job, document: Document) -> None:
        self._finish(job, JobStatus.SUCCEEDED)
        job.progress = 1
        self._settled(session, document)

    def fail(self, session: Session, job: Job, document: Document, code: str, message: str) -> None:
        self._finish(job, JobStatus.FAILED)
        job.last_error = message
        fail_document(document, code, message)
        self._settled(session, document)

    def retry_later(
        self, session: Session, job: Job, document: Document, message: str, *, pages_stored: bool
    ) -> None:
        """Queue the job again after a pause that grows with every attempt."""
        delay = RETRY_DELAYS[min(job.attempts, len(RETRY_DELAYS)) - 1]
        self._requeue(session, job, document, format_utc(self.clock() + delay))
        job.last_error = message
        _update_payload(job, pages_stored=pages_stored)
        self._settled(session, document)

    def release(self, claimed: ClaimedJob) -> None:
        """Give a job back because the application stops. This does not count as an attempt."""
        # A thread that is already storing its result holds the write lock and finishes first.
        claimed.abandoned.set()
        with self._db.write() as session:
            current = self._find_current(session, claimed)
            if current is None:
                return
            job, document = current
            job.attempts -= 1
            self._requeue(session, job, document, self._now())
            self._settled(session, document)
        logger.info("job_released", extra=claimed.log_context)

    def give_up(self, claimed: ClaimedJob) -> None:
        """Fail a job whose outcome could not be stored."""
        with self._db.write() as session:
            current = self.lock_current(session, claimed)
            if current is not None:
                message = "The result could not be stored. Check the free disk space and try again."
                self.fail(session, *current, ErrorCode.INTERNAL_ERROR, message)

    def recover(self) -> None:
        """Call once at startup, before any worker: nothing can really be running then."""
        with self._db.write() as session:
            for job in repository.running(session):
                document = _document_of(session, job)
                if document is None:
                    self._finish(job, JobStatus.CANCELLED)
                    continue
                # Counted apart from attempts, most of which only waited for Ollama.
                crashes = repository.payload(job).get("crashes", 0) + 1
                _update_payload(job, crashes=crashes)
                if crashes >= MAX_CRASHES:
                    message = (
                        f"Processing stopped the application {crashes} times. "
                        "The file may be damaged or too large for this computer."
                    )
                    self.fail(session, job, document, ErrorCode.INTERNAL_ERROR, message)
                    audit.record(
                        session,
                        SYSTEM,
                        Action.EXTRACTION_FAILED,
                        EntityType.DOCUMENT,
                        document.id,
                        batch_id=document.batch_id,
                        after={"status": document.status, "error_code": document.error_code},
                        metadata={"job_id": job.id, "crashes": crashes},
                    )
                    logger.error("job_stopped_the_application", extra={"job_id": job.id})
                else:
                    job.attempts -= 1
                    self._requeue(session, job, document, self._now())
                    logger.warning("job_requeued_after_restart", extra={"job_id": job.id})
            session.flush()
            queued = self.enqueue_waiting(session)
            for batch in repository.open_batches(session):
                self.refresh_batch(session, batch.id)
        if queued:
            logger.info("waiting_documents_queued", extra={"count": queued})

    @staticmethod
    def _requeue(session: Session, job: Job, document: Document, run_after: str) -> None:
        job.status = JobStatus.QUEUED.value
        job.locked_at = None
        job.progress = 0
        job.run_after = run_after
        document.status = DocStatus.QUEUED.value
        session.flush()

    def _finish(self, job: Job, status: JobStatus) -> None:
        job.status = status.value
        job.locked_at = None
        job.finished_at = self._now()

    def _settled(self, session: Session, document: Document) -> None:
        session.flush()
        self.refresh_batch(session, document.batch_id)
        progress = 0 if document.status == DocStatus.QUEUED else 1
        self._events.announce_document(session, document, progress)


def _update_payload(job: Job, **changes: Any) -> None:
    job.payload_json = json.dumps(repository.payload(job) | changes)


def _document_of(session: Session, job: Job) -> Document | None:
    document_id = repository.document_id(job)
    return None if document_id is None else session.get(Document, document_id)


def _get_or_404(session: Session, job_id: int) -> Job:
    job = repository.get(session, job_id)
    if job is None:
        raise not_found("Job")
    return job
