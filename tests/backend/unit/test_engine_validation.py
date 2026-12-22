"""Validation rules: each one positive and negative, and stable keys."""

from collections.abc import Sequence
from dataclasses import replace

import pytest
from engine_facts import approved, invoice, payment, receipt

from app.engines.duplicates import find_duplicates, fold
from app.engines.suspicious import is_outlier
from app.engines.types import (
    DocumentFact,
    EngineConfig,
    GroupFact,
    InvoiceFact,
    MatchStatus,
    ReceiptFact,
    TransactionFact,
    ValidationInput,
    pair_key,
)
from app.engines.validation import validate, validate_document


def group(
    key: int,
    invoices: dict[int, int],
    lines: dict[int, int],
    status: MatchStatus = MatchStatus.AUTO_MATCHED,
    receipts: tuple[int, ...] = (),
) -> GroupFact:
    return GroupFact(key, status, pair_key(invoices, lines), invoices, lines, receipts)


def run(
    invoices: Sequence[InvoiceFact] = (),
    lines: Sequence[TransactionFact] = (),
    groups: Sequence[GroupFact] = (),
    *,
    receipts: Sequence[ReceiptFact] = (),
    documents: Sequence[DocumentFact] = (),
    period_end: str | None = "2026-01-31",
    twins: dict[int, int] | None = None,
    counterparties: dict[int, str] | None = None,
    texts: dict[int, str] | None = None,
    has_matching: bool = True,
    config: EngineConfig | None = None,
) -> dict[str, list[tuple[int, int | None]]]:
    data = ValidationInput(
        "USD", "2026-01-01", period_end, tuple(documents), tuple(invoices), tuple(lines),
        tuple(receipts), tuple(groups), twins or {}, counterparties or {}, has_matching, texts,
    )  # fmt: skip
    found: dict[str, list[tuple[int, int | None]]] = {}
    findings = validate(data, config or EngineConfig())
    assert len({finding.dedupe_key for finding in findings}) == len(findings)
    assert validate(data, config or EngineConfig()) == findings
    for finding in findings:
        found.setdefault(finding.rule_code, []).append((finding.subject_id, finding.related_id))
    return found


def document(key: int = 1, status: str = "EXTRACTED", **changes: object) -> DocumentFact:
    fact = DocumentFact(key, f"file-{key}.pdf", "INVOICE", status, None, None, (), {}, 0.9)
    return replace(fact, **changes)  # type: ignore[arg-type]


# --- Duplicates ---


def test_dup_1_same_supplier_and_number() -> None:
    found = run([invoice(1), invoice(2, total=5)], period_end=None, has_matching=False)
    assert found == {"DUP-1": [(2, 1)]}


def test_dup_1_needs_the_same_supplier() -> None:
    other = invoice(2, supplier="Brightwater Cleaning Services")
    assert run([invoice(1), other], has_matching=False) == {}


def test_dup_2_same_total_and_date_with_another_number() -> None:
    found = run([invoice(1, "A-1"), invoice(2, "B-7")], has_matching=False)
    assert found == {"DUP-2": [(2, 1)]}
    assert run([invoice(1, "A-1"), invoice(2, "B-7", day="2026-01-06")], has_matching=False) == {}


def test_dup_3_misread_number() -> None:
    first, second = invoice(1, "INV-0042"), invoice(2, "INV-0O42", day="2026-02-20")
    assert run([first, second], has_matching=False) == {"DUP-3": [(2, 1)]}
    assert fold("INV0O42") == fold("1NV0042")


def test_dup_3_is_not_a_series_of_invoices() -> None:
    first, second = invoice(1, "INV-0041"), invoice(2, "INV-0042", day="2026-02-05")
    assert run([first, second], has_matching=False) == {}
    close = invoice(2, "INV-0042", day="2026-01-07")
    assert run([first, close], has_matching=False) == {"DUP-3": [(2, 1)]}


TEMPLATE = (
    "Northwind Supplies Ltd. Invoice {number} Date {day} " + "Paper and toner as agreed. " * 20
)


