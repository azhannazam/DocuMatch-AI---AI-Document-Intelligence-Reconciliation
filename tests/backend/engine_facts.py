"""Builders of facts for the engine tests. Amounts in minor units, dates as ISO text."""

from collections.abc import Sequence

from app.engines.matching import plan_matches
from app.engines.types import (
    AiHint,
    EngineConfig,
    GroupFact,
    InvoiceFact,
    MatchingInput,
    MatchingPlan,
    MatchStatus,
    Proposal,
    ReceiptFact,
    TransactionFact,
)
from app.pipelines.normalise import identifier, party_name

SUPPLIER = "Northwind Supplies Ltd."


def invoice(
    key: int,
    number: str | None = "INV-1001",
    total: int | None = 100_000,
    *,
    supplier: str | None = SUPPLIER,
    day: str | None = "2026-01-05",
    due: str | None = "2026-02-04",
    currency: str = "USD",
    checked: bool = True,
    document_id: int | None = None,
) -> InvoiceFact:
    return InvoiceFact(
        key, document_id or key, checked, number, identifier(number), supplier,
        party_name(supplier), day, due, currency, total,
    )  # fmt: skip


def payment(
    key: int,
    amount: int = 100_000,
    description: str = "TRF NORTHWIND SUPPLIES",
    reference: str | None = None,
    *,
    day: str = "2026-01-10",
    source: str = "BANK_STATEMENT",
    direction: str = "DEBIT",
    currency: str = "USD",
    checked: bool = True,
    document_id: int | None = None,
    hint: AiHint | None = None,
) -> TransactionFact:
    document = document_id or (500 if source == "BANK_STATEMENT" else 600)
    return TransactionFact(
        key, document, checked, source, key, day, description, reference, identifier(reference),
        direction, amount, currency, hint,
    )  # fmt: skip


def receipt(
    key: int,
    amount: int = 100_000,
    invoice_number: str | None = "INV-1001",
    *,
    day: str = "2026-01-10",
    payee: str = SUPPLIER,
    checked: bool = True,
) -> ReceiptFact:
    return ReceiptFact(
        key, 900 + key, checked, f"R-{key}", payee, party_name(payee), day, amount, "USD",
        identifier(invoice_number),
    )  # fmt: skip


def approved(key: int, invoices: dict[int, int], lines: dict[int, int]) -> GroupFact:
    from app.engines.types import pair_key

    return GroupFact(key, MatchStatus.APPROVED, pair_key(invoices, lines), invoices, lines)


def plan(
    invoices: Sequence[InvoiceFact],
    lines: Sequence[TransactionFact],
    receipts: Sequence[ReceiptFact] = (),
    *,
    groups: Sequence[GroupFact] = (),
    rejected: Sequence[str] = (),
    config: EngineConfig | None = None,
) -> MatchingPlan:
    data = MatchingInput(
        "USD", tuple(invoices), tuple(lines), tuple(receipts), tuple(groups), frozenset(rejected)
    )
    return plan_matches(data, config or EngineConfig())


def of_invoice(result: MatchingPlan, key: int) -> Proposal | None:
    found = [proposal for proposal in result.proposals if key in proposal.invoices]
    assert len(found) <= 1
    return found[0] if found else None


def check(proposal: Proposal, rule: str) -> bool:
    return next(item.passed for item in proposal.checks if item.rule == rule)
