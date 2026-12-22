"""Evaluation runs started from the application (Phase 4 contract, section 5.4).

A run is a RUN_EVALUATION job without a batch. It is created RUNNING, so the document workers,
which only claim QUEUED jobs, never take it: one thread of its own runs it, at most one run at a
time, while the workers go on with uploads. Both use the same model, so both are slower meanwhile.
"""

import json
import logging
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import Database
from app.errors import ApiError, ErrorCode, not_found
from app.evaluation import storage
from app.evaluation.ground_truth import (
    DatasetError,
    dataset_folder,
    list_datasets,
    load_dataset,
)
from app.evaluation.runner import EvaluationError, EvaluationResult, Progress, run_evaluation
from app.models import EvalItem, EvalRun, EvalRunStatus, Job, JobStatus, JobType
from app.pipelines.types import PipelineError
from app.repositories import jobs as job_repository
from app.repositories.paging import PageRequest, fetch_page
from app.schemas.common import Page
from app.schemas.evaluation import (
    DatasetOut,
    EvalItemOut,
    EvalMetricsOut,
    EvalRunOut,
    EvalRunStart,
)
from app.services.audit import SYSTEM, Actor
from app.services.events import Change, EventHub
from app.services.processing import Engines
from app.timeutil import utc_now

logger = logging.getLogger(__name__)

# The event hub key of changes that belong to no batch (batch ids start at 1). No endpoint streams
# it yet: the dashboard polls while a run is going.
EVALUATION_CHANNEL = 0
STOPPED_MESSAGE = "The application stopped during the run."
_UNEXPECTED_MESSAGE = (
    "The evaluation stopped because of an unexpected error. The application log has the details."
)
# Progress is stored when it has grown by this much, to keep writes few.
_PROGRESS_STEP = 0.01
_PAUSE_AFTER_ERROR_SECONDS = 5.0

Runner = Callable[[Path, Settings, Engines, Progress], EvaluationResult]


class _StoppedError(Exception):
    """The application is stopping."""


