"""Builds the services once per application instance."""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.clients.ollama import OllamaClient
from app.config import Settings
from app.db import Database
from app.schemas.settings import MatchingSettings
from app.security import LoginLimiter, Passwords, Sessions, load_or_create_secret
from app.services import batch_data
from app.services.batches import BatchService
from app.services.documents import DocumentService
from app.services.engines import build_engines
from app.services.events import EventHub
from app.services.exception_service import ExceptionService
from app.services.file_store import FileStore
from app.services.health import HealthService
from app.services.job_queue import BatchJob, ClaimedJob, DocumentJob, JobQueue
from app.services.mappings import MappingService
from app.services.matches import MatchService
from app.services.matching import MatchingService
from app.services.processing import DocumentProcessor, Engines
from app.services.record_lists import RecordLists
from app.services.results import ResultStore
from app.services.reviews import ReviewService
from app.services.settings import SettingsService
from app.services.summary import SummaryService
from app.services.users import UserService
from app.services.worker import Worker

_SHUTDOWN_GRACE_SECONDS = 3.0


@dataclass(frozen=True, slots=True)
class Container:
    settings: Settings
    db: Database
    files: FileStore
    sessions: Sessions
    limiter: LoginLimiter
    ollama: OllamaClient
    users: UserService
    batches: BatchService
    documents: DocumentService
    health: HealthService
    events: EventHub
    queue: JobQueue
    worker: Worker
    reviews: ReviewService
    mappings: MappingService
    records: RecordLists
    settings_service: SettingsService
    matching: MatchingService
    matches: MatchService
    exceptions: ExceptionService
    summary: SummaryService

    def start(self) -> None:
        """Begin background work. Call on the event loop that serves the requests."""
        self.events.open()
        self.worker.start()

    def close(self) -> None:
        self.events.close()
        # Closing its connections makes a waiting model call fail at once in most cases.
        self.worker.stop(_SHUTDOWN_GRACE_SECONDS, before_waiting=self.ollama.close)
        self.db.dispose()


def build_container(settings: Settings, engines: Engines | None = None) -> Container:
    """Prepare the data directory, migrate the database and wire the services."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    files = FileStore(settings.data_dir)
    files.prepare()
    db = Database(settings.db_path)
    db.migrate()
    secret = (
        settings.session_secret.get_secret_value()
        if settings.session_secret
        else load_or_create_secret(settings.data_dir / "secret.key")
    )
    sessions = Sessions(secret, settings.session_idle_hours * 3600)
    limiter = LoginLimiter()
    ollama = OllamaClient(
        settings.ollama_base_url,
        settings.ollama_model,
        timeout_seconds=settings.llm_timeout_seconds,
    )
    events = EventHub()
    queue = JobQueue(db, events)
    mappings = MappingService(db, files, events)
    store = ResultStore(db, files, queue)
    parts = engines or build_engines(settings, ollama)
    processor = DocumentProcessor(db, files, queue, store, mappings, parts)
    matching = MatchingService(db, queue, events, parts.assistant)

    def process(claimed: ClaimedJob) -> None:
        if isinstance(claimed, DocumentJob):
            processor.process(claimed)
        elif isinstance(claimed, BatchJob):
            matching.process(claimed)

    def settings_changed(session: Session, changed: MatchingSettings) -> None:
        batch_data.settings_changed(session, events, changed)

    documents = DocumentService(
        db,
        files,
        queue,
        events,
        max_pdf_pages=settings.max_pdf_pages,
        max_files_per_batch=settings.max_files_per_batch,
    )
    documents.recover_files()
    queue.recover()
    return Container(
        settings=settings,
        db=db,
        files=files,
        sessions=sessions,
        limiter=limiter,
        ollama=ollama,
        users=UserService(db, Passwords(), sessions, limiter),
        batches=BatchService(db, files, queue, events),
        documents=documents,
        health=HealthService(db, ollama, settings.ollama_model, settings.max_upload_mb),
        events=events,
        queue=queue,
        worker=Worker(queue, process, settings.job_workers),
        reviews=ReviewService(db, queue, events),
        mappings=mappings,
        records=RecordLists(db),
        settings_service=SettingsService(db, settings_changed),
        matching=matching,
        matches=MatchService(db, events),
        exceptions=ExceptionService(db, events),
        summary=SummaryService(db, queue),
    )
