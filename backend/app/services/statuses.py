"""Reconciliation statuses (specification 9.6.7). ``recompute_statuses`` is the only code that sets
``reconciliation_status`` and ``bank_transactions.allocated_minor``.
"""

from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.engines.types import MatchStatus
from app.models import (
    BankTransaction,
    Invoice,
    MatchGroup,
    MatchGroupItem,
    Receipt,
    ReconciliationStatus,
)
from app.schemas.settings import MatchingSettings
from app.services.facts import ACTIVE


@dataclass(slots=True)
class Allocation:
    """What the groups of one invoice or transaction add up to, by kind of group."""

    automatic: int = 0
    approved: int = 0
    has_automatic: bool = False
    has_approved: bool = False
    has_suggested: bool = False

    @property
    def total(self) -> int:
        return self.automatic + self.approved


def derive_status(
    amount: int | None,
    allocation: Allocation | None,
    *,
    tolerance: int,
    require_approval: bool,
) -> ReconciliationStatus:
    """``amount`` is an invoice's total or a payment's amount; None when it is not known."""
    if allocation is None:
        return ReconciliationStatus.UNMATCHED
    if not (allocation.has_automatic or allocation.has_approved):
        return (
            ReconciliationStatus.SUGGESTED
            if allocation.has_suggested
            else ReconciliationStatus.UNMATCHED
        )
    if amount is None or allocation.total < amount - tolerance:
        return ReconciliationStatus.PARTIALLY_MATCHED
    if require_approval and allocation.has_automatic:
        return ReconciliationStatus.SUGGESTED
    return ReconciliationStatus.RECONCILED


def _allocations(session: Session, batch_id: int, column: Any) -> dict[int, Allocation]:
    query = (
        select(column, MatchGroup.status, func.sum(MatchGroupItem.allocated_minor))
        .join(MatchGroup, MatchGroup.id == MatchGroupItem.match_group_id)
        .where(MatchGroup.batch_id == batch_id, MatchGroup.status.in_(ACTIVE), column.is_not(None))
        .group_by(column, MatchGroup.status)
    )
    found: dict[int, Allocation] = defaultdict(Allocation)
    for entity_id, status, allocated in session.execute(query).tuples():
        allocation = found[entity_id]
        if status == MatchStatus.AUTO_MATCHED:
            allocation.automatic += allocated
            allocation.has_automatic = True
        elif status == MatchStatus.APPROVED:
            allocation.approved += allocated
            allocation.has_approved = True
        else:
            allocation.has_suggested = True
    return found


def recompute_statuses(session: Session, batch_id: int, settings: MatchingSettings) -> None:
    """Derive every status of the batch from its matches and store what changed."""
    session.flush()
    tolerance = settings.amount_tolerance_minor
    require_approval = settings.require_approval_for_auto_matches

    def status_of(amount: int | None, allocation: Allocation | None) -> ReconciliationStatus:
        return derive_status(
            amount, allocation, tolerance=tolerance, require_approval=require_approval
        )

    invoices = _allocations(session, batch_id, MatchGroupItem.invoice_id)
    invoice_rows = session.execute(
        select(Invoice.id, Invoice.total_minor, Invoice.reconciliation_status).where(
            Invoice.batch_id == batch_id
        )
    ).tuples()
    invoice_changes = [
        {"id": number, "reconciliation_status": status.value}
        for number, total, current in invoice_rows
        if (status := status_of(total, invoices.get(number))) != current
    ]

    receipts = _allocations(session, batch_id, MatchGroupItem.receipt_id)
    receipt_rows = session.execute(
        select(Receipt.id, Receipt.reconciliation_status).where(Receipt.batch_id == batch_id)
    ).tuples()
    receipt_changes = []
    for number, current in receipt_rows:
        # A receipt pays its whole amount or nothing, so it is never partly matched.
        status = status_of(0, receipts.get(number))
        if status != current:
            receipt_changes.append({"id": number, "reconciliation_status": status.value})

    transactions = _allocations(session, batch_id, MatchGroupItem.bank_transaction_id)
    rows = list(
        session.execute(
            select(
                BankTransaction.id,
                BankTransaction.amount_minor,
                BankTransaction.allocated_minor,
                BankTransaction.reconciliation_status,
                BankTransaction.cross_source_twin_id,
            ).where(BankTransaction.batch_id == batch_id)
        ).tuples()
    )
    derived: dict[int, tuple[ReconciliationStatus, int]] = {}
    for number, amount, _, _, twin in rows:
        if twin is None:
            allocation = transactions.get(number)
            status = status_of(amount, allocation)
            derived[number] = (status, allocation.total if allocation else 0)
    transaction_changes = []
    for number, _, allocated, current, twin in rows:
        if twin is not None:
            # The twin stands for the same payment; its own allocation would count it twice.
            status = derived.get(twin, (ReconciliationStatus.UNMATCHED, 0))[0]
            wanted = (status, 0)
        else:
            wanted = derived[number]
        if wanted != (current, allocated):
            transaction_changes.append(
                {
                    "id": number,
                    "reconciliation_status": wanted[0].value,
                    "allocated_minor": wanted[1],
                }
            )

    for model, changes in (
        (Invoice, invoice_changes),
        (Receipt, receipt_changes),
        (BankTransaction, transaction_changes),
    ):
        _apply(session, model, changes)


def release(session: Session, transaction_ids: Collection[int]) -> None:
    """Transactions none of whose counted matches remain hold nothing until the next
    ``recompute_statuses``. Lets a corrected, lower amount be saved before then: loaded objects are
    left alone, so their pending changes stay.
    """
    if transaction_ids:
        session.execute(
            update(BankTransaction)
            .where(BankTransaction.id.in_(list(transaction_ids)))
            .values(allocated_minor=0)
            .execution_options(synchronize_session=False)
        )


def _apply(
    session: Session,
    model: type[Invoice] | type[Receipt] | type[BankTransaction],
    changes: Sequence[dict[str, Any]],
) -> None:
    if not changes:
        return
    session.execute(update(model), changes)
    # Bulk updates by primary key bypass objects that are already loaded.
    changed = {change["id"] for change in changes}
    for item in list(session.identity_map.values()):
        if isinstance(item, model) and item.id in changed:
            session.expire(item)
