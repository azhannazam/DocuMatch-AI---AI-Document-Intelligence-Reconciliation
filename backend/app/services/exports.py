"""Excel and PDF reports of a batch: requested by a person, built by the export worker (E22)."""

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import Database
from app.engines.types import MatchStatus
from app.errors import ApiError, ErrorCode, not_found
from app.models import Batch, Export, ExportFormat, ExportStatus, User
from app.repositories import audit as audit_repository
from app.repositories import records
from app.repositories.paging import PageRequest, fetch_page
from app.repositories.records import RecordFilter
from app.schemas.common import Page, UserRef
from app.schemas.export import ExportOut
from app.services import audit
from app.services.audit import Action, Actor, EntityType
from app.services.audit_log import batch_entries
from app.services.batches import get_or_404 as get_batch
from app.services.exception_service import ExceptionFilter, exception_query
from app.services.exception_views import exception_rows, users_by_id
from app.services.export_content import (
    UNMATCHED_STATUSES,
    BatchInfo,
    ExportContent,
    matched_pairs,
)
from app.services.export_pdf import build_pdf
from app.services.export_xlsx import build_xlsx
from app.services.file_store import FileStore
from app.services.job_queue import ExportJob, JobQueue
from app.services.match_views import match_outs
from app.services.matches import MatchFilter, match_query
from app.services.record_views import invoice_rows, transaction_rows
from app.services.summary import batch_summary
from app.timeutil import utc_now

logger = logging.getLogger(__name__)

Builder = Callable[[ExportContent], bytes]


@dataclass(frozen=True, slots=True)
class FileKind:
    extension: str
    media_type: str


