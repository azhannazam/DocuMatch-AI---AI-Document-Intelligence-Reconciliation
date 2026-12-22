"""Matching: a wrong automatic match is the worst result, a missed one only costs a click."""

from dataclasses import replace

import pytest
from engine_facts import approved, check, invoice, of_invoice, payment, plan, receipt

from app.engines.matching import (
    amount_score,
    check_selection,
    date_score,
    is_clear_lead,
    rank_candidates,
    score_text,
    transactions_to_ask,
    window_text,
)
from app.engines.types import (
    AiHint,
    EngineConfig,
    MatchingInput,
    MatchingPlan,
    MatchStatus,
    MatchType,
    pair_key,
)

AUTO, SUGGESTED = MatchStatus.AUTO_MATCHED, MatchStatus.SUGGESTED


def test_referenced_payment_is_automatic() -> None:
    result = plan([invoice(1)], [payment(10, reference="INV-1001")])
    proposal = of_invoice(result, 1)
    assert proposal is not None
    assert proposal.status is AUTO
    assert proposal.match_type is MatchType.ONE_TO_ONE
    assert dict(proposal.invoices) == {1: 100_000}
    assert dict(proposal.transactions) == {10: 100_000}
    assert proposal.score.total == 100
    assert all(item.passed for item in proposal.checks)
    rules = [item.rule for item in proposal.checks]
    assert rules == [
        "CURRENCY_EQUAL", "AMOUNT_EQUAL", "DATE_WINDOW", "IDENTIFIER_OR_SUPPLIER",
        "SCORE", "UNAMBIGUOUS", "DOCUMENTS_CHECKED", "ONE_TO_ONE", "ON_BANK_STATEMENT",
    ]  # fmt: skip
    assert [item.is_gate for item in proposal.checks] == [True] * 4 + [False] * 5


def test_supplier_alone_is_only_suggested() -> None:
    proposal = of_invoice(plan([invoice(1)], [payment(10)]), 1)
    assert proposal is not None
    assert proposal.status is SUGGESTED
    assert proposal.all_gates_passed
    assert not check(proposal, "SCORE")


@pytest.mark.parametrize(
    ("number", "description", "reference"),
    [
        ("INV-1", "TRF NORTHWIND SUPPLIES", "INV-12"),
        ("INV-1", "TRF NORTHWIND SUPPLIES INV-12", None),
        ("100200", "TRF NORTHWIND SUPPLIES 2100200", None),
        ("1001", "TRF NORTHWIND SUPPLIES 1,001.50", None),
        ("OC/26/0050", "TRF NORTHWIND SUPPLIES OC/26/00501", None),
        ("0050", "TRF NORTHWIND SUPPLIES OC/26/0050", None),
    ],
)
def test_a_number_inside_a_longer_one_is_not_found(
    number: str, description: str, reference: str | None
) -> None:
    proposal = of_invoice(
        plan([invoice(1, number)], [payment(10, 100_000, description, reference)]), 1
    )
    assert proposal is not None
    assert proposal.status is SUGGESTED
    assert proposal.score.identifier == 0


@pytest.mark.parametrize(
    ("description", "reference"),
    [
        ("TRF NORTHWIND SUPPLIES", "INV 2026 0042"),
        ("TRF NORTHWIND SUPPLIES/INV2026-0042", None),
        ("PAYMENT INV20260042 NORTHWIND", None),
    ],
)
def test_separators_may_differ(description: str, reference: str | None) -> None:
    result = plan([invoice(1, "INV-2026/0042")], [payment(10, 100_000, description, reference)])
    proposal = of_invoice(result, 1)
    assert proposal is not None
    assert proposal.score.identifier > 0


@pytest.mark.parametrize(
    ("description", "reference", "found"),
    [
        ("TRF ACME 1001", None, False),
        ("TRF ACME INVOICE 1001", None, True),
        ("TRF ACME INV#1001", None, True),
        ("TRF ACME", "1001", True),
    ],
)
def test_short_numbers_need_a_word_or_the_whole_reference(
    description: str, reference: str | None, found: bool
) -> None:
    result = plan(
        [invoice(1, "1001", supplier="Acme")],
        [payment(10, 100_000, description, reference)],
    )
    proposal = of_invoice(result, 1)
    assert proposal is not None
    assert (proposal.score.identifier > 0) is found
    # Even as the whole reference a short number never gives the full points.
    assert proposal.score.identifier <= 24.5


