"""Invoices that may be the same invoice twice (specification 9.7)."""

from collections.abc import Mapping, Sequence
from datetime import date
from itertools import combinations

from rapidfuzz.distance import Levenshtein

from app.engines.similarity import same_party
from app.engines.types import ExceptionType, Finding, InvoiceFact, Severity, SubjectType
from app.pipelines.normalise import minor_to_text

_OCR_FOLDING = str.maketrans({"O": "0", "I": "1", "L": "1", "S": "5", "B": "8"})
TEXT_SIMILARITY = 0.95
_SHINGLE = 5
_MIN_SHINGLES = 20
# Invoices from one supplier with numbers one character apart, such as INV-0041 and INV-0042,
# are usually a series, unless they are this close in time.
_SERIES_DAYS = 7


def fold(number: str | None) -> str | None:
    """INV-0O42 and INV-0042 alike: letters that OCR confuses with digits become digits."""
    return number.translate(_OCR_FOLDING) if number else None


def find_duplicates(
    invoices: Sequence[InvoiceFact], texts: Mapping[int, str] | None
) -> list[Finding]:
    """One finding per pair, with the first rule that applies. ``texts`` by document id; without
    them DUP-4 is left out.
    """
    ordered = sorted(invoices, key=lambda item: (item.document_id, item.id))
    shingles = _shingles(ordered, texts) if texts is not None else {}
    findings = []
    for earlier, later in combinations(ordered, 2):
        if earlier.document_id == later.document_id:
            continue
        found = _rule(earlier, later) or _similar_text(earlier, later, shingles)
        if found:
            findings.append(_finding(earlier, later, *found))
    return findings


def _rule(first: InvoiceFact, second: InvoiceFact) -> tuple[str, str] | None:
    if not same_party(first.supplier_norm, second.supplier_norm):
        return None
    numbers = first.number_norm, second.number_norm
    if numbers[0] and numbers[0] == numbers[1]:
        return "DUP-1", f"has the same supplier and invoice number {second.number} as"
    same_total = first.total_minor is not None and first.total_minor == second.total_minor
    if same_total and first.invoice_date and first.invoice_date == second.invoice_date:
        return "DUP-2", "has the same supplier, total and date, but another number, as"
    if same_total and numbers[0] and numbers[1]:
        folded = fold(numbers[0]), fold(numbers[1])
        if folded[0] == folded[1]:
            return "DUP-3", "has the same supplier and total, and a number that may be misread from"
        if Levenshtein.distance(numbers[0], numbers[1]) <= 1 and _close_in_time(first, second):
            return "DUP-3", "has the same supplier and total, and a number one character apart from"
    return None


def _close_in_time(first: InvoiceFact, second: InvoiceFact) -> bool:
    if not first.invoice_date or not second.invoice_date:
        return True
    days = date.fromisoformat(first.invoice_date) - date.fromisoformat(second.invoice_date)
    return abs(days.days) < _SERIES_DAYS


def _shingles(
    invoices: Sequence[InvoiceFact], texts: Mapping[int, str]
) -> dict[int, frozenset[str]]:
    result = {}
    for invoice in invoices:
        text = " ".join(texts.get(invoice.document_id, "").casefold().split())
        found = frozenset(
            text[index : index + _SHINGLE] for index in range(len(text) - _SHINGLE + 1)
        )
        if len(found) >= _MIN_SHINGLES:
            result[invoice.document_id] = found
    return result


def _similar_text(
    first: InvoiceFact, second: InvoiceFact, shingles: Mapping[int, frozenset[str]]
) -> tuple[str, str] | None:
    """DUP-4: almost the same page text. Not for invoices whose numbers clearly differ and whose
    date or total differs: a supplier's invoices from one template look alike.
    """
    one, two = shingles.get(first.document_id), shingles.get(second.document_id)
    if one is None or two is None:
        return None
    if min(len(one), len(two)) < TEXT_SIMILARITY * max(len(one), len(two)):
        return None
    numbers = fold(first.number_norm), fold(second.number_norm)
    if numbers[0] and numbers[1] and numbers[0] != numbers[1]:
        same_date = first.invoice_date == second.invoice_date
        if not same_date or first.total_minor != second.total_minor:
            return None
    shared = len(one & two)
    if shared < TEXT_SIMILARITY * (len(one) + len(two) - shared):
        return None
    return "DUP-4", "reads almost exactly like"


def _finding(earlier: InvoiceFact, later: InvoiceFact, rule: str, words: str) -> Finding:
    def shown(invoice: InvoiceFact) -> str:
        total = (
            minor_to_text(invoice.total_minor) if invoice.total_minor is not None else "no total"
        )
        return f"{invoice.number or 'no number'}, {invoice.invoice_date or 'no date'}, {total}"

    return Finding(
        type=ExceptionType.DUPLICATE_INVOICE,
        rule_code=rule,
        severity=Severity.HIGH if rule == "DUP-1" else Severity.MEDIUM,
        subject_type=SubjectType.INVOICE,
        subject_id=later.id,
        dedupe_key=f"DUP:{earlier.document_id}:{later.document_id}",
        message=(
            f"Invoice {shown(later)} {words} an earlier invoice ({shown(earlier)}). "
            "It may be a duplicate."
        ),
        evidence={
            "invoices": [
                {
                    "id": invoice.id,
                    "number": invoice.number,
                    "supplier": invoice.supplier,
                    "invoice_date": invoice.invoice_date,
                    "total_minor": invoice.total_minor,
                }
                for invoice in (earlier, later)
            ]
        },
        related_type=SubjectType.INVOICE,
        related_id=earlier.id,
    )