def test_dup_4_same_text_in_another_file() -> None:
    first, second = invoice(1, "INV-1001"), invoice(2, None, day=None, supplier=None)
    texts = {
        1: TEMPLATE.format(number="INV-1001", day="5 Jan"),
        2: TEMPLATE.format(number="INV-1001", day="5 Jan") + " x",
    }
    assert run([first, second], texts=texts, has_matching=False) == {"DUP-4": [(2, 1)]}
    assert run([first, second], has_matching=False) == {}


def test_dup_4_leaves_out_invoices_of_one_template() -> None:
    first, second = invoice(1, "INV-1001"), invoice(2, "INV-1077", day="2026-02-05")
    texts = {
        1: TEMPLATE.format(number="INV-1001", day="5 Jan"),
        2: TEMPLATE.format(number="INV-1077", day="5 Feb"),
    }
    assert run([first, second], texts=texts, has_matching=False) == {}


def test_duplicate_key_is_by_document() -> None:
    findings = find_duplicates([invoice(2, document_id=8), invoice(1, document_id=9)], None)
    assert [(f.dedupe_key, f.subject_id, f.related_id) for f in findings] == [("DUP:8:9", 1, 2)]


# --- Matches ---


def test_amt_1_after_other_decided_matches() -> None:
    lines = [payment(10, 40_000), payment(11, 60_000), payment(12, 59_000)]
    groups = [
        group(1, {1: 40_000}, {10: 40_000}, MatchStatus.APPROVED),
        group(2, {1: 60_000}, {11: 60_000}),
    ]
    assert "AMT-1" not in run([invoice(1)], lines, groups)
    groups[1] = group(2, {1: 59_000}, {12: 59_000}, MatchStatus.SUGGESTED)
    # The approved part payment alone also leaves something open.
    assert run([invoice(1)], lines, groups)["AMT-1"] == [(1, 1), (2, 1)]


def test_amt_1_respects_the_tolerance() -> None:
    groups = [group(1, {1: 99_900}, {10: 99_900})]
    lines = [payment(10, 99_900)]
    assert "AMT-1" in run([invoice(1)], lines, groups)
    assert "AMT-1" not in run(
        [invoice(1)], lines, groups, config=EngineConfig(amount_tolerance_minor=100)
    )


@pytest.mark.parametrize(
    ("due", "period_end", "reported"),
    [
        ("2026-01-31", "2026-01-31", True),
        ("2026-02-01", "2026-01-31", False),
        (None, "2026-01-31", True),
        ("2026-03-01", None, True),
    ],
)
def test_mis_1(due: str | None, period_end: str | None, reported: bool) -> None:
    found = run([invoice(1, due=due)], period_end=period_end)
    assert ("MIS-1" in found) is reported


def test_mis_1_not_for_matched_or_zero_invoices() -> None:
    lines = [payment(10)]
    assert "MIS-1" not in run(
        [invoice(1)], lines, [group(1, {1: 100_000}, {10: 100_000}, MatchStatus.SUGGESTED)]
    )
    assert "MIS-1" not in run([invoice(1, total=0)])


def test_mis_2_needs_a_counterparty_and_leaves_out_charges() -> None:
    lines = [
        payment(10, 1_850, "CARD CITY PARKING"),
        payment(11, 1_200, "MONTHLY ACCOUNT FEE"),
        payment(12, 500, "TRF 1234"),
    ]
    found = run([], lines, counterparties={10: "CITY PARKING", 11: "MONTHLY ACCOUNT FEE"})
    assert found["MIS-2"] == [(10, None)]


def test_mis_3_only_when_receipts_are_expected() -> None:
    lines = [payment(10)]
    groups = [group(1, {1: 100_000}, {10: 100_000})]
    assert "MIS-3" not in run([invoice(1)], lines, groups)
    config = EngineConfig(expect_receipts=True)
    assert run([invoice(1)], lines, groups, config=config)["MIS-3"] == [(10, None)]
    with_receipt = [group(1, {1: 100_000}, {10: 100_000}, receipts=(1,))]
    assert "MIS-3" not in run(
        [invoice(1)], lines, with_receipt, receipts=[receipt(1)], config=config
    )


