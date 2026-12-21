"""What ``documents.issues_json`` holds: everything a reviewer should know about a document that has
no place in the tables, and the column mapping its rows were read with.
"""

from collections import Counter
from dataclasses import dataclass, field, replace

from pydantic import TypeAdapter

from app.models import Document
from app.pipelines.types import AmountStyle, ColumnMapping, SkippedRow, StatementResult

_MAX_SKIPPED = 1000


@dataclass(frozen=True, slots=True)
class UsedMapping:
    sheet: str
    columns: dict[str, str]
    date_format: str
    amount_style: AmountStyle
    negative_is_debit: bool = True
    profile_name: str | None = None

    @classmethod
    def of(cls, sheet: str, mapping: ColumnMapping, profile_name: str | None) -> "UsedMapping":
        return cls(
            sheet,
            mapping.columns,
            mapping.date_format,
            mapping.amount_style,
            mapping.negative_is_debit,
            profile_name,
        )

    def to_mapping(self) -> ColumnMapping:
        return ColumnMapping(
            self.columns, self.date_format, self.amount_style, self.negative_is_debit
        )


@dataclass(frozen=True, slots=True)
class ReviewNotes:
    # About the document as a whole.
    issues: tuple[str, ...] = ()
    field_issues: dict[str, str] = field(default_factory=dict)
    # None when no rows were imported from this document.
    imported: int | None = None
    skipped: tuple[SkippedRow, ...] = ()
    mapping: UsedMapping | None = None
    # The balances printed on a statement.
    opening_minor: int | None = None
    closing_minor: int | None = None

    @classmethod
    def of_import(
        cls,
        result: StatementResult,
        mapping: UsedMapping | None,
        batch_currency: str,
        extra_issues: tuple[str, ...],
    ) -> "ReviewNotes":
        issues = (*result.issues, *extra_issues, *_currency_issues(result, batch_currency))
        if len(result.skipped) > _MAX_SKIPPED:
            issues += (f"{len(result.skipped)} rows were skipped; {_MAX_SKIPPED} are listed.",)
        return cls(
            issues=issues,
            imported=len(result.rows),
            skipped=result.skipped[:_MAX_SKIPPED],
            mapping=mapping,
            opening_minor=result.opening_minor,
            closing_minor=result.closing_minor,
        )


OTHER_CURRENCY = "This document is in "


def record_currency_issue(currency: str | None, batch_currency: str) -> tuple[str, ...]:
    """For invoices and receipts. Amounts are never converted (business rule 5)."""
    if currency in (None, batch_currency):
        return ()
    return (f"{OTHER_CURRENCY}{currency}, but its batch is in {batch_currency}.",)


def _currency_issues(result: StatementResult, batch_currency: str) -> tuple[str, ...]:
    """Amounts are never converted, so transactions in another currency cannot be compared."""
    others = Counter(
        row.currency for row in result.rows if row.currency not in (None, batch_currency)
    )
    return tuple(
        f"{count} of {len(result.rows)} transactions are in {currency}, but this batch is in "
        f"{batch_currency}."
        for currency, count in others.items()
    )


_ADAPTER = TypeAdapter(ReviewNotes)


def read(document: Document) -> ReviewNotes:
    if document.issues_json is None:
        return ReviewNotes()
    return _ADAPTER.validate_json(document.issues_json)


def write(document: Document, notes: ReviewNotes) -> None:
    document.issues_json = _ADAPTER.dump_json(notes, exclude_defaults=True).decode()


def reset(document: Document) -> None:
    """Forget everything but the mapping, which processing again should use as well."""
    mapping = read(document).mapping
    write(document, replace(ReviewNotes(), mapping=mapping))
