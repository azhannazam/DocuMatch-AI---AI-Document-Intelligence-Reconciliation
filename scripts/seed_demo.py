"""Load the files in ``sample-data/`` into a new batch named "Demo", as an existing administrator.

Usage, from the repository root:  backend\\.venv\\Scripts\\python scripts\\seed_demo.py
In Docker:                         docker compose exec backend python scripts/seed_demo.py
Add --username NAME to choose the administrator who owns the batch.

Create the administrator first, in the browser or with scripts/create_admin.py. The files go
through the same upload service as the web page, and the running application processes them;
nothing is processed while it is stopped. Run it a second time and it changes nothing.
"""

import argparse
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import select

from app.config import REPO_ROOT, Settings
from app.db import Database
from app.errors import ApiError
from app.models import Batch, User
from app.models.enums import Role
from app.schemas.batch import BatchCreate, BatchOut
from app.schemas.document import UploadResult
from app.services.audit import Actor
from app.services.batches import BatchService
from app.services.documents import DocumentService
from app.services.events import EventHub
from app.services.file_store import FileStore
from app.services.file_validation import clean_filename, kind_of
from app.services.job_queue import JobQueue
from app.services.upload_receiver import ReceivedFile, ReceivedForm

BATCH_NAME = "Demo"
SAMPLES = REPO_ROOT / "sample-data"
# The demo documents use dollars and day-first dates (scripts/generate_sample_data.py).
_BATCH = BatchCreate(name=BATCH_NAME, currency="USD", date_order="DMY")
_NOT_DOCUMENTS = {".md", ".json"}


def sample_files(folder: Path = SAMPLES) -> list[Path]:
    return sorted(
        path for path in folder.iterdir() if path.is_file() and path.suffix not in _NOT_DOCUMENTS
    )


def _find_admin(db: Database, username: str | None) -> User | None:
    query = select(User).where(User.role == Role.ADMIN.value, User.is_active == 1)
    if username is not None:
        query = query.where(User.username == username)
    with db.read() as session:
        return session.scalars(query.order_by(User.id)).first()


def _existing_batch(db: Database) -> Batch | None:
    with db.read() as session:
        return session.scalars(select(Batch).where(Batch.name == BATCH_NAME)).first()


def _received(files: FileStore, path: Path) -> ReceivedFile:
    """The file as the upload route would hand it over: copied to the temporary folder."""
    received = ReceivedFile(clean_filename(path.name))
    try:
        received.kind = kind_of(received.filename)
    except ApiError as rejection:
        received.rejection = rejection
        return received
    content = path.read_bytes()
    received.path = files.new_temp_path()
    received.path.write_bytes(content)
    received.size = len(content)
    received.sha256 = hashlib.sha256(content).hexdigest()
    return received


def _load(
    settings: Settings, db: Database, files: FileStore, admin: User, form: ReceivedForm
) -> tuple[BatchOut, UploadResult]:
    events = EventHub()
    queue = JobQueue(db, events)
    actor = Actor.user(admin.id)
    batch = BatchService(db, files, queue, events).create_batch(actor, _BATCH)
    documents = DocumentService(
        db,
        files,
        queue,
        events,
        max_pdf_pages=settings.max_pdf_pages,
        max_files_per_batch=settings.max_files_per_batch,
    )
    return batch, documents.ingest(actor, batch.id, form)


def seed(settings: Settings, username: str | None = None, folder: Path = SAMPLES) -> int:
    if not settings.db_path.is_file():
        print(f"There is no database in {settings.data_dir}. Start the application first.")
        return 1
    db = Database(settings.db_path)
    try:
        db.migrate()
        admin = _find_admin(db, username)
        if admin is None:
            who = f"named '{username}'" if username else "yet"
            print(
                f"There is no active administrator {who}. Create one in the browser "
                "or with scripts/create_admin.py, then run this again."
            )
            return 1
        existing = _existing_batch(db)
        if existing is not None:
            print(
                f"A batch named '{BATCH_NAME}' already exists (number {existing.id}). "
                "Nothing was changed. Delete that batch in the application to load it again."
            )
            return 0

        files = FileStore(settings.data_dir)
        files.prepare()
        form = ReceivedForm(files=[_received(files, path) for path in sample_files(folder)])
        try:
            if all(received.rejection is not None for received in form.files):
                print(f"No file in {folder} can be loaded. Nothing was changed.")
                return 1
            batch, result = _load(settings, db, files, admin, form)
        except ApiError as error:
            print(f"The files could not be loaded: {error.message}")
            return 1
        finally:
            for received in form.files:
                if received.path is not None:
                    received.path.unlink(missing_ok=True)
    finally:
        db.dispose()

    print(f"Batch '{BATCH_NAME}' (number {batch.id}) created for {admin.username}.")
    print(f"Files queued for processing: {len(result.accepted)}.")
    for rejected in result.rejected:
        print(f"  Not loaded: {rejected.filename}: {rejected.message}")
    print(
        "The running application reads them now; this takes a few minutes with the language "
        "model. The transaction listing then asks you to confirm its columns."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--username", help="the administrator who owns the batch (default: the first one)"
    )
    arguments = parser.parse_args(argv)
    return seed(Settings(), arguments.username)


if __name__ == "__main__":
    raise SystemExit(main())