class EvaluationService:
    def __init__(
        self,
        db: Database,
        events: EventHub,
        settings: Settings,
        engines: Engines,
        model_available: Callable[[], bool],
        *,
        background: bool,
        runner: Runner = run_evaluation,
    ) -> None:
        self._db = db
        self._events = events
        self._settings = settings
        self._engines = engines
        self.model_available = model_available
        self.runner = runner
        self._thread = (
            threading.Thread(target=self._loop, name="evaluation", daemon=True)
            if background
            else None
        )
        self._wake = threading.Event()
        self._stopping = threading.Event()
        # Jobs this process has run: a job that could not be closed is not run again.
        self._attempted: set[int] = set()
        self._reported = 0.0

    # --- For the API ---

    def datasets(self) -> list[DatasetOut]:
        return [
            DatasetOut(version=info.version, documents=info.documents, available=info.available)
            for info in list_datasets(self._settings.eval_dataset_dir)
        ]

    def start_run(self, actor: Actor, request: EvalRunStart) -> EvalRunOut:
        version = self._usable_version(request.dataset_version)
        try:
            folder = dataset_folder(self._settings.eval_dataset_dir, version)
            dataset = load_dataset(folder, verify_files=False)
        except DatasetError as error:
            raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, str(error)) from error
        if not self.model_available():
            raise ApiError(
                ErrorCode.INVALID_STATE_TRANSITION,
                f"The model {self._settings.ollama_model} is not available. Start Ollama and "
                "make sure the model is downloaded, then try again.",
            )
        with self._db.write() as session:
            if _running(session) is not None:
                raise ApiError(
                    ErrorCode.JOB_ALREADY_RUNNING,
                    "An evaluation is already running. Wait until it has finished.",
                )
            now = utc_now()
            run = storage.new_run(
                session,
                dataset_name=dataset.truth.dataset_name,
                dataset_version=dataset.truth.dataset_version,
                model_name=self._settings.ollama_model,
                n_documents=len(dataset.truth.documents),
                started_at=now,
                source="APP",
            )
            payload = {"eval_run_id": run.id, "started_by": actor.user_id, "folder": version}
            session.add(
                Job(
                    job_type=JobType.RUN_EVALUATION.value,
                    payload_json=json.dumps(payload),
                    batch_id=None,
                    status=JobStatus.RUNNING.value,
                    attempts=1,
                    max_attempts=1,
                    run_after=now,
                    locked_at=now,
                    progress=0,
                    created_at=now,
                )
            )
            session.flush()
            self._announce(session, 0)
            created = _to_schema(run, 0.0)
        logger.info("evaluation_started", extra={"eval_run_id": created.id})
        self._wake.set()
        return created

    def _usable_version(self, wanted: str | None) -> str:
        found = list_datasets(self._settings.eval_dataset_dir)
        if wanted is None:
            usable = next((info for info in found if info.available), None)
            if usable is None:
                raise ApiError(
                    ErrorCode.INVALID_STATE_TRANSITION,
                    "No evaluation dataset was found. Generate one with "
                    "evaluation/generate_dataset.py, or set EVAL_DATASET_DIR.",
                )
            return usable.version
        info = next((info for info in found if info.version == wanted), None)
        if info is None:
            raise ApiError(
                ErrorCode.INVALID_STATE_TRANSITION,
                f'The evaluation dataset "{wanted}" does not exist. Generate it with '
                "evaluation/generate_dataset.py.",
            )
        if not info.available:
            raise ApiError(
                ErrorCode.INVALID_STATE_TRANSITION,
                f'The evaluation dataset "{wanted}" cannot be used. {info.problem}',
            )
        return wanted

    def list_runs(self, paging: PageRequest) -> Page[EvalRunOut]:
        with self._db.read() as session:
            query = select(EvalRun).order_by(EvalRun.started_at.desc(), EvalRun.id.desc())
            runs, total = fetch_page(session, query, paging)
            progress = _progress_by_run(session)
            items = [_to_schema(run, progress.get(run.id)) for run in runs]
        return Page(items=items, page=paging.page, page_size=paging.page_size, total=total)

    def get_run(self, run_id: int) -> EvalRunOut:
        with self._db.read() as session:
            run = _get_or_404(session, run_id)
            return _to_schema(run, _progress_by_run(session).get(run.id))

    def list_items(
        self,
        run_id: int,
        paging: PageRequest,
        metric_groups: Sequence[str] = (),
        outcomes: Sequence[str] = (),
    ) -> Page[EvalItemOut]:
        """Empty filters let everything through."""
        with self._db.read() as session:
            _get_or_404(session, run_id)
            query = select(EvalItem).where(EvalItem.eval_run_id == run_id).order_by(EvalItem.id)
            if metric_groups:
                query = query.where(EvalItem.metric_group.in_(metric_groups))
            if outcomes:
                query = query.where(EvalItem.outcome.in_(outcomes))
            rows, total = fetch_page(session, query, paging)
            items = [EvalItemOut.model_validate(row, from_attributes=True) for row in rows]
        return Page(items=items, page=paging.page, page_size=paging.page_size, total=total)

    # --- Running ---

    def start(self) -> None:
        if self._thread is not None:
            self._wake.set()
            self._thread.start()

    def request_stop(self) -> None:
        """A run in progress stops at its next step and is marked failed."""
        self._stopping.set()
        self._wake.set()

    def join(self, grace_seconds: float) -> None:
        """A thread that waits for the model is left behind; the next start marks its run."""
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(grace_seconds)

    def recover(self) -> None:
        """Call once at startup: a run still RUNNING then was cut off and is not repeated."""
        with self._db.write() as session:
            now = utc_now()
            runs = session.scalars(select(EvalRun).where(EvalRun.status == EvalRunStatus.RUNNING))
            for run in runs:
                storage.fail(run, STOPPED_MESSAGE, now)
                storage.record_end(session, SYSTEM, run, _source_of(run))
                logger.warning("evaluation_cut_off", extra={"eval_run_id": run.id})
            for job in _evaluation_jobs(session):
                _close_job(job, now, STOPPED_MESSAGE)

    def run_pending(self) -> bool:
        """Run the waiting evaluation, if there is one, in this thread. Tests call this."""
        with self._db.read() as session:
            job = next(
                (job for job in _evaluation_jobs(session) if job.id not in self._attempted), None
            )
            if job is None:
                return False
            payload = job_repository.payload(job)
        self._attempted.add(job.id)
        self._execute(job.id, payload["eval_run_id"], payload.get("started_by"), payload["folder"])
        return True

    def _loop(self) -> None:
        while not self._stopping.is_set():
            self._wake.wait()
            self._wake.clear()
            try:
                while not self._stopping.is_set() and self.run_pending():
                    pass
            except Exception:
                logger.exception("evaluation_thread_error")
                self._stopping.wait(_PAUSE_AFTER_ERROR_SECONDS)

    def _execute(self, job_id: int, run_id: int, started_by: int | None, folder: str) -> None:
        self._reported = 0.0
        log = {"eval_run_id": run_id, "job_id": job_id}
        result: EvaluationResult | None = None
        message = _UNEXPECTED_MESSAGE
        try:
            result = self.runner(
                dataset_folder(self._settings.eval_dataset_dir, folder),
                self._settings,
                self._engines,
                lambda fraction: self._report(job_id, fraction),
            )
        except (_StoppedError, DatasetError, EvaluationError, PipelineError) as error:
            message = _message(error)
            logger.warning("evaluation_failed", extra=log | {"error_type": type(error).__name__})
        except Exception:
            logger.exception("evaluation_failed", extra=log)
        if self._stopping.is_set() and result is None:
            message = STOPPED_MESSAGE
        actor = Actor.user(started_by) if started_by is not None else SYSTEM
        with self._db.write() as session:
            run = session.get(EvalRun, run_id)
            job = session.get(Job, job_id)
            if run is None or run.status != EvalRunStatus.RUNNING:
                return
            now = utc_now()
            if result is not None:
                storage.complete(session, run, result, "APP")
            else:
                storage.fail(run, message, now)
            if job is not None:
                _close_job(job, now, run.error_message)
            storage.record_end(session, actor, run, "APP")
            self._announce(session, None)
            status = run.status
        logger.info("evaluation_finished", extra=log | {"status": status})

    def _report(self, job_id: int, fraction: float) -> None:
        if self._stopping.is_set():
            raise _StoppedError(STOPPED_MESSAGE)
        fraction = min(max(fraction, 0.0), 1.0)
        if fraction - self._reported < _PROGRESS_STEP:
            return
        self._reported = fraction
        with self._db.write() as session:
            job = session.get(Job, job_id)
            if job is not None and job.status == JobStatus.RUNNING:
                job.progress = fraction
                self._announce(session, fraction)

    def _announce(self, session: Session, progress: float | None) -> None:
        """A change on the global stream: the dashboard reloads the runs."""
        self._events.announce(session, Change(EVALUATION_CHANNEL, None, "evaluation", progress))