def test_short_number_as_reference_to_another_company_is_not_automatic() -> None:
    lines = [payment(10, 100_000, "TRF QUICKPRINT STUDIO", "1001")]
    proposal = of_invoice(plan([invoice(1, "1001")], lines), 1)
    assert proposal is not None
    assert proposal.status is SUGGESTED


def test_reference_with_another_supplier_named_is_not_automatic() -> None:
    invoices = [
        invoice(1),
        invoice(2, "BCS-7", 5_000, supplier="Brightwater Cleaning Services"),
    ]
    lines = [payment(10, 100_000, "TRF BRIGHTWATER CLEANING SERVICES", "INV-1001")]
    proposal = of_invoice(plan(invoices, lines), 1)
    assert proposal is not None
    assert proposal.status is SUGGESTED
    assert not check(proposal, "UNAMBIGUOUS")


def test_reference_with_an_unknown_name_is_not_automatic() -> None:
    lines = [payment(10, 100_000, "TRF ZENITH HOLDINGS", "INV-1001")]
    proposal = of_invoice(plan([invoice(1)], lines), 1)
    assert proposal is not None
    assert proposal.status is SUGGESTED


def test_two_equal_invoices_for_one_payment() -> None:
    invoices = [invoice(1, "INV-1001"), invoice(2, "INV-1002")]
    result = plan(invoices, [payment(10, 100_000, "TRF NORTHWIND SUPPLIES INV-1001 INV-1002")])
    assert all(p.status is SUGGESTED for p in result.proposals)
    assert len(result.proposals) == 1


def test_duplicate_invoices_are_never_automatic() -> None:
    invoices = [invoice(1), invoice(2)]
    result = plan(invoices, [payment(10, reference="INV-1001")])
    assert len(result.proposals) == 1
    proposal = result.proposals[0]
    assert proposal.status is SUGGESTED
    assert not check(proposal, "UNAMBIGUOUS")
    assert len(proposal.ambiguous) == 2


def test_the_copy_of_a_paid_invoice_is_not_matched_automatically_to_a_second_payment() -> None:
    """The original is paid and approved; the copy must not become automatic."""
    invoices = [invoice(1), invoice(2)]
    lines = [
        payment(10, reference="INV-1001"),
        payment(11, reference="INV-1001", day="2026-01-20"),
    ]
    groups = [approved(1, {1: 100_000}, {10: 100_000})]
    result = plan(invoices, lines, groups=groups)
    assert all(p.status is SUGGESTED for p in result.proposals)


def test_one_invoice_and_two_equal_payments() -> None:
    lines = [
        payment(10, reference="INV-1001"),
        payment(11, reference="INV-1001", day="2026-01-12"),
    ]
    result = plan([invoice(1)], lines)
    assert len(result.proposals) == 1
    assert result.proposals[0].status is SUGGESTED


def test_two_invoices_and_two_payments_that_name_them() -> None:
    invoices = [invoice(1, "INV-1001"), invoice(2, "INV-1002")]
    lines = [payment(10, reference="INV-1001"), payment(11, reference="INV-1002")]
    result = plan(invoices, lines)
    assert [(dict(p.invoices), p.status) for p in result.proposals] == [
        ({1: 100_000}, AUTO),
        ({2: 100_000}, AUTO),
    ]


def test_two_equal_invoices_and_two_equal_payments_without_names() -> None:
    invoices = [invoice(1, "A-1001"), invoice(2, "A-1002")]
    lines = [payment(10), payment(11, day="2026-01-11")]
    result = plan(invoices, lines)
    assert all(p.status is SUGGESTED for p in result.proposals)
    assert {key for p in result.proposals for key in p.transactions} == {10, 11}


def test_payment_that_names_two_invoices_but_pays_one_is_not_automatic() -> None:
    invoices = [invoice(1, "INV-1001"), invoice(2, "INV-1002", 50_000)]
    lines = [payment(10, 100_000, "TRF NORTHWIND SUPPLIES INV-1001 INV-1002")]
    proposal = of_invoice(plan(invoices, lines), 1)
    assert proposal is not None
    assert proposal.status is SUGGESTED


