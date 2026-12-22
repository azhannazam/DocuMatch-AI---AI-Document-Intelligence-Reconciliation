"""How sure a value is, computed from what can be observed (specification 9.4.5).

What the model says about its own certainty is not used. A field's confidence combines whether
the value is printed in the document (grounding), how well OCR read it, whether it has the right
form, and for amounts whether they agree with each other.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from statistics import mean

from app.models.enums import DocType
from app.pipelines.balances import balance_issues
from app.pipelines.normalise import amount_to_minor
from app.pipelines.types import Box, ExtractedField, PageText, StatementResult, TextSource

CRITICAL_FIELDS: dict[DocType, frozenset[str]] = {
    DocType.INVOICE: frozenset({"invoice_number", "supplier_name", "invoice_date", "total"}),
    DocType.RECEIPT: frozenset({"payment_date", "amount"}),
}
# The setting review_confidence_threshold of specification 6.4.
REVIEW_THRESHOLD = 0.8
# Rows that the model put together are never more certain than this (specification 9.5.2).
MODEL_ROWS_LIMIT = 0.7
# Nor are values read from part of a document that was too long for the model (scenario E11).
PARTLY_READ_LIMIT = 0.7

GROUNDING, OCR, FORMAT, CONSISTENCY = 0.40, 0.25, 0.15, 0.20
FOLDED_GROUNDING = 0.6
NOT_CHECKABLE = 0.5

AMOUNT_FIELDS = frozenset({"subtotal", "tax", "total", "amount"})
_DATE_FIELDS = frozenset({"invoice_date", "due_date", "payment_date"})
_OCR_FOLDING = str.maketrans({"O": "0", "I": "1", "L": "1", "S": "5", "B": "8"})
_MIN_FOLDED = 4


def field_confidence(
    grounding: float, ocr: float, format_ok: float, consistency: float | None
) -> float:
    """Specification 9.4.5. ``consistency`` is None for fields other than amounts, whose weight
    then goes to grounding.
    """
    if consistency is None:
        value = (GROUNDING + CONSISTENCY) * grounding + OCR * ocr + FORMAT * format_ok
    else:
        value = GROUNDING * grounding + OCR * ocr + FORMAT * format_ok + CONSISTENCY * consistency
    return round(min(1.0, max(0.0, value)), 3)


def score_fields(
    fields: Sequence[ExtractedField],
    pages: Sequence[PageText],
    consistency: Mapping[str, float],
) -> tuple[ExtractedField, ...]:
    """The fields with their confidence. ``consistency`` holds 1 or 0 for amounts whose sums
    were checked; the others count as not checkable. An empty field has confidence 0.
    """
    folded_text = _fold(" ".join(page.text for page in pages))
    result = []
    for field in fields:
        if field.value is None:
            result.append(replace(field, confidence=0.0))
            continue
        agreement = consistency.get(field.name, NOT_CHECKABLE)
        value = field_confidence(
            grounding(field, folded_text),
            ocr_confidence(field, pages),
            1.0 if has_valid_form(field.name, field.value) else 0.0,
            agreement if field.name in AMOUNT_FIELDS else None,
        )
        result.append(replace(field, confidence=value))
    return tuple(result)


def grounding(field: ExtractedField, folded_text: str) -> float:
    """1 when the value is printed, 0.6 when it is printed but OCR may have confused letters and
    digits in it, or when the model read something else at that place, 0 when it is not printed.
    """
    if field.value is None:
        return 0.0
    if field.is_grounded:
        # The value stands at the label, but the model read another one (scenario E10).
        return FOLDED_GROUNDING if field.model_value is not None and field.issue else 1.0
    folded = _fold(field.value)
    if len(folded) >= _MIN_FOLDED and folded in folded_text:
        return FOLDED_GROUNDING
    return 0.0


def _fold(text: str) -> str:
    """Upper case, letters and digits only, with letters that OCR confuses with digits as digits."""
    return re.sub(r"[^A-Z0-9]", "", text.upper()).translate(_OCR_FOLDING)


def ocr_confidence(field: ExtractedField, pages: Sequence[PageText]) -> float:
    """The mean confidence of the OCR words that make up the value; 1 for a text layer."""
    page = next((page for page in pages if page.number == field.page), None)
    if page is None:
        scanned = [page.mean_confidence for page in pages if page.source is TextSource.OCR]
        return mean(scanned) if scanned else 1.0
    if page.source is TextSource.TEXT_LAYER:
        return 1.0
    if field.box is not None:
        inside = [token.confidence for token in page.tokens if _centre_in(token.box, field.box)]
        if inside:
            return mean(inside)
    return page.mean_confidence


def _centre_in(token: Box, box: Box) -> bool:
    x, y = (token[0] + token[2]) / 2, (token[1] + token[3]) / 2
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def has_valid_form(name: str, value: str) -> bool:
    if name in _DATE_FIELDS:
        try:
            date.fromisoformat(value)
        except ValueError:
            return False
        return True
    if name in AMOUNT_FIELDS:
        return amount_to_minor(value) is not None
    if name == "currency":
        return re.fullmatch(r"[A-Z]{3}", value) is not None
    if name.endswith("_number"):
        return re.search(r"\d", value) is not None
    return re.search(r"[^\W\d_]", value) is not None


def document_confidence(doc_type: DocType, confidences: Mapping[str, float | None]) -> float | None:
    """The lowest critical field of an invoice or receipt. ``confidences`` is by field name.

    None when a critical field has no confidence, as in documents from before Phase 3.
    """
    values = [confidences.get(name) for name in sorted(CRITICAL_FIELDS.get(doc_type, ()))]
    if not values or any(value is None for value in values):
        return None
    return min(value for value in values if value is not None)


def statement_confidence(result: StatementResult, pages: Sequence[PageText]) -> float:
    """For statements and listings. Files without pages, such as XLSX, pass none.

    The rows are read from the document, so they are grounded; their form is the share of rows
    that could be read, and the balances are their consistency.
    """
    rows = len(result.rows)
    read = rows + len(result.skipped)
    if read == 0:
        dormant = result.opening_minor is not None and result.opening_minor == result.closing_minor
        return 1.0 if dormant else 0.0
    scanned = [page.mean_confidence for page in pages if page.source is TextSource.OCR]
    has_balances = any(row.balance_minor is not None for row in result.rows) or (
        result.opening_minor is not None and result.closing_minor is not None
    )
    consistency = NOT_CHECKABLE
    if has_balances:
        issues = balance_issues(result.rows, result.opening_minor, result.closing_minor)
        consistency = 0.0 if issues else 1.0
    value = field_confidence(1.0, mean(scanned) if scanned else 1.0, rows / read, consistency)
    return min(value, MODEL_ROWS_LIMIT) if result.used_llm else value
