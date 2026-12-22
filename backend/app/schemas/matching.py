from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from app.engines.types import MatchStatus, MatchType
from app.models.enums import DocType, MatchingRunStatus, MatchOrigin
from app.schemas.common import RequestModel, UserRef, has_unprintable_characters
from app.schemas.document import BatchTransactionOut, DocumentOut, InvoiceOut, ReceiptOut
from app.schemas.exceptions import ExceptionRow
from app.schemas.job import JobOut


def _readable(value: str) -> str:
    if has_unprintable_characters(
        value.replace("\r\n", "\n").replace("\n", " ").replace("\t", " ")
    ):
        raise ValueError("must not contain control characters")
    return value


# Line breaks are allowed in notes.
Note = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
    AfterValidator(_readable),
]
RowId = Annotated[int, Field(ge=1, le=2**63 - 1)]


class RuleCheckOut(BaseModel):
    rule: str
    passed: bool
    detail: str
    is_gate: bool


class ScoreOut(BaseModel):
    amount: float
    identifier: float
    supplier: float
    date: float
    receipt: float
    total: float


class MatchInvoice(InvoiceOut):
    allocated_here_minor: int
    allocated_here: str


class MatchTransaction(BatchTransactionOut):
    allocated_here_minor: int
    allocated_here: str


class MatchOut(BaseModel):
    id: int
    batch_id: int
    match_type: MatchType
    origin: MatchOrigin
    status: MatchStatus
    score: float | None
    score_breakdown: ScoreOut | None
    rule_checks: list[RuleCheckOut]
    all_gates_passed: bool
    ai_rationale: str | None
    invoices: list[MatchInvoice]
    transactions: list[MatchTransaction]
    receipts: list[ReceiptOut]
    # Payments minus what the invoices still owe.
    difference_minor: int
    difference: str
    decided_by: UserRef | None
    decided_at: str | None
    decision_note: str | None
    created_at: str


class CandidateOut(BaseModel):
    transaction: BatchTransactionOut
    remaining_minor: int
    remaining: str
    checks: list[RuleCheckOut]
    score: ScoreOut
    all_gates_passed: bool
    was_rejected: bool


class MatchDetail(MatchOut):
    candidates: list[CandidateOut]


class AllocationIn(RequestModel):
    invoice_id: RowId
    bank_transaction_id: RowId
    amount_minor: Annotated[int, Field(ge=1, le=10**14)]


class ManualMatch(RequestModel):
    invoice_ids: Annotated[list[RowId], Field(min_length=1, max_length=50)]
    bank_transaction_ids: Annotated[list[RowId], Field(min_length=1, max_length=50)]
    receipt_ids: Annotated[list[RowId], Field(max_length=50, default_factory=list)]
    allocations: Annotated[list[AllocationIn], Field(max_length=100)] | None = None
    justification: Note | None = None


class OptionalNote(RequestModel):
    note: Note | None = None


class RequiredNote(RequestModel):
    note: Note


class ExceptionDecision(RequestModel):
    ids: Annotated[list[RowId], Field(min_length=1, max_length=200)]
    decision: Literal["APPROVE", "REJECT"]
    note: Note


class Decided(BaseModel):
    decided: int


class ExceptionDetail(ExceptionRow):
    evidence: dict[str, object]
    rule_description: str
    documents: list[DocumentOut]
    invoices: list[InvoiceOut]
    receipts: list[ReceiptOut]
    transactions: list[BatchTransactionOut]
    match: MatchOut | None


class RunStats(BaseModel):
    auto_matched: int
    suggested: int
    kept: int
    exceptions_open: int
    ai_available: bool | None
    duration_ms: int


class MatchingRunOut(BaseModel):
    id: int
    status: MatchingRunStatus
    started_by: UserRef | None
    started_at: str
    finished_at: str | None
    stats: RunStats | None


class DocumentSummary(BaseModel):
    total: int
    by_type: dict[DocType, int]
    needs_review: int
    failed: int
    in_progress: int


class InvoiceSummary(BaseModel):
    total: int
    reconciled: int
    suggested: int
    partially_matched: int
    unmatched: int
    total_minor: int
    # "total" is the number of invoices, so the amount has its own name like reconciled_amount.
    total_amount: str
    reconciled_minor: int
    reconciled_amount: str


class TransactionSummary(BaseModel):
    total: int
    debits: int
    reconciled: int
    suggested: int
    partially_matched: int
    unmatched_debits: int
    twins: int
    only_in_statement: int
    only_in_listing: int


class ReceiptSummary(BaseModel):
    total: int
    linked: int


class MatchSummary(BaseModel):
    auto_matched: int
    approved: int
    suggested: int
    rejected: int


class ExceptionSummary(BaseModel):
    open: int
    by_type: dict[str, int]
    by_severity: dict[str, int]


class MatchingSummary(BaseModel):
    last_run: MatchingRunOut | None
    is_stale: bool
    job: JobOut | None


class BatchSummary(BaseModel):
    documents: DocumentSummary
    invoices: InvoiceSummary
    transactions: TransactionSummary
    receipts: ReceiptSummary
    matches: MatchSummary
    exceptions: ExceptionSummary
    matching: MatchingSummary
