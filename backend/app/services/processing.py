"""Turns one stored file into data: read, classify, extract, store."""

import hashlib
import logging
import time
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, cast

from app.db import Database
from app.errors import ErrorCode
from app.models import Batch, DocStatus, DocType, DocTypeSource, Document
from app.pipelines.assist import MatchAssistant
from app.pipelines.classify import classify
from app.pipelines.confidence import statement_confidence
from app.pipelines.extraction import Extractor
from app.pipelines.statement_pdf import read_statement
from app.pipelines.types import (
    DateOrder,
    ExtractionAttempt,
    ExtractionFailedError,
    ExtractionResult,
    PageText,
    PipelineError,
)
from app.services import review_notes
from app.services import settings as settings_service
from app.services.file_store import FileStore
from app.services.file_validation import SPREADSHEET_MIME_TYPES
from app.services.job_queue import ClaimedJob, DocumentJob, JobQueue
from app.services.mappings import MappingService
from app.services.record_fields import RECORD_TYPES, STATEMENT_TYPES
from app.services.results import Findings, ResultStore, load_pages
from app.services.review_notes import ReviewNotes, UsedMapping

logger = logging.getLogger(__name__)

_READ_SHARE = 0.6
_UNKNOWN_TYPE = "The document type could not be recognised. Choose the type to continue."
_NO_ROWS = "No transactions were found."


class PageReading(Protocol):
    def read(
        self, path: Path, mime_type: str, image_dir: Path, on_page: Callable[[int, int], None]
    ) -> tuple[PageText, ...]: ...


class FieldExtraction(Protocol):
    def extract(
        self,
        doc_type: DocType,
        pages: tuple[PageText, ...],
        batch_currency: str,
        date_order: DateOrder | None,
    ) -> tuple[ExtractionResult, tuple[ExtractionAttempt, ...]]: ...

    def needs_review(
        self, doc_type: DocType, result: ExtractionResult, threshold: float
    ) -> bool: ...


@dataclass(frozen=True, slots=True)
class Engines:
    """The parts that need Ollama or an OCR engine. Tests and CI replace them."""

    reader: PageReading
    extractor: FieldExtraction
    # Settles unclear document types. None leaves them to a reviewer.
    ask_llm: Callable[[str, list[str]], str | None] | None = None
    # Reads unclear bank descriptions and explains suggestions. None works without the model.
    assistant: MatchAssistant | None = None


class JobInterruptedError(Exception):
    """The application is stopping, or someone else has taken over the job."""


@dataclass(frozen=True, slots=True)
class _Task:
    path: Path | None
    sha256: str
    mime_type: str
    doc_type: DocType
    detect_type: bool
    currency: str
    date_order: DateOrder | None
    mapping: UsedMapping | None
    # The setting review_confidence_threshold.
    threshold: float


