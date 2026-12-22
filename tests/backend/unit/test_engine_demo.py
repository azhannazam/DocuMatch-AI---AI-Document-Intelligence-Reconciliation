"""The engines on the demo set in sample-data: what a reviewer should see."""

import importlib.util
import json
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.engines.matching import plan_matches
from app.engines.types import (
    DocumentFact,
    EngineConfig,
    Finding,
    GroupFact,
    InvoiceFact,
    MatchingInput,
    MatchingPlan,
    MatchStatus,
    ReceiptFact,
    TransactionFact,
    ValidationInput,
)
from app.engines.validation import validate
from app.pipelines.normalise import amount_to_minor, identifier, party_name

ROOT = Path(__file__).resolve().parents[3]
SAMPLES = ROOT / "sample-data"
STATEMENT_DOCUMENT, LISTING_DOCUMENT = 100, 101


def _generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "demo_generator", ROOT / "scripts" / "generate_sample_data.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _minor(text: str) -> int:
    minor = amount_to_minor(text)
    assert minor is not None
    return minor


@pytest.fixture(scope="module")
def demo() -> tuple[MatchingInput, dict[str, int]]:
    """Facts as the services would load them. Invoice ids are 1 to 20, as the file names."""
    expected: dict[str, Any] = json.loads((SAMPLES / "expected.json").read_text(encoding="utf-8"))
    invoices, receipts = [], []
    for name, entry in expected.items():
        fields = entry.get("fields", {})
        number = int(name.split("-")[-1].split(".")[0]) if "fields" in entry else 0
        if entry["doc_type"] == "INVOICE":
            invoices.append(
                InvoiceFact(
                    id=number,
                    document_id=number,
                    is_checked=True,
                    number=fields["invoice_number"],
                    number_norm=identifier(fields["invoice_number"]),
                    supplier=fields["supplier_name"],
                    supplier_norm=party_name(fields["supplier_name"]),
                    invoice_date=fields["invoice_date"],
                    due_date=fields["due_date"],
                    currency="USD",
                    total_minor=_minor(fields["total"]),
                )
            )
        elif entry["doc_type"] == "RECEIPT":
            receipts.append(
                ReceiptFact(
                    id=number,
                    document_id=50 + number,
                    is_checked=True,
                    number=fields["receipt_number"],
                    payee=fields["payee_name"],
                    payee_norm=party_name(fields["payee_name"]),
                    payment_date=fields["payment_date"],
                    amount_minor=_minor(fields["amount"]),
                    currency="USD",
                    invoice_number_norm=identifier(fields["referenced_invoice_number"]),
                )
            )
    payments = _generator().build_demo().payments
    lines = []
    line_ids: dict[str, int] = {}
    for source, document, base in (
        ("BANK_STATEMENT", STATEMENT_DOCUMENT, 1000),
        ("TRANSACTION_LISTING", LISTING_DOCUMENT, 2000),
    ):
        listed = [p for p in payments if source == "BANK_STATEMENT" or p.in_listing]
        for number, payment in enumerate(listed, 1):
            line = TransactionFact(
                id=base + number,
                document_id=document,
                is_checked=True,
                source_type=source,
                line_no=number,
                txn_date=payment.paid.isoformat(),
                description=payment.description,
                reference=payment.reference or None,
                reference_norm=identifier(payment.reference),
                direction="DEBIT" if payment.out else "CREDIT",
                amount_minor=payment.out or payment.into,
                currency="USD",
            )
            lines.append(line)
            if source == "BANK_STATEMENT":
                line_ids[f"{payment.description} {payment.out or payment.into}"] = line.id
    data = MatchingInput("USD", tuple(invoices), tuple(lines), tuple(receipts))
    return data, line_ids


def _line(line_ids: dict[str, int], start: str, amount: int) -> int:
    found = [
        key
        for text, key in line_ids.items()
        if text.startswith(start) and text.endswith(f" {amount}")
    ]
    assert len(found) == 1, (start, amount)
    return found[0]


@pytest.fixture(scope="module")
def plan(demo: tuple[MatchingInput, dict[str, int]]) -> MatchingPlan:
    return plan_matches(demo[0], EngineConfig())


def _proposal_of(plan: MatchingPlan, invoice_id: int) -> Any:
    found = [p for p in plan.proposals if invoice_id in p.invoices]
    assert len(found) <= 1
    return found[0] if found else None


def test_referenced_invoices_are_matched_automatically(plan: MatchingPlan) -> None:
    # Index % 4 == 2 carries no reference; 6 and 20 are duplicates; 10 lost a fee; 8 and 13 share
    # one payment; 12, 17 and 20 are unpaid.
    automatic = {1, 2, 4, 5, 9, 14, 16, 18}
    for invoice_id in automatic:
        proposal = _proposal_of(plan, invoice_id)
        assert proposal is not None, invoice_id
        assert proposal.status is MatchStatus.AUTO_MATCHED, (invoice_id, proposal.checks)
    others = [p for p in plan.proposals if p.status is MatchStatus.AUTO_MATCHED]
    assert {key for p in others for key in p.invoices} == automatic


