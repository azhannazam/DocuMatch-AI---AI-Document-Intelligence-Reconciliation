"""The words documents use next to their values."""

import re
from enum import StrEnum

from app.pipelines.normalise import CURRENCIES


class AmountKind(StrEnum):
    SUBTOTAL = "SUBTOTAL"
    TAX = "TAX"
    TOTAL = "TOTAL"
    # What is still to be paid: the same as the total, unless something was paid before.
    DUE = "DUE"
    PAID = "PAID"
    ADJUSTMENT = "ADJUSTMENT"
    # Left unpaid from an earlier invoice.
    PREVIOUS = "PREVIOUS"
    # What this invoice adds to that.
    CURRENT = "CURRENT"


def _any(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(patterns), re.IGNORECASE)


# Checked in this order; the first match counts.
_AMOUNT_KINDS: tuple[tuple[re.Pattern[str], AmountKind], ...] = (
    (
        _any(
            r"\b(?:previous|prior|last|earlier|opening|old) (?:unpaid )?"
            r"(?:balance|amount|invoice|bill|charges)",
            r"\bbalance (?:(?:brought|carried) )?(?:forward|over|b/?f)\b",
            r"\b(?:brought forward|arrears|past due)\b",
            r"\b(?:overdue|unpaid) (?:amount|balance|charges|invoices?)\b",
            r"\b(?:amount|balance) (?:overdue|unpaid)\b",
        ),
        AmountKind.PREVIOUS,
    ),
    (
        _any(
            r"\b(?:current|new) (?:charges?|amount|invoice|bill)\b",
            r"\b(?:charges|total) (?:for )?this (?:period|month|invoice|bill)\b",
            r"^\W*this (?:period|month|invoice|bill)\W*$",
        ),
        AmountKind.CURRENT,
    ),
    (
        _any(
            r"\b(?:total|amount) charged\b",
            r"\btotal\b.*\b(?:with|incl\w*|plus|after)\b.*\b(?:tip|gratuity|service)\b",
        ),
        AmountKind.TOTAL,
    ),
    (_any(r"\bnet (?:amount |total )?(?:due|payable|to pay)\b"), AmountKind.DUE),
    (
        _any(
            r"\bsub[- ]?total",
            r"^\W*(?:net|net value|goods|goods value|net of tax)\W*$",
            r"\bnet (?:amount|total)",
            r"\btotal (?:net|excl|before|ex\b)",
            r"\b(?:amount|total)\b.*\b(?:before|excl\w*\.?|excluding|without) (?:tax|vat|gst|sst)",
            r"\btaxable\b",
        ),
        AmountKind.SUBTOTAL,
    ),
    (
        _any(r"\btotal\b.*\bincl", r"\bincl\w*\b.*\btotal\b", r"\b(?:grand|invoice) total\b"),
        AmountKind.TOTAL,
    ),
    (
        _any(
            r"\b(?:amount|balance|total)\b.*\b(?:due|outstanding|owing|payable)\b",
            r"\b(?:please|kindly) (?:pay|remit)\b",
            r"\bto (?:pay|be paid)\b",
            r"\bsum (?:due|payable)\b",
            r"\bpay this amount\b",
            r"\byou owe\b",
            r"^\W*(?:payable|outstanding)\W*$",
        ),
        AmountKind.DUE,
    ),
    (
        _any(
            r"\b(?:discount|shipping|freight|delivery|postage|handling|rounding|surcharge"
            r"|service charge|tip|gratuity|insurance|carriage)\b"
        ),
        AmountKind.ADJUSTMENT,
    ),
    (_any(r"\b(?:tax|vat|gst|sst|hst|pst)\b"), AmountKind.TAX),
    (
        _any(
            r"\b(?:deposit|prepaid|prepayment|already paid|less payment)",
            r"^\s*paid\b",
            r"\b(?:total|amount)\b.*\b(?:paid|received)\b",
            r"\bpayment (?:amount|total)\b",
            r"\bpayments? received\b",
            r"\breceived (?:the )?(?:sum|amount)\b",
            r"\bsum (?:paid|received)\b",
        ),
        AmountKind.PAID,
    ),
    (
        _any(
            r"\btotal\b",
            r"^\W*gross(?: (?:amount|value))?\W*$",
            r"\b(?:invoice|final|bill) (?:amount|value|sum)\b",
        ),
        AmountKind.TOTAL,
    ),
)


def amount_kind(label: str) -> AmountKind | None:
    text = re.sub(r"(?i)\btax invoice\b", "", label)
    return next((kind for pattern, kind in _AMOUNT_KINDS if pattern.search(text)), None)


# "Total due by 7 February USD" says nothing but what the amount is. "Total care package" is a
# product, and "if the total exceeds" a sentence.
_AROUND_TOTAL = """
    a amount amounts and balance by currency date due for from gbp grand gst gross hst in incl
    including inclusive invoice is net now of on outstanding owing overall payable payment please
    pst rm sales sst sum tax taxes the this to total totals until us vat your with receipt
    be bill charge charges final kindly owe paid pay remit value you
"""
_TOTAL_WORDS = frozenset(_AROUND_TOTAL.split())
_ENDS_AS_TOTAL = _any(
    r"\b(?:total|(?:amount|balance|total) (?:due|payable|outstanding))\W*(?:is|=)?\W*$",
    r"\b(?:total|amount) charged\W*$",
    r"\btotal (?:with|incl\w*|plus|after) (?:tip|gratuity|service)\b",
)


