"""Uploading, listing, serving and deleting documents."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.db import Database
from app.errors import ApiError, ErrorCode, ErrorDetail, invalid_field, not_found
from app.models import Batch, BatchStatus, DocStatus, DocType, DocTypeSource, Document
from app.repositories import audit as audit_repository
from app.repositories import documents as repository
from app.repositories import jobs as job_repository
from app.repositories import records
from app.repositories.paging import PageRequest
from app.schemas.common import Page
from app.schemas.document import (
    AcceptedFile,
    DocumentDetail,
    DocumentOut,
    PageTextOut,
    RejectedFile,
    RunOut,
    TechnicalDetail,
    UploadResult,
)
from app.services import audit
from app.services.audit import Action, Actor, EntityType
from app.services.batches import get_or_404 as get_batch
from app.services.batches import require_not_closed
from app.services.document_access import get_or_404
from app.services.document_views import document_detail, document_out
from app.services.events import Change, EventHub
from app.services.file_store import FileStore
from app.services.file_validation import SPREADSHEET_MIME_TYPES
from app.services.job_queue import JobQueue
from app.services.record_fields import RECORD_TYPES
from app.services.upload_receiver import ReceivedFile, ReceivedForm
from app.timeutil import utc_now

logger = logging.getLogger(__name__)

AUTO = "AUTO"
_INLINE_MIME_TYPES = {"application/pdf", "image/png", "image/jpeg"}


@dataclass(frozen=True, slots=True)
class DocumentFile:
    path: Path
    filename: str
    mime_type: str

    @property
    def can_display_inline(self) -> bool:
        return self.mime_type in _INLINE_MIME_TYPES


def _snapshot(document: Document) -> dict[str, Any]:
    return {
        "original_filename": document.original_filename,
        "sha256": document.sha256,
        "file_size_bytes": document.file_size_bytes,
        "doc_type": document.doc_type,
        "doc_type_source": document.doc_type_source,
        "status": document.status,
    }


def _parse_doc_type(value: str) -> tuple[DocType, DocTypeSource]:
    if value == AUTO:
        return DocType.UNKNOWN, DocTypeSource.AUTO
    choices = [doc_type for doc_type in DocType if doc_type is not DocType.UNKNOWN]
    if value not in choices:
        raise invalid_field("doc_type", f"must be one of {', '.join([AUTO, *choices])}")
    return DocType(value), DocTypeSource.USER


def _require_open(batch: Batch) -> None:
    require_not_closed(batch)
    # Also while it is PROCESSING: files arrive one request at a time (contract, section 3).
    if batch.status not in {BatchStatus.OPEN, BatchStatus.PROCESSING}:
        raise ApiError(
            ErrorCode.INVALID_STATE_TRANSITION, "Files can only be added while the batch is open."
        )


class DocumentService:
    def __init__(
        self,
        db: Database,
        files: FileStore,
        queue: JobQueue,
        events: EventHub,
        *,
        max_pdf_pages: int,
        max_files_per_batch: int,
    ) -> None:
        self._db = db
        self._files = files
        self._queue = queue
        self._events = events
        self._max_pdf_pages = max_pdf_pages
        self._max_files_per_batch = max_files_per_batch

    # --- Upload ---

    def require_uploadable(self, batch_id: int) -> None:
        """Fail early, before a large body is received. Checked again for every file."""
        with self._db.read() as session:
            _require_open(get_batch(session, batch_id))

    def ingest(self, actor: Actor, batch_id: int, form: ReceivedForm) -> UploadResult:
        """Store each file in its own transaction, so that one bad file does not undo the rest."""
        doc_type, source = _parse_doc_type(form.doc_type)
        accepted: list[AcceptedFile] = []
        rejections: list[tuple[str, ApiError]] = []
        for file in form.files:
            try:
                accepted.append(self._ingest_file(actor, batch_id, file, doc_type, source))
            except ApiError as error:
                rejections.append((file.filename, error))
                logger.info("upload_rejected", extra={"batch_id": batch_id, "code": error.code})
            except Exception:
                # Files before this one are already stored, so the caller must get their result.
                logger.exception("upload_failed", extra={"batch_id": batch_id})
                message = "This file could not be stored. Check the free disk space."
                rejections.append((file.filename, ApiError(ErrorCode.INTERNAL_ERROR, message)))
        if not accepted:
            raise _all_rejected(rejections)
        return UploadResult(
            accepted=accepted,
            rejected=[
                RejectedFile(filename=name, code=error.code, message=error.message)
                for name, error in rejections
            ],
        )

    def _ingest_file(
        self,
        actor: Actor,
        batch_id: int,
        file: ReceivedFile,
        doc_type: DocType,
        source: DocTypeSource,
    ) -> AcceptedFile:
        if file.rejection is not None:
            raise file.rejection
        if file.kind is None or file.path is None:
            raise AssertionError("A received file has either a rejection or content.")
        if file.kind.mime_type in SPREADSHEET_MIME_TYPES and doc_type in RECORD_TYPES:
            raise ApiError(
                ErrorCode.UNSUPPORTED_FILE_TYPE,
                "A spreadsheet can only be a bank statement or a transaction listing.",
            )
        page_count = file.kind.check(file.path, self._max_pdf_pages)

        placed: str | None = None
        try:
            with self._db.write() as session:
                self._require_room(session, batch_id, file.sha256)
                document_id = audit_repository.next_entity_id(
                    session, Document, EntityType.DOCUMENT
                )
                document = Document(
                    id=document_id,
                    batch_id=batch_id,
                    doc_type=doc_type.value,
                    doc_type_source=source.value,
                    original_filename=file.filename,
                    stored_path=self._files.stored_path(
                        batch_id, document_id, file.sha256, file.kind.extension
                    ),
                    mime_type=file.kind.mime_type,
                    file_size_bytes=file.size,
                    sha256=file.sha256,
                    page_count=page_count,
                    status=DocStatus.UPLOADED.value,
                    uploaded_by=actor.user_id,
                    uploaded_at=utc_now(),
                )
                session.add(document)
                session.flush()
                job_id = self._queue.enqueue(session, document).id
                audit.record(
                    session,
                    actor,
                    Action.DOCUMENT_UPLOADED,
                    EntityType.DOCUMENT,
                    document_id,
                    batch_id=batch_id,
                    after=_snapshot(document),
                )
                # Last step before the commit, so a stored row always has its file.
                placed = document.stored_path
                self._files.place(file.path, placed)
        except BaseException:
            if placed is not None:
                self._files.discard(placed)
            raise
        logger.info("document_uploaded", extra={"batch_id": batch_id, "document_id": document_id})
        return AcceptedFile(
            document_id=document_id,
            filename=file.filename,
            status=DocStatus.QUEUED,
            job_id=job_id,
        )

    def _require_room(self, session: Session, batch_id: int, sha256: str) -> None:
        _require_open(get_batch(session, batch_id))
        existing = repository.find_by_hash(session, batch_id, sha256)
        if existing is not None:
            raise ApiError(
                ErrorCode.DUPLICATE_UPLOAD,
                f'This file is already in the batch as "{existing.original_filename}" '
                f"(document {existing.id}).",
            )
        if repository.count_in_batch(session, batch_id) >= self._max_files_per_batch:
            raise ApiError(
                ErrorCode.TOO_MANY_FILES,
                f"This batch already holds the maximum of {self._max_files_per_batch} files.",
            )

    # --- Reading ---

    def list_documents(
        self,
        batch_id: int,
        paging: PageRequest,
        doc_type: DocType | None,
        status: DocStatus | None,
        filename_contains: str,
    ) -> Page[DocumentOut]:
        with self._db.read() as session:
            get_batch(session, batch_id)
            jobs = job_repository.active_by_document(session, batch_id)
            documents, total = repository.list_page(
                session, batch_id, paging, doc_type, status, filename_contains
            )
            return Page[DocumentOut](
                items=[document_out(document, jobs.get(document.id)) for document in documents],
                page=paging.page,
                page_size=paging.page_size,
                total=total,
            )

    def get_document(self, document_id: int) -> DocumentDetail:
        with self._db.read() as session:
            return document_detail(session, get_or_404(session, document_id))

    def get_technical(self, document_id: int) -> TechnicalDetail:
        with self._db.read() as session:
            get_or_404(session, document_id)
            return TechnicalDetail(
                pages=[
                    PageTextOut(number=number, text=text)
                    for number, text in records.page_texts(session, document_id)
                ],
                runs=[RunOut.model_validate(run) for run in records.runs(session, document_id)],
            )

    def get_page_image(self, document_id: int, number: int) -> Path:
        with self._db.read() as session:
            get_or_404(session, document_id)
            stored_path = records.page_image_path(session, document_id, number)
            path = self._files.locate(stored_path) if stored_path else None
            if path is None:
                raise not_found("Page image")
            return path

    def get_file(self, document_id: int) -> DocumentFile:
        with self._db.read() as session:
            document = get_or_404(session, document_id)
            path = self._files.locate(document.stored_path)
            if path is None:
                logger.error("stored_file_missing", extra={"document_id": document_id})
                raise ApiError(ErrorCode.NOT_FOUND, "The stored file is missing.")
            return DocumentFile(path, document.original_filename, document.mime_type)

    # --- Deleting ---

    def delete_document(self, actor: Actor, document_id: int) -> None:
        with self._files.removal() as removal, self._db.write() as session:
            document = get_or_404(session, document_id)
            batch_id = document.batch_id
            require_not_closed(get_batch(session, batch_id))
            self._queue.require_not_running(session, document)
            before = _snapshot(document)
            self._queue.cancel_queued(session, document)
            records.delete_records(session, [document_id])
            session.delete(document)
            session.flush()
            self._queue.refresh_batch(session, batch_id)
            self._events.announce(session, Change(batch_id))
            audit.record(
                session,
                actor,
                Action.DOCUMENT_DELETED,
                EntityType.DOCUMENT,
                document_id,
                batch_id=batch_id,
                before=before,
            )
            removal.stage(self._files.document_dir(batch_id, document_id))

    def recover_files(self) -> None:
        """Finish or undo file removals that a crash interrupted. Call once at startup."""
        # Under the write lock, so that a removal in progress elsewhere is not mistaken for one.
        with self._db.write() as session:

            def row_exists(ids: Sequence[int]) -> bool:
                return session.get(Batch if len(ids) == 1 else Document, ids[-1]) is not None

            self._files.recover(row_exists)
            used = {path.rpartition("/")[0] for path in records.all_image_paths(session)}
            self._files.remove_unused_pages(used)


def _all_rejected(rejections: list[tuple[str, ApiError]]) -> ApiError:
    first = rejections[0][1]
    return ApiError(
        first.code, first.message, [ErrorDetail(name, error.message) for name, error in rejections]
    )