class DocumentProcessor:
    def __init__(
        self,
        db: Database,
        files: FileStore,
        queue: JobQueue,
        store: ResultStore,
        mappings: MappingService,
        engines: Engines,
    ) -> None:
        self._db = db
        self._files = files
        self._queue = queue
        self._store = store
        self._mappings = mappings
        self._engines = engines

    def process(self, claimed: DocumentJob) -> None:
        """Run a claimed job to its end. Every failure is stored, none is raised."""
        findings = Findings(DocType.UNKNOWN)
        with self._files.page_workspace() as workspace:
            try:
                task = self._load(claimed)
                findings.doc_type = task.doc_type
                with _timed(findings, "total"):
                    self._run(claimed, task, findings, workspace)
                self._store.complete(claimed, findings)
            except JobInterruptedError:
                logger.info("job_interrupted", extra=claimed.log_context)
            except PipelineError as error:
                if isinstance(error, ExtractionFailedError):
                    findings.attempts = error.attempts
                self._store.fail(
                    claimed, findings, error.code, error.message, retryable=error.retryable
                )
            except Exception as error:
                _log_unexpected(error, claimed)
                code, message = _describe(error)
                findings.pages = None  # Storing them may be what failed.
                self._store.fail(claimed, findings, code, message, retryable=False)

    def _load(self, claimed: DocumentJob) -> _Task:
        with self._db.read() as session:
            document = session.get(Document, claimed.document_id)
            batch = session.get(Batch, claimed.batch_id)
            if document is None or batch is None:
                raise JobInterruptedError
            detect_type = document.doc_type_source == DocTypeSource.AUTO
            return _Task(
                path=self._files.locate(document.stored_path),
                sha256=document.sha256,
                mime_type=document.mime_type,
                doc_type=DocType.UNKNOWN if detect_type else DocType(document.doc_type),
                detect_type=detect_type,
                currency=batch.currency,
                date_order=DateOrder(batch.date_order) if batch.date_order else None,
                mapping=review_notes.read(document).mapping,
                threshold=settings_service.load(session).review_confidence_threshold,
            )

    def _run(self, claimed: DocumentJob, task: _Task, findings: Findings, workspace: Path) -> None:
        if task.path is None:
            raise PipelineError(
                "CORRUPT_FILE", "The stored file is missing. Delete the document and upload it."
            )
        with task.path.open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != task.sha256:
                raise PipelineError(
                    "CORRUPT_FILE",
                    "The stored file has changed since the upload. Delete it and upload it again.",
                )
        if task.mime_type in SPREADSHEET_MIME_TYPES:
            self._import_table(task, task.path, findings)
        else:
            pages = self._read_pages(claimed, task, task.path, findings, workspace)
            self._extract(claimed, task, task.path, pages, findings)

    def _import_table(self, task: _Task, path: Path, findings: Findings) -> None:
        if task.detect_type:
            findings.doc_type = DocType.TRANSACTION_LISTING
        elif task.doc_type not in STATEMENT_TYPES:
            raise PipelineError(
                ErrorCode.UNSUPPORTED_FILE_TYPE,
                "A spreadsheet can only be a bank statement or a transaction listing. "
                "Change the type of the document.",
            )
        with _timed(findings, "importing"):
            imported = self._mappings.import_automatically(
                path, task.mime_type, task.date_order, task.mapping, task.currency
            )
        if imported is None:
            findings.status = DocStatus.MAPPING_REQUIRED
            return
        findings.statement, findings.notes = imported
        findings.confidence = statement_confidence(findings.statement, ())
        findings.status = import_status(findings.notes)

    def _read_pages(
        self,
        claimed: DocumentJob,
        task: _Task,
        path: Path,
        findings: Findings,
        workspace: Path,
    ) -> tuple[PageText, ...]:
        if claimed.pages_stored:  # By an earlier attempt of this same job.
            with self._db.read() as session:
                return load_pages(session, claimed.document_id)

        def on_page(done: int, total: int) -> None:
            _stop_if_abandoned(claimed)
            self._queue.report_progress(
                claimed, DocStatus.OCR_RUNNING, _READ_SHARE * done / max(total, 1)
            )

        with _timed(findings, "reading"):
            pages = self._engines.reader.read(path, task.mime_type, workspace, on_page)
        findings.pages = pages
        findings.images = workspace
        return pages

    def _extract(
        self,
        claimed: DocumentJob,
        task: _Task,
        path: Path,
        pages: tuple[PageText, ...],
        findings: Findings,
    ) -> None:
        _stop_if_abandoned(claimed)
        self._queue.report_progress(claimed, DocStatus.EXTRACTING, _READ_SHARE)
        if task.detect_type:
            with _timed(findings, "classifying"):
                findings.doc_type = classify(pages, self._engines.ask_llm)
            _stop_if_abandoned(claimed)
        doc_type = findings.doc_type
        if doc_type in RECORD_TYPES:
            with _timed(findings, "extracting"):
                result, findings.attempts = self._engines.extractor.extract(
                    doc_type, pages, task.currency, task.date_order
                )
            findings.record = result
            currency = next((item.value for item in result.fields if item.name == "currency"), None)
            foreign = review_notes.record_currency_issue(currency, task.currency)
            findings.notes = ReviewNotes(issues=(*result.issues, *foreign))
            needs_review = self._engines.extractor.needs_review(doc_type, result, task.threshold)
            if not foreign and not needs_review:
                findings.status = DocStatus.EXTRACTED
        elif doc_type in STATEMENT_TYPES:
            with _timed(findings, "extracting"):
                statement, findings.attempts = read_statement(
                    path, pages, task.date_order, cast("Extractor", self._engines.extractor)
                )
            extra = () if statement.rows or statement.issues else (_NO_ROWS,)
            findings.statement = statement
            findings.confidence = statement_confidence(statement, pages)
            findings.notes = ReviewNotes.of_import(statement, None, task.currency, extra)
            if not statement.used_llm:
                findings.status = import_status(findings.notes)
        else:
            findings.notes = ReviewNotes(issues=(_UNKNOWN_TYPE,))


def import_status(notes: ReviewNotes) -> DocStatus:
    return DocStatus.NEEDS_REVIEW if notes.issues else DocStatus.EXTRACTED


def _stop_if_abandoned(claimed: DocumentJob) -> None:
    if claimed.abandoned.is_set():
        raise JobInterruptedError


@contextmanager
def _timed(findings: Findings, stage: str) -> Iterator[None]:
    started = time.perf_counter()
    try:
        yield
    finally:
        findings.timings[stage] = round((time.perf_counter() - started) * 1000)


def _describe(error: Exception) -> tuple[str, str]:
    if isinstance(error, OSError):
        return ErrorCode.INTERNAL_ERROR, (
            "A file could not be read or written. Check the free disk space and try again."
        )
    if isinstance(error, MemoryError):
        return ErrorCode.INTERNAL_ERROR, "This file needs more memory than is available."
    return ErrorCode.INTERNAL_ERROR, "Something went wrong while processing this document."


def _log_unexpected(error: Exception, claimed: ClaimedJob) -> None:
    """Log where it happened but not the message, which may quote the document."""
    frames = traceback.extract_tb(error.__traceback__)
    logger.error(
        "job_crashed",
        extra=claimed.log_context
        | {
            "error_type": type(error).__name__,
            "stack": [f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in frames],
        },
    )