@pytest.mark.parametrize("description", ["TRF SERVICES", "TRF CLEANING SERVICES", "SERVICES"])
def test_part_of_a_supplier_name_does_not_pass_the_gate(description: str) -> None:
    supplier = "Brightwater Cleaning Services"
    proposal = of_invoice(
        plan([invoice(1, supplier=supplier)], [payment(10, 100_000, description)]), 1
    )
    assert proposal is not None
    assert not check(proposal, "IDENTIFIER_OR_SUPPLIER")
    assert proposal.status is SUGGESTED


@pytest.mark.parametrize("currency", ["EUR"])
def test_foreign_currency_is_never_a_candidate(currency: str) -> None:
    assert (
        plan([invoice(1)], [payment(10, reference="INV-1001", currency=currency)]).proposals == ()
    )
    assert (
        plan([invoice(1, currency=currency)], [payment(10, reference="INV-1001")]).proposals == ()
    )


def test_missing_invoice_date_fails_the_date_window() -> None:
    proposal = of_invoice(plan([invoice(1, day=None)], [payment(10, reference="INV-1001")]), 1)
    assert proposal is not None
    assert proposal.status is SUGGESTED
    assert not check(proposal, "DATE_WINDOW")


def test_missing_total_is_never_matched_but_listed_by_hand() -> None:
    invoices = [invoice(1, total=None)]
    lines = [payment(10, reference="INV-1001")]
    assert plan(invoices, lines).proposals == ()
    data = MatchingInput("USD", tuple(invoices), tuple(lines), ())
    candidates = rank_candidates(data, EngineConfig(), 1)
    assert [item.transaction_id for item in candidates] == [10]
    assert not candidates[0].all_gates_passed


def test_zero_total_is_never_matched() -> None:
    assert plan([invoice(1, total=0)], [payment(10, 1, reference="INV-1001")]).proposals == ()


@pytest.mark.parametrize(("days", "passes"), [(-1, False), (0, True), (90, True), (91, False)])
def test_date_window_edges(days: int, passes: bool) -> None:
    from datetime import date, timedelta

    day = (date(2026, 1, 5) + timedelta(days=days)).isoformat()
    proposal = of_invoice(plan([invoice(1)], [payment(10, reference="INV-1001", day=day)]), 1)
    assert proposal is not None
    assert check(proposal, "DATE_WINDOW") is passes


@pytest.mark.parametrize(("tolerance", "passes"), [(0, False), (1, True)])
def test_off_by_one_minor_unit(tolerance: int, passes: bool) -> None:
    config = EngineConfig(amount_tolerance_minor=tolerance)
    result = plan([invoice(1)], [payment(10, 100_001, reference="INV-1001")], config=config)
    proposal = of_invoice(result, 1)
    assert proposal is not None
    assert check(proposal, "AMOUNT_EQUAL") is passes
    assert (proposal.status is AUTO) is passes
    # Never more than either side.
    assert dict(proposal.invoices) == {1: 100_000}
    assert dict(proposal.transactions) == {10: 100_000}


def test_tolerance_never_allocates_more_than_the_payment() -> None:
    config = EngineConfig(amount_tolerance_minor=500)
    result = plan([invoice(1)], [payment(10, 99_600, reference="INV-1001")], config=config)
    proposal = of_invoice(result, 1)
    assert proposal is not None
    assert dict(proposal.invoices) == {1: 99_600}
    assert dict(proposal.transactions) == {10: 99_600}


def test_documents_that_need_review_are_never_automatic() -> None:
    for invoices, lines in (
        ([invoice(1, checked=False)], [payment(10, reference="INV-1001")]),
        ([invoice(1)], [payment(10, reference="INV-1001", checked=False)]),
    ):
        proposal = of_invoice(plan(invoices, lines), 1)
        assert proposal is not None
        assert proposal.status is SUGGESTED
        assert not check(proposal, "DOCUMENTS_CHECKED")


def test_rejected_pair_is_not_proposed_again() -> None:
    lines = [payment(10, reference="INV-1001")]
    rejected = [pair_key({1: 0}, {10: 0})]
    assert plan([invoice(1)], lines, rejected=rejected).proposals == ()


