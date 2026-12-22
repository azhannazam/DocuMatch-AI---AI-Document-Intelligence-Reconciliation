"""The boundary between the engines and the services that load data and store results.

Money is in integer minor units, dates are ISO text. An invoice or receipt without a printed
currency carries the currency of its batch.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class MatchType(StrEnum):
    ONE_TO_ONE = "ONE_TO_ONE"
    # One payment, several invoices.
    ONE_TO_MANY = "ONE_TO_MANY"
    # Several payments, one invoice.
    MANY_TO_ONE = "MANY_TO_ONE"


class MatchStatus(StrEnum):
    SUGGESTED = "SUGGESTED"
    AUTO_MATCHED = "AUTO_MATCHED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class ExceptionType(StrEnum):
    DUPLICATE_INVOICE = "DUPLICATE_INVOICE"
    DUPLICATE_PAYMENT = "DUPLICATE_PAYMENT"
    AMOUNT_MISMATCH = "AMOUNT_MISMATCH"
    ARITHMETIC_MISMATCH = "ARITHMETIC_MISMATCH"
    MISSING_PAYMENT = "MISSING_PAYMENT"
    MISSING_INVOICE = "MISSING_INVOICE"
    MISSING_RECEIPT = "MISSING_RECEIPT"
    SUSPICIOUS_TRANSACTION = "SUSPICIOUS_TRANSACTION"
    LOW_CONFIDENCE_EXTRACTION = "LOW_CONFIDENCE_EXTRACTION"
    EXTRACTION_FAILED = "EXTRACTION_FAILED"
    DATE_ANOMALY = "DATE_ANOMALY"
    CURRENCY_MISMATCH = "CURRENCY_MISMATCH"


class Severity(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class SubjectType(StrEnum):
    DOCUMENT = "DOCUMENT"
    INVOICE = "INVOICE"
    RECEIPT = "RECEIPT"
    BANK_TRANSACTION = "BANK_TRANSACTION"
    MATCH_GROUP = "MATCH_GROUP"


SUSPICIOUS_RULES = ("SUS-1", "SUS-2", "SUS-3", "SUS-4", "SUS-5", "SUS-6", "SUS-7")


@dataclass(frozen=True, slots=True)
class EngineConfig:
    """The settings of specification 6.4 that the engines use, with their defaults."""

    amount_tolerance_minor: int = 0
    payment_window_days_before: int = 0
    payment_window_days_after: int = 90
    auto_match_min_score: float = 85
    auto_match_min_margin: float = 10
    supplier_similarity_min: float = 85
    expect_receipts: bool = False
    round_amount_threshold_minor: int = 100_000
    duplicate_payment_window_days: int = 7
    enabled_suspicious_rules: frozenset[str] = frozenset(SUSPICIOUS_RULES)


# --- Facts ---


@dataclass(frozen=True, slots=True)
class InvoiceFact:
    id: int
    document_id: int
    # The document is EXTRACTED or VERIFIED. Otherwise it can only lead to suggestions.
    is_checked: bool
    number: str | None
    number_norm: str | None
    supplier: str | None
    supplier_norm: str | None
    invoice_date: str | None
    due_date: str | None
    currency: str
    total_minor: int | None


@dataclass(frozen=True, slots=True)
class AiHint:
    """What the model read in a bank description. Helps to find candidates; never passes a gate."""

    counterparty: str | None = None
    references: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TransactionFact:
    id: int
    document_id: int
    is_checked: bool
    # BANK_STATEMENT or TRANSACTION_LISTING.
    source_type: str
    line_no: int
    txn_date: str
    description: str
    reference: str | None
    reference_norm: str | None
    # DEBIT or CREDIT.
    direction: str
    amount_minor: int
    currency: str
    hint: AiHint | None = None


@dataclass(frozen=True, slots=True)
class ReceiptFact:
    id: int
    document_id: int
    is_checked: bool
    number: str | None
    payee: str | None
    payee_norm: str | None
    payment_date: str | None
    amount_minor: int | None
    currency: str
    # Normalised number of the invoice it says it pays.
    invoice_number_norm: str | None


@dataclass(frozen=True, slots=True)
class GroupFact:
    """A stored match. Maps ids to allocated minor units; both sides add up to the same amount."""

    id: int
    status: MatchStatus
    pair_key: str
    invoices: Mapping[int, int]
    transactions: Mapping[int, int]
    receipt_ids: tuple[int, ...] = ()


# --- Matching ---


@dataclass(frozen=True, slots=True)
class MatchingInput:
    currency: str
    invoices: tuple[InvoiceFact, ...]
    transactions: tuple[TransactionFact, ...]
    receipts: tuple[ReceiptFact, ...]
    # Only APPROVED ones: what a person decided stays, everything else is worked out again.
    approved: tuple[GroupFact, ...] = ()
    rejected: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class RuleCheck:
    """``is_gate``: one of the four deterministic gates. The others explain why a match that passes
    them still needs a person, such as a second candidate that fits as well.
    """

    rule: str
    passed: bool
    # In words for a reviewer.
    detail: str
    is_gate: bool = True


@dataclass(frozen=True, slots=True)
class ScoreBreakdown:
    """Points out of 40, 35, 15, 10 and 5. ``total`` is capped at 100."""

    amount: float
    identifier: float
    supplier: float
    date: float
    receipt: float
    total: float


@dataclass(frozen=True, slots=True)
class Candidate:
    transaction_id: int
    invoice_id: int
    checks: tuple[RuleCheck, ...]
    score: ScoreBreakdown

    @property
    def all_gates_passed(self) -> bool:
        return all(check.passed for check in self.checks if check.is_gate)


@dataclass(frozen=True, slots=True)
class Proposal:
    """A match to store. ``status`` is AUTO_MATCHED or SUGGESTED."""

    match_type: MatchType
    status: MatchStatus
    pair_key: str
    invoices: Mapping[int, int]
    transactions: Mapping[int, int]
    receipt_ids: tuple[int, ...]
    checks: tuple[RuleCheck, ...]
    all_gates_passed: bool
    score: ScoreBreakdown
    # The best candidates when several fit about as well, for an explanation by the model.
    ambiguous: tuple[Candidate, ...] = ()


@dataclass(frozen=True, slots=True)
class MatchingPlan:
    proposals: tuple[Proposal, ...]
    # From the line that is left out to the line of the other source that stands for the payment.
    twins: Mapping[int, int]
    # Names found in the descriptions by rules, by transaction id. Only where one was found.
    counterparties: Mapping[int, str]


# --- Validation ---


@dataclass(frozen=True, slots=True)
class DocumentFact:
    id: int
    filename: str
    doc_type: str
    status: str
    error_code: str | None
    error_message: str | None
    # The reviewer's notes of app.services.review_notes.
    issues: tuple[str, ...]
    field_issues: Mapping[str, str]
    confidence: float | None
    # Printed currencies that are not the batch's.
    other_currencies: tuple[str, ...] = ()
    # Why the sums or balances do not agree, from app.services.arithmetic.
    arithmetic_issues: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ValidationInput:
    currency: str
    period_start: str | None
    period_end: str | None
    documents: tuple[DocumentFact, ...]
    invoices: tuple[InvoiceFact, ...]
    transactions: tuple[TransactionFact, ...]
    receipts: tuple[ReceiptFact, ...]
    # Every group that is not REJECTED.
    groups: tuple[GroupFact, ...]
    twins: Mapping[int, int]
    counterparties: Mapping[int, str]
    # False until matching has run once. A payment cannot be called missing before.
    has_matching: bool
    # Page text by document id. None leaves DUP-4 out, which is too slow for every click.
    texts: Mapping[int, str] | None = None


@dataclass(frozen=True, slots=True)
class Finding:
    """Something that is wrong or odd.

    ``dedupe_key`` identifies the condition across runs. ``evidence`` is shown to the reviewer and
    is also what a decision was based on: when it changes, a decided exception opens again. So it
    holds only facts that matter (amounts, dates, numbers, ids), as JSON values.
    """

    type: ExceptionType
    rule_code: str
    severity: Severity
    subject_type: SubjectType
    subject_id: int
    dedupe_key: str
    # One sentence for the list.
    message: str
    evidence: Mapping[str, Any] = field(default_factory=dict)
    related_type: SubjectType | None = None
    related_id: int | None = None


def pair_key(invoice_ids: Mapping[int, int], transaction_ids: Mapping[int, int]) -> str:
    """``BT:500|INV:10``. Receipts are only evidence, so they are not part of a pairing."""
    members = [f"BT:{number}" for number in sorted(transaction_ids)]
    return "|".join(members + [f"INV:{number}" for number in sorted(invoice_ids)])
