"""Creating, claiming and finishing background jobs, and the states that follow from them.

PROCESS_DOCUMENT works on one document; RUN_MATCHING and RUN_VALIDATION work on a whole batch, one
at a time per batch. GENERATE_EXPORT only reads a batch and has a worker of its own, so that an
export neither waits for nor holds up the others.
"""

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
    Export,
    ExportStatus,
    Job,
    JobStatus,
    JobType,
    MatchingRun,
    MatchingRunStatus,
)
from app.repositories import jobs as repository
from app.schemas.job import JobOut, JobRef
from app.services import audit, batch_data, findings
from app.services.audit import SYSTEM, Action, Actor, EntityType
from app.services.events import Change, EventHub
from app.timeutil import format_utc

logger = logging.getLogger(__name__)

RETRY_DELAYS = (timedelta(seconds=5), timedelta(seconds=30), timedelta(seconds=120))
# The first try and one after each delay.
MAX_ATTEMPTS = len(RETRY_DELAYS) + 1
# A document that stops the whole process gets fewer chances than one that waits for Ollama.
MAX_CRASHES = 3
BATCH_JOBS = (JobType.RUN_MATCHING, JobType.RUN_VALIDATION)
# What the document workers take, and what the export worker takes.
WORKER_JOBS = (JobType.PROCESS_DOCUMENT, *BATCH_JOBS)
EXPORT_JOBS = (JobType.GENERATE_EXPORT,)
_EXPORT_CANCELLED = "The export was cancelled. Start a new one when you need it."

CANCELLED_CODE = "CANCELLED"
_CANCELLED_MESSAGE = "Processing was cancelled. Process the document again when you are ready."


@dataclass(slots=True, kw_only=True)
class ClaimedJob:
    """A job this process is working on. ``lease`` tells it apart from a later claim."""

    id: int
    job_type: JobType
    batch_id: int
    attempt: int
    max_attempts: int
    lease: str
    # Set when the worker gives the job up while its thread may still be running.
    abandoned: threading.Event = field(default_factory=threading.Event)

    @property
    def log_context(self) -> dict[str, int]:
        return {"job_id": self.id, "batch_id": self.batch_id}


@dataclass(slots=True, kw_only=True)
class DocumentJob(ClaimedJob):
    document_id: int
    pages_stored: bool

    @property
    def log_context(self) -> dict[str, int]:
        return {"job_id": self.id, "document_id": self.document_id, "batch_id": self.batch_id}


@dataclass(slots=True, kw_only=True)
class BatchJob(ClaimedJob):
    """RUN_MATCHING has a ``run_id``; RUN_VALIDATION has none."""

    run_id: int | None
    started_by: int | None


@dataclass(slots=True, kw_only=True)
class ExportJob(ClaimedJob):
    export_id: int

    @property
    def log_context(self) -> dict[str, int]:
        return {"job_id": self.id, "export_id": self.export_id, "batch_id": self.batch_id}


def derive_batch_status(
    *, is_closed: bool, has_active_jobs: bool, has_matching: bool = False
) -> BatchStatus:
    """The only place that decides a batch's status (contract, section 6)."""
    if is_closed:
        return BatchStatus.CLOSED
    if has_active_jobs:
        return BatchStatus.PROCESSING
    return BatchStatus.READY_FOR_REVIEW if has_matching else BatchStatus.OPEN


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