def test_after_a_rejection_the_other_candidate_is_proposed() -> None:
    lines = [
        payment(10, reference="INV-1001"),
        payment(11, reference="INV-1001", day="2026-01-12"),
    ]
    rejected = [pair_key({1: 0}, {10: 0})]
    proposal = of_invoice(plan([invoice(1)], lines, rejected=rejected), 1)
    assert proposal is not None
    assert dict(proposal.transactions) == {11: 100_000}


def test_approved_partial_payment_counts() -> None:
    lines = [
        payment(10, 40_000, reference="INV-1001"),
        payment(11, 60_000, reference="INV-1001"),
    ]
    groups = [approved(1, {1: 40_000}, {10: 40_000})]
    proposal = of_invoice(plan([invoice(1)], lines, groups=groups), 1)
    assert proposal is not None
    assert proposal.status is AUTO
    assert dict(proposal.invoices) == {1: 60_000}


def test_fully_approved_invoice_gets_nothing_more() -> None:
    lines = [payment(10, reference="INV-1001"), payment(11, reference="INV-1001")]
    groups = [approved(1, {1: 100_000}, {10: 100_000})]
    assert plan([invoice(1)], lines, groups=groups).proposals == ()


def test_partial_payments_that_name_the_invoice_form_one_group() -> None:
    lines = [
        payment(10, 40_000, reference="INV-1001"),
        payment(11, 50_000, reference="INV-1001", day="2026-01-20"),
    ]
    proposal = of_invoice(plan([invoice(1)], lines), 1)
    assert proposal is not None
    assert proposal.match_type is MatchType.MANY_TO_ONE
    assert proposal.status is SUGGESTED
    assert dict(proposal.transactions) == {10: 40_000, 11: 50_000}
    assert not check(proposal, "AMOUNT_EQUAL")


def test_partial_payments_never_exceed_the_invoice() -> None:
    lines = [
        payment(10, 60_000, reference="INV-1001"),
        payment(11, 60_000, reference="INV-1001", day="2026-01-12"),
        payment(12, 40_000, reference="INV-1001", day="2026-01-14"),
    ]
    proposal = of_invoice(plan([invoice(1)], lines), 1)
    assert proposal is not None
    assert dict(proposal.transactions) == {10: 60_000, 12: 40_000}


def test_one_payment_for_invoices_of_one_supplier() -> None:
    invoices = [
        invoice(1, "K-1", 30_000),
        invoice(2, "K-2", 45_000),
        invoice(3, "K-3", 99_999),
    ]
    proposal = of_invoice(plan(invoices, [payment(10, 75_000)]), 1)
    assert proposal is not None
    assert proposal.match_type is MatchType.ONE_TO_MANY
    assert proposal.status is SUGGESTED
    assert dict(proposal.invoices) == {1: 30_000, 2: 45_000}


def test_several_combinations_need_names() -> None:
    invoices = [invoice(n, f"K-100{n}", 10_000) for n in range(1, 5)]
    assert plan(invoices, [payment(10, 20_000)]).proposals == ()
    named = plan(invoices, [payment(10, 20_000, "TRF NORTHWIND SUPPLIES K-1002 K-1004")])
    assert [dict(p.invoices) for p in named.proposals] == [{2: 10_000, 4: 10_000}]


def test_a_rejected_pair_inside_a_combination() -> None:
    invoices = [invoice(1, "K-1", 30_000), invoice(2, "K-2", 45_000)]
    lines = [payment(10, 75_000, "TRF NORTHWIND SUPPLIES K-1 K-2")]
    assert plan(invoices, lines, rejected=[pair_key({1: 0}, {10: 0})]).proposals == ()


def test_a_rejected_combination_blocks_only_itself() -> None:
    invoices = [invoice(1, "K-1", 30_000), invoice(2, "K-2", 45_000)]
    lines = [payment(10, 75_000, "TRF NORTHWIND SUPPLIES K-1 K-2")]
    rejected = [pair_key({1: 0, 2: 0}, {10: 0})]
    result = plan(invoices, lines, rejected=rejected)
    assert all(len(p.invoices) == 1 for p in result.proposals)


def test_an_exact_single_match_is_preferred_over_a_combination() -> None:
    invoices = [
        invoice(1, "K-1", 30_000),
        invoice(2, "K-2", 45_000),
        invoice(3, "K-3", 75_000),
    ]
    result = plan(invoices, [payment(10, 75_000)])
    assert [dict(p.invoices) for p in result.proposals] == [{3: 75_000}]


