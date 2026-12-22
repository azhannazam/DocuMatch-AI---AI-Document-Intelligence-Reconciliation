"""What an export shows, as plain data. The builders read only this, so they can be tested alone."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from app.models import ReconciliationStatus
from app.schemas.audit import AuditEntryOut
from app.schemas.document import BatchTransactionOut, InvoiceOut
from app.schemas.exceptions import ExceptionRow
from app.schemas.matching import BatchSummary, MatchInvoice, MatchOut, MatchTransaction

# Neither reconciled nor excluded. Suggested and partly paid items are listed with their status.
UNMATCHED_STATUSES = (
    ReconciliationStatus.UNMATCHED,
    ReconciliationStatus.SUGGESTED,
    ReconciliationStatus.PARTIALLY_MATCHED,
)


def money(minor: int) -> Decimal:
    """Minor units as an exact decimal amount, never through a float."""
    return Decimal(minor).scaleb(-2)


@dataclass(frozen=True, slots=True)
class BatchInfo:
    id: int
    name: str
    currency: str
    period_start: str | None
    period_end: str | None
    status: str
    closed_at: str | None


@dataclass(frozen=True, slots=True)
class MatchedPair:
    """One invoice and one payment of an automatic or approved match."""

    match_id: int
    status: str
    origin: str
    score: float | None
    invoice_number: str | None
    supplier: str | None
    payment_date: str | None
    description: str | None
    allocated_minor: int | None
    decided_by: str | None
    decided_at: str | None


@dataclass(frozen=True, slots=True)
class ExportContent:
    batch: BatchInfo
    generated_at: str
    generated_by: str
    summary: BatchSummary
    matched: Sequence[MatchedPair]
    unmatched_invoices: Sequence[InvoiceOut]
    unmatched_transactions: Sequence[BatchTransactionOut]
    exceptions: Sequence[ExceptionRow]
    # Oldest first.
    audit: Sequence[AuditEntryOut]

    @property
    def open_exceptions(self) -> int:
        return self.summary.exceptions.open


def _pair_amount(
    match: MatchOut, invoice: MatchInvoice | None, line: MatchTransaction | None
) -> int | None:
    """Allocations are stored per invoice and per payment. A pair's share follows from them
    when one side of the match has a single member, which is every kind of match there is.
    """
    if line is None:
        return invoice.allocated_here_minor if invoice else None
    if invoice is None or len(match.invoices) == 1:
        return line.allocated_here_minor
    if len(match.transactions) == 1:
        return invoice.allocated_here_minor
    return None


def matched_pairs(matches: Sequence[MatchOut]) -> list[MatchedPair]:
    pairs = []
    for match in matches:
        invoices: Sequence[MatchInvoice | None] = match.invoices or [None]
        lines: Sequence[MatchTransaction | None] = match.transactions or [None]
        for invoice in invoices:
            for line in lines:
                pairs.append(
                    MatchedPair(
                        match_id=match.id,
                        status=match.status.value,
                        origin=match.origin.value,
                        score=match.score,
                        invoice_number=invoice.invoice_number if invoice else None,
                        supplier=invoice.supplier_name if invoice else None,
                        payment_date=line.txn_date if line else None,
                        description=line.description if line else None,
                        allocated_minor=_pair_amount(match, invoice, line),
                        decided_by=match.decided_by.display_name if match.decided_by else None,
                        decided_at=match.decided_at,
                    )
                )
    return pairs