def _message(error: Exception) -> str:
    if isinstance(error, PipelineError):
        return error.message
    return str(error) or _UNEXPECTED_MESSAGE


def _running(session: Session) -> EvalRun | None:
    query = select(EvalRun).where(EvalRun.status == EvalRunStatus.RUNNING).limit(1)
    return session.scalars(query).first()


def _evaluation_jobs(session: Session) -> list[Job]:
    """Evaluation jobs that have not ended, oldest first."""
    query = (
        select(Job)
        .where(
            Job.job_type == JobType.RUN_EVALUATION,
            Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
        )
        .order_by(Job.id)
    )
    return list(session.scalars(query))


def _close_job(job: Job, now: str, error: str | None) -> None:
    job.status = (JobStatus.FAILED if error else JobStatus.SUCCEEDED).value
    job.last_error = error
    job.locked_at = None
    job.finished_at = now
    if not error:
        job.progress = 1


def _progress_by_run(session: Session) -> dict[int, float]:
    return {
        job_repository.payload(job)["eval_run_id"]: job.progress
        for job in _evaluation_jobs(session)
    }


def _source_of(run: EvalRun) -> storage.Source:
    environment = json.loads(run.environment_json) if run.environment_json else {}
    return "CLI" if environment.get("source") == "CLI" else "APP"


def _to_schema(run: EvalRun, progress: float | None) -> EvalRunOut:
    environment = json.loads(run.environment_json) if run.environment_json else None
    return EvalRunOut(
        id=run.id,
        status=EvalRunStatus(run.status),
        dataset_name=run.dataset_name,
        dataset_version=run.dataset_version,
        model_name=run.model_name,
        prompt_version=run.prompt_version,
        ocr_engine=run.ocr_engine,
        git_commit=run.git_commit,
        n_documents=run.n_documents,
        started_at=run.started_at,
        finished_at=run.finished_at,
        progress=progress if run.status == EvalRunStatus.RUNNING else None,
        metrics=EvalMetricsOut.model_validate_json(run.metrics_json) if run.metrics_json else None,
        environment=environment,
        error_message=run.error_message,
        source=_source_of(run),
    )


def _get_or_404(session: Session, run_id: int) -> EvalRun:
    run = session.get(EvalRun, run_id)
    if run is None:
        raise not_found("Evaluation run")
    return run