def test_nothing_is_missing_before_matching_ran() -> None:
    found = run(
        [invoice(1)],
        [payment(10, 200_000, "TRF QUICKPRINT")],
        counterparties={10: "QUICKPRINT"},
        has_matching=False,
    )
    assert found == {}


def test_twins_left_out_are_never_subjects() -> None:
    lines = [
        payment(10, 200_000, "TRF QUICKPRINT"),
        payment(20, 200_000, "TRF QUICKPRINT", source="TRANSACTION_LISTING"),
    ]
    found = run(
        [invoice(1, due="2026-03-01")],
        lines,
        twins={20: 10},
        counterparties={10: "QUICKPRINT", 20: "QUICKPRINT"},
    )
    assert all(subject != 20 for found_list in found.values() for subject, _ in found_list)
    assert found["MIS-2"] == [(10, None)]


# --- Suspicious ---


def test_sus_1_same_amount_to_the_same_counterparty() -> None:
    lines = [payment(10, 5_000, "TRF ACME"), payment(11, 5_000, "TRF ACME", day="2026-01-15")]
    names = {10: "ACME", 11: "ACME"}
    assert run([], lines, counterparties=names)["SUS-1"] == [(11, 10)]
    later = [lines[0], replace(lines[1], txn_date="2026-01-18")]
    assert "SUS-1" not in run([], later, counterparties=names)


def test_sus_1_not_for_payments_of_two_invoices() -> None:
    invoices = [invoice(1, "A-1", 5_000), invoice(2, "A-2", 5_000)]
    lines = [payment(10, 5_000), payment(11, 5_000, day="2026-01-12")]
    groups = [group(1, {1: 5_000}, {10: 5_000}), group(2, {2: 5_000}, {11: 5_000})]
    names = {10: "Northwind", 11: "Northwind"}
    assert "SUS-1" not in run(invoices, lines, groups, counterparties=names)


def test_sus_2_paid_before_the_invoice_date() -> None:
    lines = [payment(10, day="2026-01-01")]
    found = run([invoice(1)], lines, [group(1, {1: 100_000}, {10: 100_000}, MatchStatus.SUGGESTED)])
    assert found["SUS-2"] == [(10, 1)]
    assert "SUS-2" not in run([invoice(1)], [payment(10)], [group(1, {1: 100_000}, {10: 100_000})])


def test_sus_3_round_amount_without_invoice() -> None:
    assert run([], [payment(10, 200_000, "TRF 7")])["SUS-3"] == [(10, None)]
    assert "SUS-3" not in run([], [payment(10, 200_050, "TRF 7")])
    assert "SUS-3" not in run([], [payment(10, 50_000, "TRF 7")])


def test_sus_4_counterparty_on_no_invoice() -> None:
    lines = [payment(10, 1_850, "CARD CITY PARKING"), payment(11, 777, "TRF NORTHWIND SUPPLIES")]
    found = run(
        [invoice(1, due="2026-03-01")],
        lines,
        counterparties={10: "CITY PARKING", 11: "Northwind Supplies Ltd."},
    )
    assert found["SUS-4"] == [(10, None)]


def test_sus_5_unusual_amount() -> None:
    invoices = [invoice(n, f"A-{n}", 10_000 + n, day=f"2026-01-{n:02d}") for n in range(1, 6)]
    invoices.append(invoice(9, "A-9", 90_000, day="2026-01-09"))
    found = run(invoices, period_end=None, has_matching=True)
    assert found["SUS-5"] == [(9, None)]
    assert "SUS-5" not in run([*invoices[:-1], invoice(9, "A-9", 10_100, day="2026-01-09")])


def test_outliers() -> None:
    assert not is_outlier(10_001, [10_000] * 5 + [10_001])
    assert is_outlier(50_000, [10_000] * 5 + [50_000])