def test_overpayment_allocates_only_what_is_owed() -> None:
    proposal = of_invoice(plan([invoice(1)], [payment(10, 150_000, reference="INV-1001")]), 1)
    assert proposal is not None
    assert proposal.status is SUGGESTED
    assert dict(proposal.transactions) == {10: 100_000}


def test_ai_hints_never_pass_a_gate() -> None:
    hint = AiHint("Northwind Supplies", ("INV-1001",))
    line = payment(10, 100_000, "IBG 55102 XQ", hint=hint)
    proposal = of_invoice(plan([invoice(1)], [line]), 1)
    assert proposal is not None
    assert proposal.status is SUGGESTED
    assert not check(proposal, "IDENTIFIER_OR_SUPPLIER")
    assert proposal.score.identifier == 0
    assert proposal.score.supplier == pytest.approx(10.5)


def test_a_listing_line_missing_from_the_statement_is_not_automatic() -> None:
    lines = [
        payment(10, 5_000, "TRF OTHER", day="2026-01-02"),
        payment(11, 5_000, "TRF OTHER", day="2026-01-31"),
        payment(20, reference="INV-1001", source="TRANSACTION_LISTING"),
    ]
    proposal = of_invoice(plan([invoice(1)], lines), 1)
    assert proposal is not None
    assert proposal.status is SUGGESTED
    assert not check(proposal, "ON_BANK_STATEMENT")


def test_twins_take_part_once() -> None:
    listed = payment(20, 100_000, "Northwind Supplies", "INV-1001", source="TRANSACTION_LISTING")
    lines = [payment(10, reference="INV-1001"), replace(listed, txn_date="2026-01-11")]
    result = plan([invoice(1)], lines)
    assert dict(result.twins) == {20: 10}
    proposal = of_invoice(result, 1)
    assert proposal is not None
    assert proposal.status is AUTO
    assert dict(proposal.transactions) == {10: 100_000}


def test_the_listing_line_stands_when_only_it_is_approved() -> None:
    lines = [
        payment(10, reference="INV-1001"),
        payment(20, reference="INV-1001", source="TRANSACTION_LISTING"),
    ]
    groups = [approved(1, {1: 100_000}, {20: 100_000})]
    assert dict(plan([invoice(1)], lines, groups=groups).twins) == {10: 20}


def test_two_payments_on_one_day_are_not_twins_of_one_line() -> None:
    lines = [
        payment(10, 5_000, "TRF NORTHWIND SUPPLIES"),
        payment(11, 5_000, "TRF NORTHWIND SUPPLIES"),
        payment(20, 5_000, "TRF NORTHWIND SUPPLIES", source="TRANSACTION_LISTING"),
    ]
    twins = plan([], lines).twins
    assert len(twins) == 1


def test_different_names_are_no_twins() -> None:
    lines = [
        payment(10, 5_000, "TRF NORTHWIND SUPPLIES"),
        payment(20, 5_000, "TRF BRIGHTWATER CLEANING", source="TRANSACTION_LISTING"),
    ]
    assert plan([], lines).twins == {}


def test_receipts_add_points_and_join_one_group() -> None:
    result = plan(
        [invoice(n, f"INV-100{n}", 50_000, supplier="Acme") for n in (1, 2)],
        [payment(10, 50_000, "TRF ACME", "INV-1001")],
        [receipt(1, 50_000, "INV-1001"), receipt(2, 50_000, "INV-1002")],
    )  # fmt: skip
    proposal = of_invoice(result, 1)
    assert proposal is not None
    assert proposal.receipt_ids == (1,)
    assert proposal.score.receipt == 5


def test_receipt_without_payment_joins_nothing() -> None:
    result = plan([invoice(1)], [], [receipt(1)])
    assert result.proposals == ()


def test_counterparties() -> None:
    lines = [
        payment(10),
        payment(11, 1_850, "CARD PAYMENT CITY PARKING"),
        payment(12, 1_200, "MONTHLY ACCOUNT FEE"),
        payment(13, 900, "TRF 99812"),
    ]
    assert plan([invoice(1)], lines).counterparties == {
        10: "Northwind Supplies Ltd.",
        11: "CITY PARKING",
    }


