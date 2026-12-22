"""Stores what processing found. Everything is replaced in one transaction, and only if the job is
still the one the document is waiting for.
"""

import json
import logging
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.db import Database
from app.models import (
    Batch,
    DocStatus,
    DocType,
    Document,
    DocumentPage,
    ExtractionRun,
    FieldValue,
    Invoice,
    InvoiceLineItem,
)
from app.pipelines import normalise
from app.pipelines.confidence import document_confidence
from app.pipelines.types import (
    ExtractedField,
    ExtractionAttempt,
    ExtractionResult,
    LineItem,
    OcrEngine,
    PageText,
    RunStatus,
    StatementResult,
    TextSource,
    Token,
)
from app.repositories import records as repository
from app.schemas.common import has_unprintable_characters
from app.services import audit, batch_data, review_notes
from app.services.audit import AI, SYSTEM, Action, Actor, EntityType
from app.services.file_store import FileStore
from app.services.job_queue import DocumentJob, JobQueue
from app.services.record_fields import MAX_TEXT, RECORD_TYPES, FieldSpec, Kind
from app.services.review_notes import ReviewNotes
from app.timeutil import utc_now

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class Findings:
    """What is known about a document so far. Filled in step by step, so that a failure can still
    store what came before it.
    """

    doc_type: DocType
    # None when the pages are already stored or there are none.
    pages: tuple[PageText, ...] | None = None
    images: Path | None = None
    attempts: tuple[ExtractionAttempt, ...] = ()
    record: ExtractionResult | None = None
    statement: StatementResult | None = None
    notes: ReviewNotes = field(default_factory=ReviewNotes)
    status: DocStatus = DocStatus.NEEDS_REVIEW
    timings: dict[str, int] = field(default_factory=dict)
    # Of a statement or listing. That of an invoice or receipt follows from its fields.
    confidence: float | None = None


class ResultStore:
    def __init__(self, db: Database, files: FileStore, queue: JobQueue) -> None:
        self._db = db
        self._files = files
        self._queue = queue

    def complete(self, claimed: DocumentJob, findings: Findings) -> None:
        with (
            self._files.page_swap(claimed.batch_id, claimed.document_id) as swap,
            self._db.write() as session,
        ):
            current = self._queue.lock_current(session, claimed)
            if current is None:
                logger.info("result_discarded", extra=claimed.log_context)
                return
            job, document = current
            if findings.pages is not None and findings.images is not None:
                _replace_pages(session, document, findings.pages, swap.place(findings.images))
            _add_runs(session, document, findings.attempts)
            notes = replace_records(session, document, findings, SYSTEM)
            document.doc_type = findings.doc_type.value
            document.status = findings.status.value
            document.error_code = document.error_message = None
            document.timings_json = json.dumps(findings.timings)
            document.version += 1
            review_notes.write(document, notes)
            self._queue.succeed(session, job, document)
            batch_data.settle(session, None, document.batch_id, [document.id])
            audit.record(
                session,
                AI if findings.attempts else SYSTEM,
                Action.EXTRACTION_COMPLETED,
                EntityType.DOCUMENT,
                document.id,
                batch_id=document.batch_id,
                after=_outcome(document),
                metadata=_job_metadata(claimed)
                | model_metadata(findings.attempts)
                | import_metadata(findings.statement, notes),
            )
        logger.info(
            "document_processed",
            extra=claimed.log_context | {"duration_ms": findings.timings.get("total")},
        )

    def fail(
        self, claimed: DocumentJob, findings: Findings, code: str, message: str, *, retryable: bool
    ) -> None:
        with (
            self._files.page_swap(claimed.batch_id, claimed.document_id) as swap,
            self._db.write() as session,
        ):
            current = self._queue.lock_current(session, claimed)
            if current is None:
                return
            job, document = current
            pages_stored = claimed.pages_stored
            if findings.pages is not None and findings.images is not None:
                # Kept so that a retry need not read them again and the reviewer can see them.
                _replace_pages(session, document, findings.pages, swap.place(findings.images))
                pages_stored = True
            _add_runs(session, document, findings.attempts)
            if retryable and job.attempts < job.max_attempts:
                self._queue.retry_later(session, job, document, message, pages_stored=pages_stored)
                logger.warning(
                    "job_will_be_retried",
                    extra=claimed.log_context | {"code": code, "attempt": job.attempts},
                )
                return
            document.timings_json = json.dumps(findings.timings)
            self._queue.fail(session, job, document, code, message)
            audit.record(
                session,
                AI if findings.attempts else SYSTEM,
                Action.EXTRACTION_FAILED,
                EntityType.DOCUMENT,
                document.id,
                batch_id=document.batch_id,
                after=_outcome(document),
                metadata=_job_metadata(claimed) | model_metadata(findings.attempts),
            )
        logger.warning("document_failed", extra=claimed.log_context | {"code": code})