def to_schema(job: Job) -> JobOut:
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
        job = self._new_job(
            session, JobType.PROCESS_DOCUMENT, document.batch_id, {"document_id": document.id}
        )
        document.status = DocStatus.QUEUED.value
        document.error_code = None
        document.error_message = None
        session.flush()
        self.refresh_batch(session, document.batch_id)
        self._events.announce_document(session, document, 0)
        return job

    def enqueue_batch_job(
        self, session: Session, batch_id: int, job_type: JobType, payload: dict[str, Any]
    ) -> Job:
        """Queue matching or validation, unless something else is at work on the batch."""
        active = repository.active_in_batch(session, batch_id)
        if any(job.job_type in BATCH_JOBS for job in active):
            raise ApiError(
                ErrorCode.JOB_ALREADY_RUNNING,
                "Matching or validation is already running for this batch. Wait until it has "
                "finished.",
            )
        if active:
            raise ApiError(
                ErrorCode.INVALID_STATE_TRANSITION,
                "Documents of this batch are still being processed. Try again when they are done.",
            )
        job = self._new_job(session, job_type, batch_id, payload, max_attempts=1)
        self.refresh_batch(session, batch_id)
        self._events.announce(session, Change(batch_id))
        return job

    def enqueue_export(self, session: Session, export: Export) -> Job:
        """Allowed whatever the batch is doing: an export changes nothing in it."""
        job = self._new_job(
            session,
            JobType.GENERATE_EXPORT,
            export.batch_id,
            {"export_id": export.id},
            max_attempts=1,
        )
        self._events.announce(session, Change(export.batch_id))
        return job

    def _new_job(
        self,
        session: Session,
        job_type: JobType,
        batch_id: int,
        payload: dict[str, Any],
        *,
        max_attempts: int = MAX_ATTEMPTS,
    ) -> Job:
        now = self._now()
        job = Job(
            job_type=job_type.value,
            payload_json=json.dumps(payload),
            batch_id=batch_id,
            status=JobStatus.QUEUED.value,
            attempts=0,
            max_attempts=max_attempts,
            run_after=now,
            progress=0,
            created_at=now,
        )
        session.add(job)
        session.flush()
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
            self._finish(session, job, JobStatus.CANCELLED)
            session.flush()

    def cancel_all_queued(self, session: Session, batch: Batch, *, settle: bool = True) -> int:
        """For closing or deleting a batch. The documents can be processed again later."""
        jobs = repository.active_in_batch(session, batch.id)
        cancelled = [self._cancel(session, job) for job in jobs]
        session.flush()
        documents = [document.id for document in cancelled if document is not None]
        if settle and documents:
            batch_data.settle(session, None, batch.id, documents)
        return len(jobs)

    def _cancel(self, session: Session, job: Job) -> Document | None:
        self._finish(session, job, JobStatus.CANCELLED)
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
            has_matching=findings.has_matching(session, batch_id),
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

    def active_batch_job(self, session: Session, batch_id: int) -> Job | None:
        active = repository.active_in_batch(session, batch_id)
        return next((job for job in active if job.job_type in BATCH_JOBS), None)

    # --- For the API ---

    def get_job(self, job_id: int) -> JobOut:
        with self._db.read() as session:
            return to_schema(_get_or_404(session, job_id))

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
                batch_data.settle(session, None, document.batch_id, [document.id])
            elif job.batch_id is not None:
                audit.record(
                    session,
                    actor,
                    Action.PROCESSING_CANCELLED,
                    EntityType.JOB,
                    job.id,
                    batch_id=job.batch_id,
                    after={"status": job.status, "job_type": job.job_type},
                )
            if job.batch_id is not None:
                self.refresh_batch(session, job.batch_id)
                self._events.announce(session, Change(job.batch_id))
            return to_schema(job)

    # --- For the worker ---

    def claim(self, job_types: tuple[JobType, ...] = WORKER_JOBS) -> ClaimedJob | None:
        now = self._now()
        with self._db.read() as session:  # Looking does not need the write lock.
            if not repository.has_due(session, now, job_types):
                return None
        with self._db.write() as session:
            job = repository.claim_next(session, now, job_types)
            if job is None:
                return None
            if job.job_type in BATCH_JOBS:
                return self._claim_batch_job(session, job, now)
            if job.job_type == JobType.GENERATE_EXPORT:
                return self._claim_export_job(session, job, now)
            document = _document_of(session, job)
            if document is None:
                self._finish(session, job, JobStatus.CANCELLED)
                return None
            document.status = DocStatus.OCR_RUNNING.value
            session.flush()
            self._events.announce_document(session, document, 0)
            return DocumentJob(
                id=job.id,
                job_type=JobType(job.job_type),
                document_id=document.id,
                batch_id=document.batch_id,
                attempt=job.attempts,
                max_attempts=job.max_attempts,
                lease=now,
                pages_stored=repository.payload(job).get("pages_stored", False),
            )

    def _claim_batch_job(self, session: Session, job: Job, now: str) -> BatchJob | None:
        batch = session.get(Batch, job.batch_id) if job.batch_id is not None else None
        if batch is None or batch.closed_at is not None:
            self._finish(session, job, JobStatus.CANCELLED)
            return None
        self._events.announce(session, Change(batch.id))
        content = repository.payload(job)
        return BatchJob(
            id=job.id,
            job_type=JobType(job.job_type),
            batch_id=batch.id,
            attempt=job.attempts,
            max_attempts=job.max_attempts,
            lease=now,
            run_id=content.get("run_id"),
            started_by=content.get("started_by"),
        )

    def _claim_export_job(self, session: Session, job: Job, now: str) -> ExportJob | None:
        export_id = repository.payload(job).get("export_id")
        export = session.get(Export, export_id) if isinstance(export_id, int) else None
        if export is None or export.status != ExportStatus.PENDING:
            self._finish(session, job, JobStatus.CANCELLED)
            return None
        return ExportJob(
            id=job.id,
            job_type=JobType.GENERATE_EXPORT,
            batch_id=export.batch_id,
            attempt=job.attempts,
            max_attempts=job.max_attempts,
            lease=now,
            export_id=export.id,
        )

    def lock_current(self, session: Session, claimed: DocumentJob) -> tuple[Job, Document] | None:
        """The rows to store a result in, or None when the result is no longer wanted."""
        if claimed.abandoned.is_set():
            return None
        job = self._find_current(session, claimed)
        return None if job is None else (job, session.get_one(Document, claimed.document_id))

    def lock_batch_job(self, session: Session, claimed: BatchJob | ExportJob) -> Job | None:
        return None if claimed.abandoned.is_set() else self._find_current(session, claimed)

    def _find_current(self, session: Session, claimed: ClaimedJob) -> Job | None:
        job = session.get(Job, claimed.id)
        if job is None or job.status != JobStatus.RUNNING or job.locked_at != claimed.lease:
            return None
        batch = session.get(Batch, claimed.batch_id)
        missing = isinstance(claimed, DocumentJob) and (
            session.get(Document, claimed.document_id) is None
        )
        # Closing a batch does not stop its exports.
        closed = batch is not None and batch.closed_at is not None
        if missing or batch is None or (closed and not isinstance(claimed, ExportJob)):
            self._cancel(session, job)
            self.refresh_batch(session, claimed.batch_id)
            return None
        return job

    def report_progress(self, claimed: DocumentJob, status: DocStatus, progress: float) -> None:
        with self._db.write() as session:
            current = self.lock_current(session, claimed)
            if current is None:
                return
            job, document = current
            job.progress = progress
            document.status = status.value
            session.flush()
            self._events.announce_document(session, document, progress)

    def report_batch_progress(self, claimed: BatchJob, progress: float) -> None:
        with self._db.write() as session:
            job = self.lock_batch_job(session, claimed)
            if job is not None:
                job.progress = progress
                self._events.announce(session, Change(claimed.batch_id))

    def succeed(self, session: Session, job: Job, document: Document) -> None:
        self._finish(session, job, JobStatus.SUCCEEDED)
        job.progress = 1
        self._settled(session, job, document)

    def fail(self, session: Session, job: Job, document: Document, code: str, message: str) -> None:
        self._finish(session, job, JobStatus.FAILED)
        job.last_error = message
        fail_document(document, code, message)
        self._settled(session, job, document)
        batch_data.settle(session, None, document.batch_id, [document.id])

    def finish_batch_job(self, session: Session, job: Job, error: str | None = None) -> None:
        """Mark matching, validation or an export done, or failed with ``error`` in words for a
        user.
        """
        self._finish(session, job, JobStatus.FAILED if error else JobStatus.SUCCEEDED, error)
        if not error:
            job.progress = 1
        self._settled(session, job, None)

    def retry_later(
        self, session: Session, job: Job, document: Document, message: str, *, pages_stored: bool
    ) -> None:
        """Queue the job again after a pause that grows with every attempt."""
        delay = RETRY_DELAYS[min(job.attempts, len(RETRY_DELAYS)) - 1]
        self._requeue(session, job, document, format_utc(self.clock() + delay))
        job.last_error = message
        _update_payload(job, pages_stored=pages_stored)
        self._settled(session, job, document)

    def release(self, claimed: ClaimedJob) -> None:
        """Give a job back because the application stops. This does not count as an attempt."""
        # A thread that is already storing its result holds the write lock and finishes first.
        claimed.abandoned.set()
        with self._db.write() as session:
            job = self._find_current(session, claimed)
            if job is None:
                return
            document = _document_of(session, job)
            job.attempts -= 1
            self._requeue(session, job, document, self._now())
            self._settled(session, job, document)
        logger.info("job_released", extra=claimed.log_context)

    def give_up(self, claimed: ClaimedJob) -> None:
        """Fail a job whose outcome could not be stored."""
        message = "The result could not be stored. Check the free disk space and try again."
        with self._db.write() as session:
            if isinstance(claimed, DocumentJob):
                current = self.lock_current(session, claimed)
                if current is not None:
                    self.fail(session, *current, ErrorCode.INTERNAL_ERROR, message)
            elif isinstance(claimed, BatchJob | ExportJob):
                job = self.lock_batch_job(session, claimed)
                if job is not None:
                    self.finish_batch_job(session, job, message)

    def recover(self) -> None:
        """Call once at startup, before any worker: nothing can really be running then."""
        with self._db.write() as session:
            for job in repository.running(session):
                document = _document_of(session, job)
                is_batch_job = job.job_type in (*BATCH_JOBS, *EXPORT_JOBS)
                if document is None and not is_batch_job:
                    self._finish(session, job, JobStatus.CANCELLED)
                    continue
                # Counted apart from attempts, most of which only waited for Ollama.
                crashes = repository.payload(job).get("crashes", 0) + 1
                _update_payload(job, crashes=crashes)
                if crashes >= MAX_CRASHES:
                    self._fail_after_crashes(session, job, document, crashes)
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

    def _fail_after_crashes(
        self, session: Session, job: Job, document: Document | None, crashes: int
    ) -> None:
        logger.error("job_stopped_the_application", extra={"job_id": job.id})
        if document is None:
            message = (
                f"This stopped the application {crashes} times. Try again with fewer documents "
                "in the batch, or report the problem."
            )
            self.finish_batch_job(session, job, message)
            return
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

    @staticmethod
    def _requeue(session: Session, job: Job, document: Document | None, run_after: str) -> None:
        job.status = JobStatus.QUEUED.value
        job.locked_at = None
        job.progress = 0
        job.run_after = run_after
        if document is not None:
            document.status = DocStatus.QUEUED.value
        session.flush()

    def _finish(
        self, session: Session, job: Job, status: JobStatus, error: str | None = None
    ) -> None:
        job.status = status.value
        job.locked_at = None
        job.finished_at = self._now()
        if error:
            job.last_error = error
        if job.job_type in BATCH_JOBS and status is not JobStatus.SUCCEEDED:
            self._close_run(session, job, status, error)
        if job.job_type == JobType.GENERATE_EXPORT and status is not JobStatus.SUCCEEDED:
            _close_export(session, job, error or _EXPORT_CANCELLED)

    def _close_run(self, session: Session, job: Job, status: JobStatus, error: str | None) -> None:
        """A matching run that did not store a result failed with its job."""
        run_id = repository.payload(job).get("run_id")
        run = session.get(MatchingRun, run_id) if isinstance(run_id, int) else None
        if run is not None and run.status == MatchingRunStatus.RUNNING:
            run.status = MatchingRunStatus.FAILED.value
            run.finished_at = job.finished_at
        action = (
            Action.MATCHING_RUN_COMPLETED
            if job.job_type == JobType.RUN_MATCHING
            else Action.VALIDATION_RUN_COMPLETED
        )
        audit.record(
            session,
            SYSTEM,
            action,
            EntityType.MATCHING_RUN if run is not None else EntityType.JOB,
            run.id if run is not None else job.id,
            batch_id=job.batch_id,
            after={"status": status.value, "error": error},
            metadata={"job_id": job.id},
        )

    def _settled(self, session: Session, job: Job, document: Document | None) -> None:
        session.flush()
        if job.batch_id is None:
            return
        self.refresh_batch(session, job.batch_id)
        if document is None:
            self._events.announce(session, Change(job.batch_id))
            return
        progress = 0 if document.status == DocStatus.QUEUED else 1
        self._events.announce_document(session, document, progress)


def _close_export(session: Session, job: Job, message: str) -> None:
    """An export whose job ended without a file failed with it (E22). A new request retries."""
    export_id = repository.payload(job).get("export_id")
    export = session.get(Export, export_id) if isinstance(export_id, int) else None
    if export is None or export.status != ExportStatus.PENDING:
        return
    export.status = ExportStatus.FAILED.value
    export.error_message = message
    export.finished_at = job.finished_at
    audit.record(
        session,
        SYSTEM,
        Action.EXPORT_FAILED,
        EntityType.EXPORT,
        export.id,
        batch_id=export.batch_id,
        after={"status": export.status, "error_message": message},
        metadata={"format": export.format, "job_id": job.id},
    )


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