KINDS = {
    ExportFormat.XLSX: FileKind(
        "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    ),
    ExportFormat.PDF: FileKind("pdf", "application/pdf"),
}
# Looked up when a job runs, so that tests can make a builder fail.
BUILDERS: dict[ExportFormat, Builder] = {
    ExportFormat.XLSX: build_xlsx,
    ExportFormat.PDF: build_pdf,
}
_EVERYTHING = PageRequest(1, 2**31)
_DISK_PROBLEM = "The file could not be written. Check the free disk space and try again."
_BUILD_PROBLEM = (
    "The report could not be generated. Try again; if it fails again, report the problem."
)


@dataclass(frozen=True, slots=True)
class ExportFile:
    path: Path
    filename: str
    media_type: str


def _get_or_404(session: Session, export_id: int) -> Export:
    export = session.get(Export, export_id)
    if export is None:
        raise not_found("Export")
    return export


class ExportService:
    def __init__(self, db: Database, files: FileStore, queue: JobQueue) -> None:
        self._db = db
        self._files = files
        self._queue = queue

    # --- For the API ---

    def request(self, actor: Actor, batch_id: int, export_format: ExportFormat) -> ExportOut:
        """Allowed on a closed batch, because an export changes no business data."""
        with self._db.write() as session:
            get_batch(session, batch_id)
            export = Export(
                id=audit_repository.next_entity_id(session, Export, EntityType.EXPORT),
                batch_id=batch_id,
                format=export_format.value,
                status=ExportStatus.PENDING.value,
                created_by=actor.user_id,
                created_at=utc_now(),
            )
            session.add(export)
            session.flush()
            job = self._queue.enqueue_export(session, export)
            audit.record(
                session,
                actor,
                Action.EXPORT_REQUESTED,
                EntityType.EXPORT,
                export.id,
                batch_id=batch_id,
                after={"format": export.format, "status": export.status},
                metadata={"job_id": job.id},
            )
            return self._outs(session, [export])[0]

    def list_exports(self, batch_id: int, paging: PageRequest) -> Page[ExportOut]:
        with self._db.read() as session:
            get_batch(session, batch_id)
            query = (
                select(Export)
                .where(Export.batch_id == batch_id)
                .order_by(Export.created_at.desc(), Export.id.desc())
            )
            exports, total = fetch_page(session, query, paging)
            items = self._outs(session, exports)
        return Page(items=items, page=paging.page, page_size=paging.page_size, total=total)

    def get_export(self, export_id: int) -> ExportOut:
        with self._db.read() as session:
            return self._outs(session, [_get_or_404(session, export_id)])[0]

    def download(self, export_id: int) -> ExportFile:
        with self._db.read() as session:
            export = _get_or_404(session, export_id)
            if export.status != ExportStatus.READY or export.file_path is None:
                raise ApiError(
                    ErrorCode.INVALID_STATE_TRANSITION,
                    "This export has failed. Start a new one."
                    if export.status == ExportStatus.FAILED
                    else "This export is not ready yet.",
                )
            path = self._files.locate_export(export.file_path)
            if path is None:
                logger.error("export_file_missing", extra={"export_id": export_id})
                raise ApiError(
                    ErrorCode.NOT_FOUND, "The export file is missing. Start a new export."
                )
            kind = KINDS[ExportFormat(export.format)]
            filename = f"documatch-{export.batch_id}-{export.id}.{kind.extension}"
            return ExportFile(path, filename, kind.media_type)

    def _outs(self, session: Session, exports: list[Export]) -> list[ExportOut]:
        users = users_by_id(session, [export.created_by for export in exports])
        result = []
        for export in exports:
            path = self._files.locate_export(export.file_path) if export.file_path else None
            result.append(
                ExportOut(
                    id=export.id,
                    batch_id=export.batch_id,
                    format=ExportFormat(export.format),
                    status=ExportStatus(export.status),
                    created_by=users.get(export.created_by)
                    or UserRef(id=export.created_by, display_name=""),
                    created_at=export.created_at,
                    finished_at=export.finished_at,
                    error_message=export.error_message,
                    file_size_bytes=path.stat().st_size if path else None,
                )
            )
        return result

    # --- For the export worker ---

    def process(self, claimed: ExportJob) -> None:
        """Read in one snapshot, build outside any transaction, then store file and status
        together. Every failure ends as a FAILED export with a message, and leaves no file.
        """
        found = self._read(claimed.export_id)
        if found is None:
            self._fail(claimed, "The export no longer exists.")
            return
        content, export_format = found
        try:
            data = BUILDERS[export_format](content)
            temp = self._files.write_temp(data)
        except OSError as error:
            self._log_failure(claimed, error)
            self._fail(claimed, _DISK_PROBLEM)
            return
        except Exception as error:
            self._log_failure(claimed, error)
            self._fail(claimed, _BUILD_PROBLEM)
            return
        try:
            self._store(claimed, export_format, temp, data)
        except OSError as error:
            self._log_failure(claimed, error)
            self._fail(claimed, _DISK_PROBLEM)
        finally:
            temp.unlink(missing_ok=True)

    @staticmethod
    def _log_failure(claimed: ExportJob, error: Exception) -> None:
        # Only the type: the message may quote document content.
        logger.error(
            "export_failed", extra=claimed.log_context | {"error_type": type(error).__name__}
        )

    def _read(self, export_id: int) -> tuple[ExportContent, ExportFormat] | None:
        with self._db.read() as session:
            export = session.get(Export, export_id)
            if export is None:
                return None
            batch = session.get_one(Batch, export.batch_id)
            creator = session.get(User, export.created_by)
            allocating = MatchFilter(statuses=(MatchStatus.AUTO_MATCHED, MatchStatus.APPROVED))
            groups = list(session.scalars(match_query(batch.id, allocating)))
            unmatched = RecordFilter(statuses=[status.value for status in UNMATCHED_STATUSES])
            invoices, _ = records.invoice_page(session, batch.id, _EVERYTHING, unmatched)
            lines, _ = records.batch_transaction_page(
                session, batch.id, _EVERYTHING, unmatched, None, None
            )
            exceptions = list(session.scalars(exception_query(batch.id, ExceptionFilter())))
            content = ExportContent(
                batch=BatchInfo(
                    id=batch.id,
                    name=batch.name,
                    currency=batch.currency,
                    period_start=batch.period_start,
                    period_end=batch.period_end,
                    status=batch.status,
                    closed_at=batch.closed_at,
                ),
                generated_at=utc_now(),
                generated_by=creator.display_name if creator else "",
                summary=batch_summary(session, self._queue, batch),
                matched=matched_pairs(match_outs(session, groups)),
                unmatched_invoices=invoice_rows(session, invoices),
                unmatched_transactions=transaction_rows(session, lines),
                exceptions=exception_rows(session, exceptions),
                audit=batch_entries(session, batch.id),
            )
            return content, ExportFormat(export.format)

    def _store(
        self, claimed: ExportJob, export_format: ExportFormat, temp: Path, data: bytes
    ) -> None:
        stored = FileStore.export_path(
            claimed.batch_id, claimed.export_id, KINDS[export_format].extension
        )
        placed = False
        try:
            with self._db.write() as session:
                job = self._queue.lock_batch_job(session, claimed)
                if job is None:
                    return  # The batch was deleted, or the application is stopping.
                export = session.get_one(Export, claimed.export_id)
                self._files.place_export(temp, stored)
                placed = True
                export.status = ExportStatus.READY.value
                export.file_path = stored
                export.finished_at = utc_now()
                audit.record(
                    session,
                    Actor.user(export.created_by),
                    Action.EXPORT_GENERATED,
                    EntityType.EXPORT,
                    export.id,
                    batch_id=export.batch_id,
                    after={"status": export.status},
                    metadata={
                        "format": export.format,
                        "sha256": hashlib.sha256(data).hexdigest(),
                        "bytes": len(data),
                        "job_id": job.id,
                    },
                )
                self._queue.finish_batch_job(session, job)
        except BaseException:
            if placed:
                self._files.remove_export(stored)
            raise

    def _fail(self, claimed: ExportJob, message: str) -> None:
        with self._db.write() as session:
            job = self._queue.lock_batch_job(session, claimed)
            if job is not None:
                self._queue.finish_batch_job(session, job, message)

    # --- At startup ---

    def recover_files(self) -> None:
        """Remove what a crash or a deleted batch left behind. Call before the worker starts."""
        with self._db.read() as session:
            kept = set(
                session.scalars(
                    select(Export.file_path).where(
                        Export.status == ExportStatus.READY, Export.file_path.is_not(None)
                    )
                )
            )
        self._files.recover_exports({path for path in kept if path is not None})