def test_sus_6_a_further_payment_names_a_paid_invoice() -> None:
    lines = [
        payment(10, reference="INV-1001"),
        payment(11, 5_000, "TRF NORTHWIND INV-1001", day="2026-01-25"),
    ]
    groups = [group(1, {1: 100_000}, {10: 100_000}, MatchStatus.APPROVED)]
    assert run([invoice(1)], lines, groups)["SUS-6"] == [(11, 1)]
    partly = [group(1, {1: 50_000}, {10: 50_000}, MatchStatus.APPROVED)]
    assert "SUS-6" not in run([invoice(1)], lines, partly)


def test_sus_7_payment_above_the_invoice() -> None:
    lines = [payment(10, 150_000)]
    found = run([invoice(1)], lines, [group(1, {1: 100_000}, {10: 100_000}, MatchStatus.SUGGESTED)])
    assert found["SUS-7"] == [(10, 1)]
    assert "SUS-7" not in run([invoice(1)], [payment(10)], [group(1, {1: 100_000}, {10: 100_000})])


def test_rules_can_be_switched_off() -> None:
    config = EngineConfig(enabled_suspicious_rules=frozenset({"SUS-1"}))
    assert "SUS-3" not in run([], [payment(10, 200_000, "TRF 7")], config=config)


# --- Documents ---


def test_document_rules() -> None:
    assert [
        f.rule_code
        for f in validate_document(
            document(status="NEEDS_REVIEW", issues=("Check it.",)), None, "USD"
        )
    ] == ["DOC-1"]
    assert [
        f.rule_code
        for f in validate_document(
            document(status="FAILED", error_code="SCHEMA_ERROR"), None, "USD"
        )
    ] == ["DOC-2"]
    assert validate_document(document(status="FAILED", error_code="CANCELLED"), None, "USD") == ()
    statement = document(
        doc_type="BANK_STATEMENT", arithmetic_issues=("The balance does not follow.",)
    )
    assert [(f.rule_code, f.severity) for f in validate_document(statement, None, "USD")] == [
        ("ARI-2", "HIGH")
    ]
    sums = document(arithmetic_issues=("The amounts do not add up.",))
    assert [(f.rule_code, f.severity) for f in validate_document(sums, None, "USD")] == [
        ("ARI-1", "MEDIUM")
    ]
    assert [
        f.rule_code for f in validate_document(document(), invoice(1, currency="EUR"), "USD")
    ] == ["CUR-1"]
    assert [
        f.rule_code for f in validate_document(document(other_currencies=("GBP",)), None, "USD")
    ] == ["CUR-1"]
    assert validate_document(document(), invoice(1), "USD") == ()


@pytest.mark.parametrize(
    ("day", "due", "issue", "reported"),
    [
        ("2026-01-05", "2026-01-01", None, True),
        ("1999-01-05", "1999-02-01", None, True),
        ("2026-01-05", "2027-03-01", None, True),
        ("2026-01-05", "2026-02-04", None, False),
        (
            "2026-01-05",
            None,
            'Written as "1/1/2099". The date is more than a year in the future.',
            True,
        ),
    ],
)
def test_dat_1(day: str, due: str | None, issue: str | None, reported: bool) -> None:
    fact = document(field_issues={"due_date": issue} if issue else {})
    found = validate_document(fact, invoice(1, day=day, due=due), "USD")
    assert bool(found) is reported
    assert all(f.rule_code == "DAT-1" for f in found)


def test_documents_in_validate() -> None:
    found = run([invoice(1, due="2026-03-01")], documents=[document(1, "NEEDS_REVIEW")])
    assert found == {"DOC-1": [(1, None)]}


def test_messages_show_amounts_as_text() -> None:
    data = ValidationInput(
        "USD", None, None, (), (invoice(1),), (payment(10, 72_900),), (),
        (group(1, {1: 72_900}, {10: 72_900}, MatchStatus.SUGGESTED),), {}, {}, True,
    )  # fmt: skip
    finding = next(f for f in validate(data, EngineConfig()) if f.rule_code == "AMT-1")
    assert (
        finding.message == "729.00 was paid, 271.00 less than the 1000.00 the invoice still owes."
    )
    assert finding.dedupe_key == "AMT:BT:10|INV:1"


