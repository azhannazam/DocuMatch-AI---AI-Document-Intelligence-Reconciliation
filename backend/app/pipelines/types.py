"""The boundary between the pipelines and the service that runs them and stores the results.

Boxes are ``(x0, y0, x1, y1)`` as fractions of the page, from the top left, so they fit any
rendering of it. Money is in integer minor units. Dates are ISO text.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

Box = tuple[float, float, float, float]


class TextSource(StrEnum):
    TEXT_LAYER = "TEXT_LAYER"
    OCR = "OCR"


class OcrEngine(StrEnum):
    PADDLEOCR = "PADDLEOCR"
    TESSERACT = "TESSERACT"


class DateOrder(StrEnum):
    DMY = "DMY"
    MDY = "MDY"


@dataclass(frozen=True, slots=True)
class Token:
    text: str
    # 1.0 for a text layer.
    confidence: float
    box: Box


@dataclass(frozen=True, slots=True)
class PageText:
    number: int
    source: TextSource
    engine: OcrEngine | None
    # Lines in reading order, separated by newlines.
    text: str
    tokens: tuple[Token, ...]
    mean_confidence: float


@dataclass(frozen=True, slots=True)
class ExtractedField:
    """One value the model or a parser read. ``value`` is normalised text: ISO dates, amounts such
    as "1080.00", three-letter currencies. None means it is absent or could not be read safely.
    """

    name: str
    value: str | None
    is_grounded: bool
    page: int | None = None
    box: Box | None = None
    # Why a value was dropped or needs attention, in words a reviewer understands.
    issue: str | None = None
    # What the model answered, when ``value`` was taken from the document instead.
    model_value: str | None = None
    # From 0 to 1, computed from what can be observed (specification 9.4.5). None for values
    # read before confidence existed.
    confidence: float | None = None


@dataclass(frozen=True, slots=True)
class LineItem:
    description: str | None
    quantity: float | None
    unit_price_minor: int | None
    amount_minor: int | None


class RunStatus(StrEnum):
    SUCCESS = "SUCCESS"
    INVALID_JSON = "INVALID_JSON"
    SCHEMA_ERROR = "SCHEMA_ERROR"
    LLM_ERROR = "LLM_ERROR"
    TIMEOUT = "TIMEOUT"


@dataclass(frozen=True, slots=True)
class ExtractionAttempt:
    """One model call. Every attempt is stored, including failed ones."""

    model_name: str
    prompt_version: str
    schema_version: str
    attempt: int
    status: RunStatus
    raw_response: str | None
    parsed: dict[str, Any] | None
    error: str | None
    duration_ms: int


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    """``fields`` has one entry for every field of the document type, in display order."""

    fields: tuple[ExtractedField, ...]
    line_items: tuple[LineItem, ...] = ()
    # Problems with the document as a whole, such as totals that do not add up.
    issues: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TransactionRow:
    line_no: int
    txn_date: str
    description: str
    # "DEBIT" or "CREDIT".
    direction: str
    amount_minor: int
    value_date: str | None = None
    reference: str | None = None
    balance_minor: int | None = None
    # The currency printed for this row or for the whole account. None when none is printed.
    currency: str | None = None


@dataclass(frozen=True, slots=True)
class SkippedRow:
    row: int
    reason: str


@dataclass(frozen=True, slots=True)
class StatementResult:
    rows: tuple[TransactionRow, ...]
    skipped: tuple[SkippedRow, ...] = ()
    issues: tuple[str, ...] = ()
    # True when the model had to structure the rows; the document then always needs review.
    used_llm: bool = False
    # As printed. The balances are checked against them again after every correction.
    opening_minor: int | None = None
    closing_minor: int | None = None


class AmountStyle(StrEnum):
    SIGNED = "SIGNED"
    DEBIT_CREDIT_COLUMNS = "DEBIT_CREDIT_COLUMNS"
    AMOUNT_PLUS_TYPE = "AMOUNT_PLUS_TYPE"


@dataclass(frozen=True, slots=True)
class ColumnMapping:
    """``columns`` maps a target (txn_date, value_date, description, reference, debit, credit,
    amount, type, balance) to a header in the file.
    """

    columns: dict[str, str]
    # A strptime format.
    date_format: str
    amount_style: AmountStyle
    # SIGNED only: whether money going out is written as a negative number.
    negative_is_debit: bool = True


@dataclass(frozen=True, slots=True)
class Sheet:
    """A table found in a workbook or CSV file. ``header_row`` and row numbers are as shown in a
    spreadsheet program, starting at 1.
    """

    name: str
    header_row: int
    headers: tuple[str, ...]
    rows: tuple[tuple[int, tuple[str, ...]], ...] = field(repr=False)
    # SHA-256 of the sorted, normalised header names.
    header_signature: str


class PipelineError(Exception):
    """An expected failure. ``code`` is stored on the document and ``message`` is shown to users."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class ExtractionFailedError(PipelineError):
    """The model gave no usable answer. Carries the attempts so that they can still be stored."""

    def __init__(
        self,
        code: str,
        message: str,
        attempts: tuple[ExtractionAttempt, ...],
        *,
        retryable: bool = False,
    ) -> None:
        super().__init__(code, message, retryable=retryable)
        self.attempts = attempts