def test_transactions_to_ask() -> None:
    lines = (
        payment(10),
        payment(11, 1_000, "IBG 7781 XQ PAY"),
        payment(12, 1_200, "MONTHLY ACCOUNT FEE"),
        payment(13, 1_000, "IBG 99 HOLD", hint=AiHint()),
        payment(14, 1_000, "TRF 12", reference="INV-1001"),
        payment(15, 1_000, "CREDIT IN", direction="CREDIT"),
    )
    data = MatchingInput("USD", (invoice(1),), lines, ())
    assert transactions_to_ask(data, EngineConfig()) == (11,)


def test_check_selection_for_a_manual_match() -> None:
    data = MatchingInput(
        "USD", (invoice(1), invoice(2, "INV-1002", 50_000)),
        (payment(10, 150_000), payment(11, 100_000, currency="EUR")), (),
    )  # fmt: skip
    checks, score = check_selection(data, EngineConfig(), [1, 2], [10], [])
    assert all(item.passed for item in checks)
    assert score.amount == 40
    checks, _ = check_selection(data, EngineConfig(), [1], [11], [])
    assert not next(item for item in checks if item.rule == "CURRENCY_EQUAL").passed


def test_rank_candidates_lists_rejected_ones_best_first() -> None:
    lines = (payment(10, reference="INV-1001"), payment(11), payment(12, 7, "TRF ACME"))
    data = MatchingInput("USD", (invoice(1),), lines, (), rejected=frozenset({"BT:10|INV:1"}))
    assert [item.transaction_id for item in rank_candidates(data, EngineConfig(), 1)] == [10, 11]


@pytest.mark.parametrize(
    ("owed", "paid", "expected"),
    [
        (100_000, 100_000, 1.0),
        (100_000, 97_500, 0.5),
        (100_000, 95_000, 0.0),
        (None, 5, 0.0),
    ],
)
def test_amount_score(owed: int | None, paid: int, expected: float) -> None:
    assert amount_score(owed, paid) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("days", "expected"),
    [(None, 0.0), (0, 1.0), (30, 1.0), (60, 0.5), (90, 0.0), (91, 0.0), (-1, 0.0)],
)
def test_date_score(days: int | None, expected: float) -> None:
    assert date_score(days, EngineConfig()) == pytest.approx(expected)


def test_equal_scores_are_never_a_clear_lead() -> None:
    config = EngineConfig(auto_match_min_margin=0)
    assert not is_clear_lead(90, 90, config)
    assert is_clear_lead(90, 89.9, config)
    assert not is_clear_lead(90, 85, EngineConfig())
    assert is_clear_lead(90, 80, EngineConfig())


def test_reference_with_a_partly_matching_name_is_not_automatic() -> None:
    lines = [payment(10, 100_000, "TRF NORTHWIND TRADING", "INV-1001")]
    proposal = of_invoice(plan([invoice(1)], lines), 1)
    assert proposal is not None
    assert proposal.status is SUGGESTED


def test_reference_without_any_name_is_automatic() -> None:
    lines = [payment(10, 100_000, "ONLINE TRANSFER", "INV-1001")]
    proposal = of_invoice(plan([invoice(1)], lines), 1)
    assert proposal is not None
    assert proposal.status is AUTO


# --- Regressions found by QA of phase 3 ---


def automatic(result: MatchingPlan) -> list[str]:
    return [p.pair_key for p in result.proposals if p.status is AUTO]


def test_an_account_number_does_not_decide_between_recurring_invoices() -> None:
    invoices = [
        invoice(1, "1001", day="2026-01-05"),
        invoice(2, "1002", day="2026-02-05"),
    ]
    line = payment(10, description="DUITNOW NORTHWIND SUPPLIES ACCT NO 1001", day="2026-02-10")
    assert automatic(plan(invoices, [line])) == []


def test_a_date_is_not_an_invoice_number() -> None:
    invoices = [
        invoice(1, "100126", day="2026-01-05"),
        invoice(2, "200126", day="2026-01-20"),
    ]
    line = payment(10, description="FAST PAYMENT NORTHWIND SUPPLIES 10/01/26", day="2026-01-21")
    assert automatic(plan(invoices, [line])) == []


