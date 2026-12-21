"""Values as the model copied them, brought into the form that the schemas ask for.

This changes only how a value is written. What cannot be converted safely is left alone, so that
the schema check rejects it, or is set to null when it is clear why.
"""

import re
from typing import Any

from app.pipelines.normalise import (
    CURRENCIES,
    amount_to_minor,
    currency_marks,
    find_dates,
    minor_to_text,
    uses_decimal_comma,
)

_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_NUMBER = re.compile(r"-?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2}(?!\d)")
_THREE_DECIMALS = re.compile(r"-?\d[\d,]*\.\d{3}")
_NOTHING = frozenset({"", "null", "none", "n/a", "-"})


def tidy_document(data: dict[str, Any]) -> None:
    """For invoices and receipts."""
    evidence = data.get("evidence")
    evidence = evidence if isinstance(evidence, dict) else {}
    _blank_to_null(data)
    items = data.get("line_items")
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict):
            for name in item.keys() & {"unit_price", "amount"}:
                # May be negative, as for a discount.
                item[name] = _number_text(item[name])
    # Fields the model left out stay out, so that the schema check notices them.
    for name in data.keys() & {"subtotal", "tax", "total", "amount"}:
        value = data[name] = _number_text(data[name])
        if isinstance(value, str):
            data[name] = _amount(value)
            if data[name] is None and not evidence.get(name):
                evidence[name] = value  # The reason for leaving it out is shown later.
    for name in ("invoice_date", "due_date", "payment_date"):
        value = data.get(name)
        if not isinstance(value, str) or _ISO_DATE.fullmatch(value):
            continue
        if any(find_dates(value)):
            data[name] = None
            data[f"{name}_raw"] = data.get(f"{name}_raw") or value
    value = data.get("currency")
    if isinstance(value, str) and value not in CURRENCIES:
        codes = {code for code, _, _ in currency_marks(value.upper())}
        # "$" alone does not say which dollar.
        data["currency"] = codes.pop() if len(codes) == 1 and codes <= CURRENCIES else None


def tidy_rows(data: dict[str, Any]) -> None:
    """For bank statements."""
    rows = data.get("transactions")
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        _blank_to_null(row)
        for name in row.keys() & {"debit", "credit", "amount"}:
            row[name] = _number_text(row[name])
            if isinstance(row[name], str):
                row[name] = _amount(row[name])
        balance = _number_text(row.get("balance"))
        if isinstance(balance, str):
            minor = amount_to_minor(balance)
            row["balance"] = None if minor is None else minor_to_text(minor)


def _blank_to_null(data: dict[str, Any]) -> None:
    for name, value in data.items():
        if isinstance(value, str) and value.strip().casefold() in _NOTHING:
            data[name] = None


def _number_text(value: Any) -> Any:
    """A number as text; an amount without the words around it. Other values as they are."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return str(value)  # The shortest text for the number, so nothing is added to it.
    if not isinstance(value, str) or amount_to_minor(value) is not None:
        return value
    numbers = _NUMBER.findall(value)
    # Whether it is right is checked against the document later.
    return numbers[0] if len(set(numbers)) == 1 and not uses_decimal_comma(value) else value


def _amount(text: str) -> str | None:
    """Without the sign, which is looked up in the document again."""
    if uses_decimal_comma(text) or _THREE_DECIMALS.fullmatch(text.strip()):
        return None
    minor = amount_to_minor(text)
    return text if minor is None else minor_to_text(abs(minor))