def _outcome(document: Document) -> dict[str, Any]:
    outcome = {"status": document.status, "doc_type": document.doc_type}
    if document.error_code is not None:
        outcome["error_code"] = document.error_code
    return outcome


def _job_metadata(claimed: DocumentJob) -> dict[str, Any]:
    return {"job_id": claimed.id, "attempt": claimed.attempt}


def model_metadata(attempts: tuple[ExtractionAttempt, ...]) -> dict[str, Any]:
    if not attempts:
        return {}
    last = attempts[-1]
    return {
        "model_name": last.model_name,
        "prompt_version": last.prompt_version,
        "schema_version": last.schema_version,
        "model_calls": len(attempts),
    }


def import_metadata(statement: StatementResult | None, notes: ReviewNotes) -> dict[str, Any]:
    if statement is None:
        return {}
    metadata: dict[str, Any] = {
        "imported": len(statement.rows),
        "skipped": len(statement.skipped),
    }
    if notes.mapping is not None and notes.mapping.profile_name is not None:
        metadata["profile_name"] = notes.mapping.profile_name
    return metadata


# --- Pages and runs ---


def _replace_pages(
    session: Session, document: Document, pages: tuple[PageText, ...], directory: str
) -> None:
    repository.delete_pages(session, document.id)
    for page in pages:
        session.add(
            DocumentPage(
                document_id=document.id,
                page_number=page.number,
                image_path=f"{directory}/{page.number}.png",
                text_source=page.source.value,
                ocr_engine=page.engine.value if page.engine else None,
                page_text=page.text,
                tokens_json=json.dumps(
                    [
                        {"text": token.text, "conf": token.confidence, "bbox": token.box}
                        for token in page.tokens
                    ],
                    ensure_ascii=False,
                ),
                mean_confidence=page.mean_confidence,
            )
        )
    document.page_count = len(pages)


def load_pages(session: Session, document_id: int) -> tuple[PageText, ...]:
    return tuple(
        PageText(
            number=page.page_number,
            source=TextSource(page.text_source),
            engine=OcrEngine(page.ocr_engine) if page.ocr_engine else None,
            text=page.page_text,
            tokens=tuple(
                Token(token["text"], token["conf"], tuple(token["bbox"]))
                for token in json.loads(page.tokens_json or "[]")
            ),
            mean_confidence=page.mean_confidence or 0.0,
        )
        for page in repository.pages(session, document_id)
    )


def _add_runs(
    session: Session, document: Document, attempts: tuple[ExtractionAttempt, ...]
) -> None:
    """Add this processing's model calls. Earlier ones stay for traceability, marked as old."""
    repository.retire_runs(session, document.id)
    now = utc_now()
    any_success = any(attempt.status is RunStatus.SUCCESS for attempt in attempts)
    for attempt in attempts:
        is_current = attempt.status is RunStatus.SUCCESS if any_success else attempt is attempts[-1]
        session.add(
            ExtractionRun(
                document_id=document.id,
                model_name=attempt.model_name,
                prompt_version=attempt.prompt_version,
                schema_version=attempt.schema_version,
                attempt=attempt.attempt,
                status=attempt.status.value,
                raw_response=attempt.raw_response,
                parsed_json=None
                if attempt.parsed is None
                else json.dumps(attempt.parsed, ensure_ascii=False),
                error_detail=attempt.error,
                duration_ms=attempt.duration_ms,
                is_current=int(is_current),
                created_at=now,
            )
        )
    session.flush()