def names_a_total(label: str) -> bool:
    """Whether the amount after this label is said to be a total, or what is still to be paid."""
    words = re.findall(r"[A-Za-z]+", label)
    plain = all(
        word.casefold() in _TOTAL_WORDS
        or word.upper() in CURRENCIES
        or word[:3].casefold() in _MONTHS
        for word in words
    )
    return plain or _ENDS_AS_TOTAL.search(label) is not None


# "Amount" alone says enough on a receipt, but not on an invoice, which has many amounts.
# "We have received your payment of MYR 20.00" is a sentence, but as clear.
PLAIN_AMOUNT = _any(
    r"^\W*amount\W*$", r"\b(?<!outstanding )(?:payment|sum|amount) of\W*(?:[A-Z]{2,3}\W*)?$"
)
OF_INVOICE = _any(r"\b(?:invoice|bill)\b")
# The headings of a list of items. An amount below them belongs to one item.
ITEM_HEADING = _any(
    r"\b(?:qty|quantity|price|description|items?|products?|services?|hours|hrs|units?|details"
    r"|particulars)\b"
)
TAX_INCLUDED = _any(
    r"\bincl\w*\b.*\b(?:tax|taxes|vat|gst|sst|hst)\b",
    r"\b(?:tax|taxes|vat|gst|sst|hst)\b.*\bincl(?:uded|usive|\.|\b)",
)

_MONTHS = frozenset("jan feb mar apr may jun jul aug sep oct nov dec".split())  # noqa: SIM905

_NUMBER_WORD = r"(?:no\b|nos\b|number\b|num\b|nr\b|#|id\b|ref\b|reference\b)"

# What a label of the field looks like.
OWN: dict[str, re.Pattern[str]] = {
    "invoice_number": _any(
        rf"\b(?:invoice|inv|bill|document)\b\.?\s*{_NUMBER_WORD}", r"\binvoice\s*:?\s*$"
    ),
    "receipt_number": _any(
        rf"\b(?:receipt|document|transaction)\b\.?\s*{_NUMBER_WORD}", r"\breceipt\s*:?\s*$"
    ),
    "referenced_invoice_number": _any(r"\binv(?:oice)?\b"),
    "po_number": _any(
        rf"\b(?:p\.?\s?o|purchase order)\b\.?(?:\s*{_NUMBER_WORD})?",
        rf"\border\b\.?\s*{_NUMBER_WORD}",
    ),
    "invoice_date": _any(
        r"\binvoice(?:d)?\b.*\bdate\b",
        r"\bdate\b.*\b(?:issue|issued|invoice)\b",
        r"\bissued\b",
        r"\bissue date\b",
        r"^\W*date\W*$",
        r"\bbilling date\b",
        r"\bbill date\b",
    ),
    "due_date": _any(r"\bdue\b(?: (?:date|on|by)\b)?", r"\bpay(?:able|ment)? (?:by|before)\b"),
    "payment_date": _any(
        r"\b(?:payment|paid|receipt|transaction|received)\b.*\b(?:date|on)\b",
        r"^\W*date\W*$",
        r"\bdate\b.*\b(?:payment|paid|received|receipt|issued)\b",
    ),
    "supplier_tax_id": _any(r"\b(?:tax|vat|gst|sst|abn|ein|tin|uen|reg)"),
    "reference_text": _any(r"\bref", r"\btransaction\b"),
    "payment_method": _any(r"\b(?:method|mode|paid by|payment|tender)\b"),
    "currency": _any(r"\bcurrency\b", r"\btotal\b"),
}
# Labels that say it is something else.
OTHER: dict[str, re.Pattern[str]] = {
    "invoice_number": _any(
        r"\border\b",
        r"\bp\.?o\b",
        r"\bcustomer\b",
        r"\baccount\b",
        r"\bdelivery\b",
        r"\bquot",
        r"\boriginal\b",
        r"\bprevious\b",
        r"\breceipt\b",
        r"\btax id\b",
    ),
    "receipt_number": _any(r"\binvoice\b", r"\border\b", r"\baccount\b", r"\bcard\b"),
    "invoice_date": _any(r"\bdue\b", r"\bdelivery\b", r"\border\b", r"\bpay\b", r"\bprint"),
    "due_date": _any(r"\binvoice date\b", r"\bissue"),
    "payment_date": _any(r"\bdue\b", r"\binvoice\b", r"\border\b", r"\bprint"),
}

# The words above or before the name of the customer.
CUSTOMER = _any(
    r"\b(?:bill(?:ed)?|invoiced?|sold|ship(?:ped)?|deliver(?:ed)?|charge) to\b",
    r"\b(?:received|payment) from\b",
    r"\bpaid by\b",
    r"^\W*(?:customer|client|buyer|payer)\b",
)

INVOICE_NUMBER_VALUE = re.compile(
    r"\b(?:invoice|inv)\b\.?\s*(?:no\b|number\b|num\b|nr\b|#)\.?\s*[:#]?\s*"
    r"(?P<value>[A-Z0-9][A-Z0-9/_-]*\d[A-Z0-9/_-]*)(?![.,]\d)",
    re.IGNORECASE,
)
# "Original invoice no. 12" refers to another document.
OTHER_INVOICE = _any(
    r"\b(?:original|previous|prior|related|against|replaces|cancels|credit|your)\b[^:]*$"
)