def test_a_purchase_order_number_is_not_an_invoice_number() -> None:
    invoices = [
        invoice(1, "4711", day="2026-01-05"),
        invoice(2, "4712", day="2026-01-20"),
    ]
    line = payment(10, description="IBG NORTHWIND SUPPLIES PO NO 4711", day="2026-02-10")
    assert automatic(plan(invoices, [line])) == []


def test_a_card_number_in_groups_is_not_an_invoice_number() -> None:
    invoices = [
        invoice(1, "12345678", day="2026-01-05"),
        invoice(2, "12345999", day="2026-01-20"),
    ]
    line = payment(10, description="POS NORTHWIND SUPPLIES CARD 1234-5678", day="2026-02-10")
    assert automatic(plan(invoices, [line])) == []


def test_a_short_name_does_not_stand_for_a_longer_company() -> None:
    invoices = [
        invoice(1, "INV-0042", 100_000, supplier="Acme"),
        invoice(2, "INV-0042", 150_000, supplier="Acme Logistics"),
    ]
    line = payment(10, 100_000, "IBG ACME LOGISTICS INV-0042")
    proposal = of_invoice(plan(invoices, [line]), 1)
    assert proposal is not None
    assert proposal.status is SUGGESTED
    assert not check(proposal, "UNAMBIGUOUS")


def test_a_short_name_alone_in_the_batch_is_no_proof() -> None:
    line = payment(10, 100_000, "IBG ACME LOGISTICS INV-0042")
    assert automatic(plan([invoice(1, "INV-0042", supplier="Acme")], [line])) == []


def test_a_name_followed_by_more_of_a_name_is_not_automatic() -> None:
    invoices = [
        invoice(1, "INV-0042", 100_000, supplier="Northwind Supplies"),
        invoice(2, "INV-0042", 150_000, supplier="Northwind Supplies Logistics"),
    ]
    line = payment(10, 100_000, "IBG NORTHWIND SUPPLIES LOGISTICS INV-0042")
    assert automatic(plan(invoices, [line])) == []


def test_the_same_number_of_another_supplier_is_a_doubt() -> None:
    invoices = [
        invoice(1, "INV-0042", 100_000, supplier="Acme"),
        invoice(2, "INV-0042", 150_000, supplier="Zenith Corp"),
    ]
    proposal = of_invoice(plan(invoices, [payment(10, 100_000, "IBG ACME INV-0042")]), 1)
    assert proposal is not None
    assert proposal.status is SUGGESTED
    assert not check(proposal, "UNAMBIGUOUS")


def test_a_suppliers_service_charge_still_matches() -> None:
    """Only suggested: "SERVICE" might also continue the name, as in "Northwind Service Centre"."""
    line = payment(10, description="TRF NORTHWIND SUPPLIES SERVICE CHARGE INV-1001")
    proposal = of_invoice(plan([invoice(1)], [line]), 1)
    assert proposal is not None
    assert dict(proposal.transactions) == {10: 100_000}


def test_a_name_followed_by_a_word_that_may_continue_it_is_not_automatic() -> None:
    line = payment(10, description="IBG ACME MOBILE INV-0042")
    assert automatic(plan([invoice(1, "INV-0042", supplier="Acme")], [line])) == []


def test_other_payments_naming_the_same_invoice_are_a_doubt() -> None:
    lines = [
        payment(10, 50_000, "IBG ACME INV-0002", day="2026-01-25"),
        payment(11, 50_000, "IBG ACME INV-0002", day="2026-01-06"),
        payment(12, 50_000, "IBG ACME INV-0002", day="2026-01-06"),
        payment(13, 50_000, "IBG ACME INV-0002", day="2026-01-06"),
    ]
    proposal = of_invoice(
        plan([invoice(2, "INV-0002", 50_000, supplier="Acme", day="2026-01-20")], lines), 2
    )
    assert proposal is not None
    assert proposal.status is SUGGESTED
    unambiguous = next(c for c in proposal.checks if c.rule == "UNAMBIGUOUS")
    assert not unambiguous.passed
    assert "also mentions invoice INV-0002" in unambiguous.detail