# --- Business data ---


def replace_records(
    session: Session, document: Document, findings: Findings, actor: Actor
) -> ReviewNotes:
    """Replace the document's business data and return the notes that go with it. Sets the
    document's confidence as well.
    """
    batch_data.delete_document_records(
        session, document.batch_id, [document.id], actor, "The document's data was replaced."
    )
    document.overall_confidence = None
    if findings.statement is not None:
        _add_transactions(session, document, findings.doc_type, findings.statement)
        document.overall_confidence = findings.confidence
    if findings.record is None:
        return findings.notes
    field_issues = _add_record(session, document, findings.doc_type, findings.record)
    document.overall_confidence = document_confidence(
        findings.doc_type, {item.name: item.confidence for item in findings.record.fields}
    )
    return replace(findings.notes, field_issues=field_issues)


def _add_record(
    session: Session, document: Document, doc_type: DocType, result: ExtractionResult
) -> dict[str, str]:
    """Add the invoice or receipt. Returns what is wrong with single fields."""
    record_type = RECORD_TYPES[doc_type]
    entity = record_type.entity(document_id=document.id, batch_id=document.batch_id)
    found = {item.name: item for item in result.fields}
    issues = {item.name: item.issue for item in result.fields if item.issue}
    values: dict[str, str | None] = {}
    for spec in record_type.fields:
        extracted = found.get(spec.name)
        value = extracted.value if extracted else None
        if value is not None:
            value = _storable(spec, value)
            if value is None:
                issues.setdefault(spec.name, "The value could not be read. Enter it by hand.")
        spec.store(entity, value)
        values[spec.name] = value
    session.add(entity)
    session.flush()
    for spec in record_type.fields:
        extracted = found.get(spec.name)
        session.add(
            FieldValue(
                entity_type=record_type.kind.value,
                entity_id=entity.id,
                field_name=spec.name,
                ai_value=_model_answer(extracted, values[spec.name]),
                final_value=values[spec.name],
                is_grounded=int(extracted.is_grounded) if extracted and extracted.value else None,
                confidence=extracted.confidence if extracted else None,
                page_number=extracted.page if extracted else None,
                bbox_json=json.dumps(extracted.box) if extracted and extracted.box else None,
            )
        )
    if isinstance(entity, Invoice):
        add_line_items(session, entity, result.line_items)
    return issues


def _model_answer(extracted: ExtractedField | None, stored: str | None) -> str | None:
    """What the model said, even when the document's own text was used instead."""
    if extracted is None:
        return None
    return extracted.model_value or stored or extracted.value


def _storable(spec: FieldSpec, value: str) -> str | None:
    """The value as it is kept, or None if it does not fit. Text is cleaned instead of refused."""
    if spec.kind is Kind.TEXT:
        cleaned = "".join(" " if has_unprintable_characters(char) else char for char in value)
        value = re.sub(r"\s+", " ", cleaned)[:MAX_TEXT]
    try:
        return spec.parse(value)
    except ValueError:
        return None


def add_line_items(session: Session, invoice: Invoice, items: tuple[LineItem, ...]) -> None:
    for number, item in enumerate(items, 1):
        session.add(
            InvoiceLineItem(
                invoice_id=invoice.id,
                line_no=number,
                description=item.description,
                quantity=item.quantity,
                unit_price_minor=item.unit_price_minor,
                amount_minor=item.amount_minor,
            )
        )
    session.flush()


def _add_transactions(
    session: Session, document: Document, doc_type: DocType, result: StatementResult
) -> None:
    currency = session.get_one(Batch, document.batch_id).currency
    repository.add_transactions(
        session,
        [
            {
                "document_id": document.id,
                "batch_id": document.batch_id,
                "source_type": doc_type.value,
                "line_no": row.line_no,
                "txn_date": row.txn_date,
                "value_date": row.value_date,
                "description": row.description,
                "reference": row.reference,
                "reference_norm": normalise.identifier(row.reference) if row.reference else None,
                "direction": row.direction,
                "amount_minor": row.amount_minor,
                "currency": row.currency or currency,
                "balance_minor": row.balance_minor,
            }
            for row in result.rows
        ],
    )
