"""Builds the services once per application instance."""

from dataclasses import dataclass

from app.clients.ollama import OllamaClient
from app.config import Settings
from app.db import Database
from app.security import LoginLimiter, Passwords, Sessions, load_or_create_secret
from app.services.batches import BatchService
from app.services.documents import DocumentService
from app.services.file_store import FileStore
from app.services.health import HealthService
from app.services.users import UserService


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

    def close(self) -> None:
        self.ollama.close()
        self.db.dispose()


def build_container(settings: Settings) -> Container:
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
    ollama = OllamaClient(settings.ollama_base_url, settings.ollama_model)
    documents = DocumentService(
        db,
        files,
        max_pdf_pages=settings.max_pdf_pages,
        max_files_per_batch=settings.max_files_per_batch,
    )
    documents.recover_files()
    return Container(
        settings=settings,
        db=db,
        files=files,
        sessions=sessions,
        limiter=limiter,
        ollama=ollama,
        users=UserService(db, Passwords(), sessions, limiter),
        batches=BatchService(db, files),
        documents=documents,
        health=HealthService(db, ollama, settings.ollama_model, settings.max_upload_mb),
    )