def test_amt_1_when_a_person_used_part_of_a_payment() -> None:
    """15.00 of a 250.00 payment pays the last 15.00 of an invoice (QA of the whole system, L4)."""
    data = ValidationInput(
        "USD", None, None, (), (invoice(1),), (payment(10, 25_000), payment(11, 98_500)), (),
        (
            group(1, {1: 98_500}, {11: 98_500}, MatchStatus.APPROVED),
            group(2, {1: 1_500}, {10: 1_500}, MatchStatus.APPROVED),
        ),
        {}, {}, True,
    )  # fmt: skip
    finding = next(f for f in validate(data, EngineConfig()) if f.rule_code == "AMT-1")
    assert finding.message == (
        "15.00 of the 250.00 paid is used for the invoice; 235.00 of the payment is not used by "
        "any match."
    )
    assert finding.subject_id == 2


def test_approved_helper_is_consistent() -> None:
    fact = approved(1, {1: 5}, {2: 5})
    assert fact.pair_key == "BT:2|INV:1"


# --- Regressions found by QA of phase 3 ---


def test_sus_5_leaves_out_credit_notes() -> None:
    invoices = [invoice(key, f"INV-{key}", 100_000, due=None) for key in range(1, 7)]
    invoices.append(invoice(7, "CN-1", -20_000, due=None))
    assert "SUS-5" not in run(invoices, period_end=None)


def test_sus_6_not_after_a_mere_suggestion() -> None:
    lines = [payment(10, description="TRF INV-1001"), payment(11, description="TRF INV-1001")]
    groups = [group(1, {1: 100_000}, {10: 100_000}, MatchStatus.SUGGESTED)]
    assert "SUS-6" not in run([invoice(1)], lines, groups)


def test_sus_1_not_for_suggested_payments_that_name_different_invoices() -> None:
    invoices = [invoice(1, "INV-0001"), invoice(2, "INV-0002")]
    lines = [
        payment(10, description="NORTHWIND SUPPLIES INV-0001"),
        payment(11, description="NORTHWIND SUPPLIES INV-0002", day="2026-01-11"),
    ]
    groups = [
        group(1, {1: 100_000}, {10: 100_000}, MatchStatus.SUGGESTED),
        group(2, {2: 100_000}, {11: 100_000}, MatchStatus.SUGGESTED),
    ]
    names = {10: "Northwind Supplies Ltd.", 11: "Northwind Supplies Ltd."}
    assert "SUS-1" not in run(invoices, lines, groups, counterparties=names)


def test_charges_have_no_missing_invoice() -> None:
    lines = [
        payment(10, 2_500, "INTEREST ON OVERDRAFT"),
        payment(11, 1_000, "SMS ALERT FEE"),
        payment(12, 5_000, "CHQ BOOK CHARGES"),
        payment(13, 3_000, "TT CHARGES"),
    ]
    # As if the names were read: the rules themselves must see that these are charges.
    names = {line.id: line.description for line in lines}
    found = run([invoice(1, due="2026-03-01")], lines, counterparties=names)
    assert "MIS-2" not in found
    assert "SUS-4" not in found


def test_a_fee_paid_to_a_supplier_of_the_batch_is_reported() -> None:
    invoices = [invoice(1, "INV-0001", supplier="KPMG", due="2026-03-01")]
    lines = [
        payment(10, 450_000, "DD KPMG FEE"),
        payment(11, 450_000, "DD KPMG FEE", day="2026-01-11"),
    ]
    found = run(invoices, lines, counterparties={10: "KPMG", 11: "KPMG"})
    assert found["MIS-2"] == [(10, None), (11, None)]
    assert found["SUS-1"] == [(11, 10)]


def test_a_supplier_named_like_a_payment_service_is_no_charge() -> None:
    invoices = [invoice(1, "INV-0001", supplier="Wise Ltd", due="2026-03-01")]
    found = run(invoices, [payment(10, 3_000, "WISE FEE")], counterparties={10: "Wise Ltd"})
    assert found["MIS-2"] == [(10, None)]