def test_payments_by_supplier_alone_are_suggested(plan: MatchingPlan) -> None:
    for invoice_id in (3, 7, 11, 15, 19):
        proposal = _proposal_of(plan, invoice_id)
        assert proposal is not None, invoice_id
        assert proposal.status is MatchStatus.SUGGESTED
        assert proposal.all_gates_passed


def test_fee_reduced_payment_is_suggested(plan: MatchingPlan) -> None:
    proposal = _proposal_of(plan, 10)
    assert proposal.status is MatchStatus.SUGGESTED
    assert not proposal.all_gates_passed
    amount = next(check for check in proposal.checks if check.rule == "AMOUNT_EQUAL")
    assert not amount.passed
    assert "729.00" in amount.detail
    assert "744.00" in amount.detail
    assert proposal.receipt_ids == (5,)


def test_one_payment_for_two_kestrel_invoices(plan: MatchingPlan) -> None:
    proposal = _proposal_of(plan, 8)
    assert proposal is _proposal_of(plan, 13)
    assert proposal.status is MatchStatus.SUGGESTED
    assert proposal.match_type == "ONE_TO_MANY"
    assert dict(proposal.invoices) == {8: 165900, 13: 336300}
    assert sum(proposal.transactions.values()) == 502200


def test_duplicate_invoices_are_never_automatic(plan: MatchingPlan) -> None:
    proposals = [p for p in plan.proposals if 6 in p.invoices or 20 in p.invoices]
    assert len(proposals) == 1
    assert proposals[0].status is MatchStatus.SUGGESTED
    unambiguous = next(check for check in proposals[0].checks if check.rule == "UNAMBIGUOUS")
    assert not unambiguous.passed


def test_unpaid_invoices_and_payments_without_invoice(plan: MatchingPlan) -> None:
    matched_lines = {key for p in plan.proposals for key in p.transactions}
    assert not {12, 17} & {key for p in plan.proposals for key in p.invoices}
    assert len(matched_lines) == 16
    assert all(key < 2000 for key in matched_lines)  # Statement lines stand for the payments.


def test_listing_lines_are_twins_of_statement_lines(
    demo: tuple[MatchingInput, dict[str, int]], plan: MatchingPlan
) -> None:
    listing = [line for line in demo[0].transactions if line.source_type == "TRANSACTION_LISTING"]
    assert set(plan.twins) == {line.id for line in listing}
    assert all(1000 < key < 2000 for key in plan.twins.values())


def _findings(
    demo: tuple[MatchingInput, dict[str, int]], plan: MatchingPlan
) -> tuple[Finding, ...]:
    data = demo[0]
    groups = tuple(
        GroupFact(index, p.status, p.pair_key, p.invoices, p.transactions, p.receipt_ids)
        for index, p in enumerate(plan.proposals, 1)
    )
    documents = tuple(
        DocumentFact(
            invoice.document_id,
            f"invoice-{invoice.id:02d}.pdf",
            "INVOICE",
            "EXTRACTED",
            None,
            None,
            (),
            {},
            0.95,
        )
        for invoice in data.invoices
    )
    return validate(
        ValidationInput(
            "USD", "2026-01-01", "2026-01-31", documents, data.invoices, data.transactions,
            data.receipts, groups, plan.twins, plan.counterparties, has_matching=True,
        ),
        EngineConfig(),
    )  # fmt: skip


def test_findings(demo: tuple[MatchingInput, dict[str, int]], plan: MatchingPlan) -> None:
    findings = _findings(demo, plan)
    line_ids = demo[1]
    unknown = _line(line_ids, "TRF QUICKPRINT", 200000)
    fee = _line(line_ids, "MONTHLY ACCOUNT FEE", 1200)
    by_rule: dict[str, set[int]] = {}
    for finding in findings:
        by_rule.setdefault(finding.rule_code, set()).add(finding.subject_id)
    assert by_rule["DUP-1"] == {20}
    assert unknown in by_rule["MIS-2"]
    assert unknown in by_rule["SUS-3"]
    assert unknown in by_rule["SUS-4"]
    assert not any(finding.subject_id == fee for finding in findings)
    group_of_10 = next(index for index, p in enumerate(_plan_of(plan), 1) if 10 in p.invoices)
    assert group_of_10 in by_rule["AMT-1"]
    # Unpaid; their due dates fall after the end of January.
    assert "MIS-1" not in by_rule
    assert len({finding.dedupe_key for finding in findings}) == len(findings)


def _plan_of(plan: MatchingPlan) -> tuple[Any, ...]:
    return plan.proposals


def test_unpaid_invoices_are_reported_when_due(
    demo: tuple[MatchingInput, dict[str, int]], plan: MatchingPlan
) -> None:
    data = demo[0]
    rules: Callable[[Finding], tuple[str, int]] = lambda f: (f.rule_code, f.subject_id)  # noqa: E731
    findings = validate(
        ValidationInput(
            "USD", "2026-01-01", "2026-02-28", (), data.invoices, data.transactions,
            data.receipts, (), plan.twins, plan.counterparties, has_matching=True,
        ),
        EngineConfig(),
    )  # fmt: skip
    assert {("MIS-1", key) for key in (12, 17, 20)} <= set(map(rules, findings))
