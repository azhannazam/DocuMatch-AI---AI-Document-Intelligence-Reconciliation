"""Which kind of document this is. Keywords first; the model only settles close calls."""

import re
from collections.abc import Callable, Sequence

from app.models.enums import DocType
from app.pipelines.grounding import SearchableText
from app.pipelines.layout import Line, page_lines
from app.pipelines.normalise import find_dates
from app.pipelines.types import PageText

AskLlm = Callable[[str, list[str]], str | None]

_TITLE_LINES = 25
_TITLE_POINTS = 4.0
# Scores this close are a tie (specification 9.3.1).
_CLEAR_MARGIN = 0.2
_MIN_TABLE_ROWS = 3
_MAX_REPEATS = 2

# Phrases with their points. Each counts at most twice, so that long documents do not win by length.
_PHRASES: dict[DocType, tuple[tuple[str, float], ...]] = {
    DocType.INVOICE: (
        (r"\binvoice (?:no|number|num|#|date)", 2.0),
        (r"\b(?:bill(?:ed)?|invoiced?|ship) to\b", 1.5),
        (r"\b(?:due date|payment terms|amount due|balance due|payable (?:to|within))\b", 1.0),
        (r"\bunit price\b", 1.0),
        (r"\btax invoice\b", 1.0),
        (r"\binvoice\b", 0.5),
    ),
    DocType.RECEIPT: (
        (r"\breceipt (?:no|number|num|#|date)", 2.0),
        (r"\b(?:payment received|received (?:from|with thanks)|amount (?:paid|received))\b", 2.0),
        (r"\b(?:paid by|payment (?:method|mode|date|reference)|thank you for your payment)\b", 1.0),
        (r"\b(?:cashier|change due|card number|auth(?:orisation|orization)? code)\b", 1.0),
        (r"\breceipt\b", 0.5),
    ),
    DocType.BANK_STATEMENT: (
        (r"\b(?:opening|closing|beginning|ending|previous) balance\b", 2.0),
        (r"\bbalance (?:brought|carried) forward\b", 2.0),
        (r"\b(?:bank|account) statement|statement of account|statement period\b", 2.0),
        (r"\b(?:withdrawals?|deposits?|paid (?:in|out)|money (?:in|out))\b", 1.0),
        (r"\b(?:debits?|credits?)\b", 0.5),
        (r"\baccount (?:no|number)\b", 0.5),
    ),
}
# None stands for documents that quote the same words and are none of the kinds handled here.
_TITLES: tuple[tuple[re.Pattern[str], DocType | None], ...] = (
    (re.compile(r"(?:sales |tax |commercial |vat |gst )*invoice"), DocType.INVOICE),
    (re.compile(r"(?:official |payment |sales |cash )*receipt"), DocType.RECEIPT),
    (re.compile(r"payment (?:confirmation|advice)"), DocType.RECEIPT),
    (
        re.compile(r"(?:.{0,30}\b)?(?:bank|account|current|savings) statement"),
        DocType.BANK_STATEMENT,
    ),
    (re.compile(r"statement of account"), DocType.BANK_STATEMENT),
    (
        re.compile(
            r"pro[- ]?forma(?: invoice)?|quotation|quote|estimate|purchase order|sales order"
            r"|order confirmation|delivery (?:order|note)|packing (?:list|slip)"
            r"|remittance advice|debit (?:note|memo)"
        ),
        None,
    ),
)
_CREDIT_TITLE = re.compile(r"(?:tax |sales )*credit (?:note|memo|memorandum)|credit invoice")
_CREDIT_NUMBER = re.compile(r"\bcredit (?:note|memo) (?:no|number|#|date)")
_OWN_NUMBER = re.compile(r"(?<!forma )\b(?:invoice|receipt) (?:no\b|number|date)")
_TITLE_NOISE = re.compile(r"[^a-z &-]+")

_LABELS = [DocType.INVOICE, DocType.RECEIPT, DocType.BANK_STATEMENT, DocType.UNKNOWN]


def classify(pages: Sequence[PageText], ask_llm: AskLlm | None) -> DocType:
    """UNKNOWN when it is unclear, so that a person decides."""
    if not pages or is_credit_note(pages):
        return DocType.UNKNOWN
    title = _title(page_lines(pages[0]))
    if title is not None and title[1] is None:
        return DocType.UNKNOWN
    scores = _scores(pages)
    if title is not None and title[1] is not None:
        scores[title[1]] += _TITLE_POINTS
    (best, best_score), (_, second_score) = sorted(
        scores.items(), key=lambda item: item[1], reverse=True
    )[:2]
    if best_score > 0 and second_score <= best_score * (1 - _CLEAR_MARGIN):
        return best
    if ask_llm is None:
        return DocType.UNKNOWN
    text = "\n".join(page.text for page in pages[:2])
    answer = ask_llm(text, [label.value for label in _LABELS])
    return next((label for label in _LABELS if label.value == answer), DocType.UNKNOWN)


def is_credit_note(pages: Sequence[PageText]) -> bool:
    """By its title or number. Terms that merely mention credit notes do not count."""
    if not pages:
        return False
    lines = page_lines(pages[0])
    title = _title(lines)
    if title is not None and _CREDIT_TITLE.fullmatch(title[0]):
        return True
    return any(_CREDIT_NUMBER.search(line.text.casefold()) for line in lines[:_TITLE_LINES])


def _title(lines: Sequence[Line]) -> tuple[str, DocType | None] | None:
    """The first title near the top, and the kind it stands for.

    The first one counts: a receipt may name the invoice it pays further down.
    """
    numbered = False
    for line in lines[:_TITLE_LINES]:
        # Below "Invoice number", the words "Purchase order" are a label and not a title.
        numbered = numbered or _OWN_NUMBER.search(line.text.casefold()) is not None
        for segment in line.text.casefold().split("   "):
            letters = _TITLE_NOISE.sub(" ", segment).split()
            # Some designs space titles out: "I N V O I C E".
            spaced = len(letters) > 3 and all(len(word) == 1 for word in letters)  # noqa: PLR2004
            words = ("" if spaced else " ").join(letters)
            if _CREDIT_TITLE.fullmatch(words):
                return words, None
            for pattern, kind in _TITLES:
                # "Purchase order: 4500" on an invoice is a reference, not a title.
                is_label = numbered or re.search(r"[\d:]", segment)
                if pattern.fullmatch(words) and (kind or not is_label):
                    return words, kind
    return None


def _scores(pages: Sequence[PageText]) -> dict[DocType, float]:
    text = " ".join("\n".join(page.text for page in pages).casefold().split())
    scores = {
        kind: sum(
            points * min(len(re.findall(phrase, text)), _MAX_REPEATS) for phrase, points in phrases
        )
        for kind, phrases in _PHRASES.items()
    }
    if _transaction_rows(pages) >= _MIN_TABLE_ROWS:
        scores[DocType.BANK_STATEMENT] += 3.0
    return scores


def _transaction_rows(pages: Sequence[PageText]) -> int:
    """Lines that start with a date and end with amounts, as in a list of transactions."""
    found = SearchableText(pages)
    # Many banks print the year only once, in the heading.
    dated = {
        index
        for index, line in enumerate(found.lines)
        if any(date.start <= 1 for date in find_dates(line.text, yearless=True))
    }
    paid = {amount.spot.line for amount in found.amounts if amount.has_decimals}
    return len(dated & paid)
