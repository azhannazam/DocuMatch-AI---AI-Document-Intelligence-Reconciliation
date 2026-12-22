from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from app.models.enums import (
    BatchStatus,
    Direction,
    DocStatus,
    DocType,
    DocTypeSource,
    ReconciliationStatus,
    TransactionSource,
)
from app.pipelines.types import OcrEngine, RunStatus, TextSource
from app.schemas.common import RequestModel, UserRef
from app.schemas.exceptions import ExceptionRow
from app.schemas.job import JobRef


class DocumentOut(BaseModel):
    id: int
    batch_id: int
    doc_type: DocType
    doc_type_source: DocTypeSource
    original_filename: str
    mime_type: str
    file_size_bytes: int
    page_count: int | None
    status: DocStatus
    error_code: str | None
    error_message: str | None
    uploaded_by: UserRef
    uploaded_at: str
    version: int
    job: JobRef | None
    overall_confidence: float | None


class BatchRef(BaseModel):
    id: int
    name: str
    status: BatchStatus
    currency: str


class FieldOut(BaseModel):
    name: str
    ai_value: str | None
    final_value: str | None
    confidence: float | None
    is_grounded: bool | None
    is_critical: bool
    page: int | None
    # x0, y0, x1, y1 as fractions of the page.
    bbox: tuple[float, float, float, float] | None
    was_corrected: bool
    issue: str | None


class LineItemOut(BaseModel):
    line_no: int
    description: str | None
    quantity: float | None
    unit_price: str | None
    amount: str | None


class SkippedRowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    row: int
    reason: str


class ImportReport(BaseModel):
    imported: int
    skipped: list[SkippedRowOut]


class ExtractionOut(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    model_name: str
    prompt_version: str
    schema_version: str
    attempts: int


class PageOut(BaseModel):
    number: int
    text_source: TextSource
    ocr_engine: OcrEngine | None
    mean_confidence: float | None


class DocumentDetail(DocumentOut):
    batch: BatchRef
    issues: list[str]
    fields: list[FieldOut]
    line_items: list[LineItemOut]
    transaction_count: int
    import_report: ImportReport | None
    extraction: ExtractionOut | None
    pages: list[PageOut]
    # Milliseconds per stage.
    timings: dict[str, int]
    verified_by: UserRef | None
    verified_at: str | None
    open_exceptions: list[ExceptionRow]
    is_in_approved_match: bool


class PageTextOut(BaseModel):
    number: int
    text: str


class RunOut(BaseModel):
    model_config = ConfigDict(protected_namespaces=(), from_attributes=True)

    attempt: int
    status: RunStatus
    model_name: str
    prompt_version: str
    schema_version: str
    raw_response: str | None
    error_detail: str | None
    duration_ms: int | None
    is_current: bool
    created_at: str


class TechnicalDetail(BaseModel):
    pages: list[PageTextOut]
    runs: list[RunOut]


# --- Requests. Values are checked by the service, which can name the exact row. ---

Version = Annotated[int, Field(ge=1)]
Value = Annotated[str, StringConstraints(max_length=2000)]
RowNumber = Annotated[int, Field(ge=1, le=2**63 - 1)]


def _not_unknown(doc_type: DocType) -> DocType:
    if doc_type is DocType.UNKNOWN:
        raise ValueError("choose a document type")
    return doc_type


class VersionedRequest(RequestModel):
    version: Version


class TypeChange(VersionedRequest):
    doc_type: Annotated[DocType, AfterValidator(_not_unknown)]


class FieldCorrection(RequestModel):
    name: Annotated[str, StringConstraints(max_length=100)]
    value: Value | None


class LineItemCorrection(RequestModel):
    description: Value | None = None
    quantity: Annotated[float, Field(ge=0, le=1e12, allow_inf_nan=False)] | None = None
    unit_price: Value | None = None
    amount: Value | None = None


class TransactionCorrection(RequestModel):
    id: RowNumber
    txn_date: Value | None = None
    description: Value | None = None
    reference: Value | None = None
    direction: Direction | None = None
    amount: Value | None = None
    value_date: Value | None = None
    balance: Value | None = None


class NewTransaction(RequestModel):
    txn_date: Value
    description: Value
    direction: Direction
    amount: Value
    reference: Value | None = None
    value_date: Value | None = None
    balance: Value | None = None
    # The transaction above which the new one goes. None puts it at the end.
    before_id: RowNumber | None = None


class Corrections(VersionedRequest):
    fields: Annotated[list[FieldCorrection], Field(max_length=100, default_factory=list)]
    # Replaces all line items.
    line_items: Annotated[list[LineItemCorrection], Field(max_length=1000)] | None = None
    transactions: Annotated[
        list[TransactionCorrection], Field(max_length=1000, default_factory=list)
    ]
    new_transactions: Annotated[list[NewTransaction], Field(max_length=200, default_factory=list)]
    deleted_transactions: Annotated[list[RowNumber], Field(max_length=1000, default_factory=list)]


# --- Lists over a batch ---


class RecordOut(BaseModel):
    id: int
    document_id: int
    filename: str
    document_status: DocStatus


class InvoiceOut(RecordOut):
    invoice_number: str | None
    supplier_name: str | None
    invoice_date: str | None
    due_date: str | None
    currency: str | None
    total_minor: int | None
    total: str | None
    reconciliation_status: ReconciliationStatus
    # By automatic and approved matches.
    allocated_minor: int
    allocated: str
    outstanding_minor: int | None
    outstanding: str | None
    confidence: float | None


class ReceiptOut(RecordOut):
    receipt_number: str | None
    payee_name: str | None
    payment_date: str | None
    currency: str | None
    amount_minor: int | None
    amount: str | None
    reconciliation_status: ReconciliationStatus
    confidence: float | None


class TransactionOut(BaseModel):
    id: int
    document_id: int
    line_no: int
    source_type: TransactionSource
    txn_date: str
    value_date: str | None
    description: str
    reference: str | None
    direction: Direction
    amount_minor: int
    amount: str
    balance_minor: int | None
    balance: str | None
    currency: str
    was_corrected: bool


class AiHintOut(BaseModel):
    counterparty: str | None
    references: list[str]


class BatchTransactionOut(TransactionOut):
    filename: str
    reconciliation_status: ReconciliationStatus
    allocated_minor: int
    allocated: str
    counterparty_name: str | None
    # What the model read in the description. Only helps to find candidates (contract, section 4).
    ai_hint: AiHintOut | None = None
    # The line of the other source that stands for this payment, when this one is its twin.
    twin_of: int | None


class AcceptedFile(BaseModel):
    document_id: int
    filename: str
    status: DocStatus
    job_id: int | None


class RejectedFile(BaseModel):
    filename: str
    code: str
    message: str


class UploadResult(BaseModel):
    accepted: list[AcceptedFile]
    rejected: list[RejectedFile]
