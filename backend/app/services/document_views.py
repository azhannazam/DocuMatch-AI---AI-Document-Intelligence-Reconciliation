"""How documents and their data look in API responses."""

import json
from collections.abc import Collection

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import (
    BankTransaction,
    Batch,
    BatchStatus,
    Direction,
    DocStatus,
    DocType,
    DocTypeSource,
    Document,
    ExceptionRecord,
    ExceptionStatus,
    FieldValue,
    Invoice,
    Job,
    TransactionSource,
    User,
)
from app.pipelines.normalise import minor_to_text
from app.pipelines.types import OcrEngine, TextSource
from app.repositories import jobs
from app.repositories import records as repository
from app.schemas.common import UserRef
from app.schemas.document import (
    BatchRef,
    DocumentDetail,
    DocumentOut,
    ExtractionOut,
    FieldOut,
    ImportReport,
    LineItemOut,
    PageOut,
    SkippedRowOut,
    TransactionOut,
)
from app.schemas.exceptions import ExceptionRow
from app.services import findings, match_records, review_notes
from app.services.exception_views import exception_rows
from app.services.job_queue import to_ref
from app.services.record_fields import RECORD_TYPES
from app.services.review_notes import ReviewNotes

# Shown with a document; the exceptions page has all of them.
_MAX_EXCEPTIONS = 100


def optional_amount(minor: int | None) -> str | None:
    return None if minor is None else minor_to_text(minor)


def document_out(document: Document, job: Job | None) -> DocumentOut:
    return DocumentOut(
        id=document.id,
        batch_id=document.batch_id,
        doc_type=DocType(document.doc_type),
        doc_type_source=DocTypeSource(document.doc_type_source),
        original_filename=document.original_filename,
        mime_type=document.mime_type,
        file_size_bytes=document.file_size_bytes,
        page_count=document.page_count,
        status=DocStatus(document.status),
        error_code=document.error_code,
        error_message=document.error_message,
        uploaded_by=UserRef.model_validate(document.uploader),
        uploaded_at=document.uploaded_at,
        version=document.version,
        job=to_ref(job) if job else None,
        overall_confidence=document.overall_confidence,
    )


def document_detail(session: Session, document: Document) -> DocumentDetail:
    batch = session.get_one(Batch, document.batch_id)
    notes = review_notes.read(document)
    run = repository.current_run(session, document.id)
    verifier = session.get(User, document.verified_by) if document.verified_by else None
    fields, line_items = _record(session, document, notes)
    job = jobs.active_by_document(session, document.batch_id).get(document.id)
    return DocumentDetail(
        **dict(document_out(document, job)),
        batch=BatchRef(
            id=batch.id,
            name=batch.name,
            status=BatchStatus(batch.status),
            currency=batch.currency,
        ),
        issues=list(notes.issues),
        fields=fields,
        line_items=line_items,
        transaction_count=repository.transaction_count(session, document.id),
        import_report=None
        if notes.imported is None
        else ImportReport(
            imported=notes.imported,
            skipped=[SkippedRowOut.model_validate(row) for row in notes.skipped],
        ),
        extraction=ExtractionOut(
            model_name=run.model_name,
            prompt_version=run.prompt_version,
            schema_version=run.schema_version,
            attempts=run.attempt,
        )
        if run
        else None,
        pages=[
            PageOut(
                number=number,
                text_source=TextSource(source),
                ocr_engine=OcrEngine(engine) if engine else None,
                mean_confidence=confidence,
            )
            for number, source, engine, confidence in repository.page_summaries(
                session, document.id
            )
        ],
        timings=json.loads(document.timings_json or "{}"),
        verified_by=UserRef.model_validate(verifier) if verifier else None,
        verified_at=document.verified_at,
        open_exceptions=_open_exceptions(session, document),
        is_in_approved_match=match_records.has_approved_records(
            session, document.batch_id, [document.id]
        ),
    )


def _open_exceptions(session: Session, document: Document) -> list[ExceptionRow]:
    """About the document or one of its records, as subject or as related record."""
    subjects = findings.document_subjects([document.id], with_documents=True)
    conditions = [
        or_(
            (ExceptionRecord.entity_type == kind) & ExceptionRecord.entity_id.in_(ids),
            (ExceptionRecord.related_entity_type == kind)
            & ExceptionRecord.related_entity_id.in_(ids),
        )
        for kind, ids in subjects.items()
    ]
    query = (
        select(ExceptionRecord)
        .where(
            ExceptionRecord.batch_id == document.batch_id,
            ExceptionRecord.status == ExceptionStatus.OPEN,
            or_(*conditions),
        )
        .order_by(ExceptionRecord.id.desc())
        .limit(_MAX_EXCEPTIONS)
    )
    return exception_rows(session, list(session.scalars(query)))


def _record(
    session: Session, document: Document, notes: ReviewNotes
) -> tuple[list[FieldOut], list[LineItemOut]]:
    record_type = RECORD_TYPES.get(DocType(document.doc_type))
    entity = repository.record_of(session, record_type.entity, document.id) if record_type else None
    if record_type is None or entity is None:
        return [], []
    values = repository.field_values(session, record_type.kind, entity.id)
    fields = [
        _field(values[spec.name], spec.is_critical, notes.field_issues.get(spec.name))
        for spec in record_type.fields
        if spec.name in values
    ]
    if not isinstance(entity, Invoice):
        return fields, []
    return fields, [
        LineItemOut(
            line_no=item.line_no,
            description=item.description,
            quantity=item.quantity,
            unit_price=optional_amount(item.unit_price_minor),
            amount=optional_amount(item.amount_minor),
        )
        for item in repository.line_items(session, entity.id)
    ]


def _field(value: FieldValue, is_critical: bool, issue: str | None) -> FieldOut:
    return FieldOut(
        name=value.field_name,
        ai_value=value.ai_value,
        final_value=value.final_value,
        confidence=value.confidence,
        is_grounded=None if value.is_grounded is None else bool(value.is_grounded),
        is_critical=is_critical,
        page=value.page_number,
        bbox=json.loads(value.bbox_json) if value.bbox_json else None,
        was_corrected=bool(value.was_corrected),
        issue=issue,
    )


def transaction_out(row: BankTransaction, corrected: Collection[int]) -> TransactionOut:
    return TransactionOut(
        id=row.id,
        document_id=row.document_id,
        line_no=row.line_no,
        source_type=TransactionSource(row.source_type),
        txn_date=row.txn_date,
        value_date=row.value_date,
        description=row.description,
        reference=row.reference,
        direction=Direction(row.direction),
        amount_minor=row.amount_minor,
        amount=minor_to_text(row.amount_minor),
        balance_minor=row.balance_minor,
        balance=optional_amount(row.balance_minor),
        currency=row.currency,
        was_corrected=row.id in corrected,
    )
