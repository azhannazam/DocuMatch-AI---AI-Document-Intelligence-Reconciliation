"""The fields of an invoice, a receipt and a bank transaction: how they are checked and stored."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from enum import Enum, auto
from typing import Any

from app.models import Direction, DocType, EntityKind, Invoice, Receipt
from app.pipelines import normalise
from app.schemas.common import has_unprintable_characters

_AMOUNT = re.compile(r"\d{1,12}(\.\d{1,2})?", re.ASCII)
_CURRENCY = re.compile(r"[A-Z]{3}")
MAX_TEXT = 500


class Kind(Enum):
    TEXT = auto()
    DATE = auto()
    MONEY = auto()
    # May be negative, such as the balance of an overdrawn account.
    SIGNED_MONEY = auto()
    CURRENCY = auto()
    DIRECTION = auto()


_AMOUNTS = {Kind.MONEY, Kind.SIGNED_MONEY}


@dataclass(frozen=True, slots=True)
class FieldSpec:
    name: str
    kind: Kind = Kind.TEXT
    is_critical: bool = False
    # False when only the normalised form has a column.
    has_column: bool = True
    # Turns the text into the form that is compared, kept in "<name>_norm".
    normalise: Callable[[str], str | None] | None = None

    def parse(self, text: str) -> str:
        """The value in the form it is kept in. Raises ``ValueError`` with the reason."""
        value = text.strip()
        if self.kind is Kind.MONEY:
            if not _AMOUNT.fullmatch(value):
                raise ValueError("must be an amount such as 1080.00")
            return normalise.minor_to_text(to_minor(value))
        if self.kind is Kind.SIGNED_MONEY:
            return normalise.minor_to_text(parse_signed_amount(value))
        if self.kind is Kind.DATE:
            if not is_calendar_date(value):
                raise ValueError("must be a date in the form YYYY-MM-DD")
            return value
        if self.kind is Kind.CURRENCY:
            if not _CURRENCY.fullmatch(value.upper()):
                raise ValueError("must be a three-letter code such as MYR")
            return value.upper()
        if self.kind is Kind.DIRECTION:
            if value not in set(Direction):
                raise ValueError("must be DEBIT or CREDIT")
            return value
        if not value:
            raise ValueError("must not be empty")
        if len(value) > MAX_TEXT:
            raise ValueError(f"must have at most {MAX_TEXT} characters")
        # An address may have several lines.
        if has_unprintable_characters(value.replace("\r\n", "\n").replace("\n", " ")):
            raise ValueError("must not contain control characters")
        return value

    def store(self, entity: Any, value: str | None) -> None:
        """Set the entity's columns from a value that ``parse`` accepts."""
        if self.kind in _AMOUNTS:
            setattr(entity, f"{self.name}_minor", None if value is None else to_minor(value))
            return
        if self.has_column:
            setattr(entity, self.name, value)
        if self.normalise is not None:
            setattr(entity, f"{self.name}_norm", None if value is None else self.normalise(value))

    def load(self, entity: Any) -> str | None:
        if self.kind in _AMOUNTS:
            minor = getattr(entity, f"{self.name}_minor")
            return None if minor is None else normalise.minor_to_text(minor)
        value: str | None = getattr(entity, self.name)
        return value


def is_calendar_date(text: str) -> bool:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text, re.ASCII):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def parse_signed_amount(text: str) -> int:
    """For discounts and overdrawn accounts. Raises ``ValueError`` with the reason."""
    value = text.strip()
    if not _AMOUNT.fullmatch(value.removeprefix("-")):
        raise ValueError("must be an amount such as 100.00")
    return to_minor(value)


def to_minor(amount: str) -> int:
    """Minor units of an amount that has already been checked."""
    minor = normalise.amount_to_minor(amount)
    if minor is None:
        raise ValueError("must be an amount such as 1080.00")
    return minor


INVOICE_FIELDS = (
    FieldSpec("invoice_number", is_critical=True, normalise=normalise.identifier),
    FieldSpec("supplier_name", is_critical=True, normalise=normalise.party_name),
    FieldSpec("supplier_tax_id"),
    FieldSpec("supplier_address"),
    FieldSpec("invoice_date", Kind.DATE, is_critical=True),
    FieldSpec("due_date", Kind.DATE),
    FieldSpec("currency", Kind.CURRENCY),
    FieldSpec("subtotal", Kind.MONEY),
    FieldSpec("tax", Kind.MONEY),
    FieldSpec("total", Kind.MONEY, is_critical=True),
    FieldSpec("po_number"),
)
RECEIPT_FIELDS = (
    FieldSpec("receipt_number"),
    FieldSpec("payee_name", normalise=normalise.party_name),
    FieldSpec("payment_date", Kind.DATE, is_critical=True),
    FieldSpec("amount", Kind.MONEY, is_critical=True),
    FieldSpec("currency", Kind.CURRENCY),
    FieldSpec("payment_method"),
    FieldSpec("reference_text"),
    FieldSpec("referenced_invoice_number", has_column=False, normalise=normalise.identifier),
)
# The ones a reviewer can change.
TRANSACTION_FIELDS = (
    FieldSpec("txn_date", Kind.DATE, is_critical=True),
    FieldSpec("value_date", Kind.DATE),
    FieldSpec("description", is_critical=True),
    FieldSpec("reference", normalise=normalise.identifier),
    FieldSpec("direction", Kind.DIRECTION, is_critical=True),
    FieldSpec("amount", Kind.MONEY, is_critical=True),
    FieldSpec("balance", Kind.SIGNED_MONEY),
)


@dataclass(frozen=True, slots=True)
class RecordType:
    """A document type that yields a single record with fields."""

    entity: type[Invoice] | type[Receipt]
    kind: EntityKind
    fields: tuple[FieldSpec, ...]


RECORD_TYPES = {
    DocType.INVOICE: RecordType(Invoice, EntityKind.INVOICE, INVOICE_FIELDS),
    DocType.RECEIPT: RecordType(Receipt, EntityKind.RECEIPT, RECEIPT_FIELDS),
}
STATEMENT_TYPES = {DocType.BANK_STATEMENT, DocType.TRANSACTION_LISTING}