def test_a_hint_never_makes_a_match_automatic() -> None:
    hinted = payment(10, description="IBG INV-2026-0042", hint=AiHint("Northwind Supplies"))
    plain = replace(hinted, hint=None)
    invoices = [invoice(1, "INV-2026-0042")]
    with_hint, without = (
        of_invoice(plan(invoices, [hinted]), 1),
        of_invoice(plan(invoices, [plain]), 1),
    )
    assert with_hint is not None and without is not None
    assert with_hint.status is without.status is SUGGESTED
    assert not check(with_hint, "SCORE")


def test_a_hint_cannot_break_a_tie_for_an_automatic_match() -> None:
    lines = [
        payment(10, description="TRF NORTHWIND SUPPLIES", hint=AiHint("Northwind Supplies")),
        payment(11, description="TRF NORTHWIND SUPPLIES", day="2026-01-11"),
    ]
    assert automatic(plan([invoice(1)], lines)) == []


def test_unknown_ids_are_reported_clearly() -> None:
    data = MatchingInput("USD", (invoice(1),), (payment(10),), ())
    with pytest.raises(ValueError, match="Invoice 7 is not in this batch"):
        rank_candidates(data, EngineConfig(), 7)
    with pytest.raises(ValueError, match="Transaction 99 is not in this batch"):
        check_selection(data, EngineConfig(), [1], [99], [])
    with pytest.raises(ValueError, match="Invoice 2, 3 are not in this batch"):
        check_selection(data, EngineConfig(), [1, 2, 3], [10], [])
    with pytest.raises(ValueError, match="Receipt 5 is not in this batch"):
        check_selection(data, EngineConfig(), [1], [10], [5])


def test_when_not_all_candidates_are_compared_nothing_is_automatic() -> None:
    """More payments of the amount than are compared: one left out could be the right one."""
    lines = [payment(100 + key, description=f"SALARY STAFF {key}") for key in range(150)]
    lines.append(payment(10, reference="INV-1001"))
    proposal = of_invoice(plan([invoice(1)], lines), 1)
    assert proposal is not None
    assert dict(proposal.transactions) == {10: 100_000}
    assert proposal.status is SUGGESTED
    unambiguous = next(c for c in proposal.checks if c.rule == "UNAMBIGUOUS")
    assert "not all were compared" in unambiguous.detail


def test_doubts_read_the_same_whatever_the_order() -> None:
    invoices = [
        invoice(1, "INV-1001", 1, supplier="Northwind Supplies Ltd."),
        invoice(2, "INV-1001", 1, supplier="Northwind Ltd"),
        invoice(3, "INV-1001", 1, supplier="Acme"),
    ]
    lines = [payment(10, 1, "", "INV-1001")]
    assert plan(invoices, lines) == plan(invoices[::-1], lines)


@pytest.mark.parametrize(
    ("before", "after", "text"),
    [
        (0, 90, "on the invoice date or up to 90 days after it"),
        (1, 0, "on the invoice date or up to 1 day before it"),
        (0, 0, "on the invoice date"),
        (5, 90, "between 5 days before and 90 days after the invoice date"),
    ],
)
def test_window_text(before: int, after: int, text: str) -> None:
    config = EngineConfig(payment_window_days_before=before, payment_window_days_after=after)
    assert window_text(config) == text


def test_a_late_payment_names_the_window() -> None:
    late = payment(10, reference="INV-1001", day="2026-04-10")
    proposal = of_invoice(plan([invoice(1)], [late]), 1)
    assert proposal is not None
    detail = next(item.detail for item in proposal.checks if item.rule == "DATE_WINDOW")
    assert detail == (
        "Paid 95 days after the date of invoice INV-1001; "
        "payments must be made on the invoice date or up to 90 days after it."
    )


@pytest.mark.parametrize(("value", "text"), [(89.5, "89.5"), (90.0, "90"), (89.96, "90"), (0, "0")])
def test_score_text_matches_the_review_page(value: float, text: str) -> None:
    # The page shows Math.round(value * 10) / 10, so the rule line must read the same.
    assert score_text(value) == text


def test_the_score_rule_keeps_one_decimal() -> None:
    proposal = of_invoice(plan([invoice(1)], [payment(10, day="2026-03-01")]), 1)
    assert proposal is not None
    assert proposal.score.total == pytest.approx(60.83)
    detail = next(item.detail for item in proposal.checks if item.rule == "SCORE")
    assert detail == "Score 60.8 of 100; 85 is needed for an automatic match."
