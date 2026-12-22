"""The evaluation metrics on hand-computed cases (Phase 4 contract, section 5.2)."""

from typing import Any

import pytest

from app.evaluation.ground_truth import GroundTruth
from app.evaluation.metrics import (
    InvoiceValues,
    Observations,
    ObservedDocument,
    ObservedGroup,
    ObservedLine,
    compute,
    identify_lines,
    pair,
)
from app.models import EvalMetricGroup, EvalOutcome

INVOICES = {
    "a.pdf": ("NW-2026-0042", "Northwind Supplies Ltd", "2026-03-02", 12000),
    "b.pdf": ("CT-7", "Contoso Trading Limited", "2026-03-03", 5000),
    "c.pdf": ("FB-19", "Fabrikam plc", "2026-03-04", 7000),
    "d.pdf": ("FB-19", "Fabrikam plc", "2026-03-04", 7000),
}


def invoice(file: str) -> dict[str, Any]:
    number, supplier, day, total = INVOICES[file]
    return {
        "file": file,
        "doc_type": "INVOICE",
        "invoice": {
            "invoice_number": number,
            "supplier_name": supplier,
            "invoice_date": day,
            "total_minor": total,
        },
    }


def line(key: str, amount: int, description: str, **extra: Any) -> dict[str, Any]:
    return {
        "key": key,
        "txn_date": "2026-03-10",
        "direction": "DEBIT",
        "amount_minor": amount,
        "description": description,
        **extra,
    }


def truth(**changes: Any) -> GroundTruth:
    content: dict[str, Any] = {
        "dataset_name": "test",
        "dataset_version": "v1",
        "batch": {"currency": "GBP", "date_order": "DMY"},
        "documents": [
            *(invoice(file) for file in INVOICES),
            {
                "file": "statement.pdf",
                "doc_type": "BANK_STATEMENT",
                "transactions": [
                    line("S-1", 12000, "NORTHWIND NW-2026-0042"),
                    line("S-2", 5000, "CONTOSO CT-7"),
                    line("S-3", 999, "COFFEE SHOP"),
                    line("S-4", 3000, "FABRIKAM PART 1"),
                    line("S-5", 4000, "FABRIKAM PART 2"),
                ],
            },
            {
                "file": "listing.csv",
                "doc_type": "TRANSACTION_LISTING",
                "transactions": [line("L-1", 12000, "Northwind", same_payment_as="S-1")],
            },
        ],
        "duplicate_pairs": [{"files": ["d.pdf", "c.pdf"], "kind": "EXACT_RERENDER"}],
        "payments": [
            payment("P-1", ["S-1", "L-1"], "EXACT", [("a.pdf", 12000)]),
            payment("P-2", ["S-2"], "EXACT", [("b.pdf", 5000)]),
            payment("P-3", ["S-4"], "SPLIT", [("c.pdf", 3000)]),
            payment("P-4", ["S-5"], "SPLIT", [("c.pdf", 4000)]),
        ],
    }
    return GroundTruth.model_validate(content | changes)


def payment(
    key: str, lines: list[str], kind: str, allocations: list[tuple[str, int]]
) -> dict[str, Any]:
    return {
        "key": key,
        "transactions": lines,
        "kind": kind,
        "allocations": [{"invoice": file, "amount_minor": amount} for file, amount in allocations],
    }


def read(file: str, status: str = "EXTRACTED", **changes: Any) -> ObservedDocument:
    number, supplier, day, total = INVOICES[file]
    values = {
        "invoice_number": number,
        "supplier_name": supplier,
        "invoice_date": day,
        "total_minor": total,
    }
    return ObservedDocument(status, "INVOICE", InvoiceValues(**(values | changes)))


def all_read(**overrides: ObservedDocument) -> dict[str, ObservedDocument]:
    documents = {file: read(file) for file in INVOICES}
    documents["statement.pdf"] = ObservedDocument("EXTRACTED", "BANK_STATEMENT")
    documents["listing.csv"] = ObservedDocument("EXTRACTED", "TRANSACTION_LISTING")
    return documents | overrides


def group(
    status: str, invoices: set[str], payments: set[str], score: float | None = 100
) -> ObservedGroup:
    return ObservedGroup(status, score, frozenset(invoices), frozenset(payments))


def metric(scores: Any, name: str) -> dict[str, Any]:
    found: dict[str, Any] = scores.metrics_json()[name]
    return found


def outcomes(scores: Any, group_name: EvalMetricGroup) -> dict[str, EvalOutcome]:
    return {item.item_key: item.outcome for item in scores.items if item.metric_group == group_name}


# --- Fields ---


def test_every_field_right() -> None:
    scores = compute(truth(), Observations(all_read()))
    for name in ("invoice_number", "total_amount", "invoice_date", "supplier_name"):
        assert metric(scores, name) == {"value": 1.0, "numerator": 4, "denominator": 4}


def test_values_are_compared_as_the_application_normalises_them() -> None:
    documents = all_read(
        **{
            # Separators and case do not matter in a number; legal suffixes not in a name.
            "a.pdf": read(
                "a.pdf", invoice_number="nw 2026/0042", supplier_name="NORTHWIND SUPPLIES"
            ),
            "b.pdf": read("b.pdf", supplier_name="Contoso Trading Ltd."),
        }
    )
    scores = compute(truth(), Observations(documents))
    assert metric(scores, "invoice_number")["numerator"] == 4
    assert metric(scores, "supplier_name")["numerator"] == 4


def test_wrong_failed_and_misclassified_documents_count_as_wrong() -> None:
    documents = all_read(
        **{
            "a.pdf": read("a.pdf", total_minor=12001, invoice_date="2026-02-03"),
            "b.pdf": ObservedDocument("FAILED", "INVOICE", None),
            "c.pdf": ObservedDocument("EXTRACTED", "RECEIPT", None),
            "d.pdf": read("d.pdf", invoice_number=None, supplier_name="Wingtip Toys"),
        }
    )
    scores = compute(truth(), Observations(documents))
    assert metric(scores, "total_amount") == {"value": 0.25, "numerator": 1, "denominator": 4}
    assert metric(scores, "invoice_date")["numerator"] == 1
    assert metric(scores, "invoice_number")["numerator"] == 1
    assert metric(scores, "supplier_name")["numerator"] == 1
    items = {
        item.item_key: item
        for item in scores.items
        if item.metric_group == EvalMetricGroup.TOTAL_AMOUNT
    }
    assert (items["a.pdf"].expected, items["a.pdf"].actual) == ("120.00", "120.01")
    assert items["b.pdf"].actual == "[failed]"
    assert items["c.pdf"].actual == "[read as RECEIPT]"
    assert items["d.pdf"].outcome is EvalOutcome.CORRECT


def test_a_document_that_was_never_processed_counts_as_wrong() -> None:
    documents = all_read()
    del documents["a.pdf"]
    scores = compute(truth(), Observations(documents))
    assert metric(scores, "invoice_number")["numerator"] == 3
    assert metric(scores, "human_review")["by_status"]["FAILED"] == 1


def test_nothing_to_count_is_not_measured() -> None:
    statement_only = truth(
        documents=[{"file": "statement.pdf", "doc_type": "BANK_STATEMENT"}],
        duplicate_pairs=[],
        payments=[],
    )
    scores = compute(statement_only, Observations({}))
    for name in ("invoice_number", "total_amount", "matching", "duplicates", "review_usefulness"):
        assert metric(scores, name)["value"] is None, name
        assert metric(scores, name)["denominator"] == 0
    duplicates = metric(scores, "duplicates")
    assert (duplicates["precision"], duplicates["recall"]) == (None, None)
    matching = metric(scores, "matching")
    assert (matching["precision"], matching["recall"], matching["auto_precision"]) == (
        None,
        None,
        None,
    )
    assert metric(scores, "human_review") == {
        "value": 1.0,
        "numerator": 1,
        "denominator": 1,
        "by_status": {"FAILED": 1},
    }


# --- Duplicates ---


def test_duplicate_pairs() -> None:
    found = Observations(all_read(), duplicate_pairs=frozenset({pair("c.pdf", "d.pdf")}))
    scores = compute(truth(), found)
    assert metric(scores, "duplicates") == {
        "value": 1.0,
        "numerator": 1,
        "denominator": 1,
        "precision": 1.0,
        "recall": 1.0,
        "tp": 1,
        "fp": 0,
        "fn": 0,
    }

    wrong = Observations(all_read(), duplicate_pairs=frozenset({pair("b.pdf", "a.pdf")}))
    scores = compute(truth(), wrong)
    duplicates = metric(scores, "duplicates")
    assert (duplicates["tp"], duplicates["fp"], duplicates["fn"]) == (0, 1, 1)
    assert (duplicates["precision"], duplicates["recall"]) == (0.0, 0.0)
    assert outcomes(scores, EvalMetricGroup.DUPLICATE_DETECTION) == {
        "a.pdf|b.pdf": EvalOutcome.FP,
        "c.pdf|d.pdf": EvalOutcome.FN,
    }

    none = compute(truth(), Observations(all_read()))
    duplicates = metric(none, "duplicates")
    # Nothing flagged: the precision is not measured, the recall is 0.
    assert (duplicates["value"], duplicates["precision"], duplicates["recall"]) == (None, None, 0.0)


# --- Lines ---


def observed_line(number: int, file: str, amount: int, description: str) -> ObservedLine:
    return ObservedLine(number, file, "2026-03-10", "DEBIT", amount, description)


def test_twin_lines_map_to_one_payment() -> None:
    lines = [
        observed_line(1, "statement.pdf", 12000, "NORTHWIND NW-2026-0042"),
        observed_line(2, "listing.csv", 12000, "Northwind"),
        observed_line(3, "statement.pdf", 999, "COFFEE SHOP"),
        observed_line(4, "statement.pdf", 4321, "NOT IN THE DATASET"),
        # Same file, date and amount as line 1, which already took S-1.
        observed_line(5, "statement.pdf", 12000, "NORTHWIND AGAIN"),
    ]
    assert identify_lines(truth(), lines) == {
        1: "P-1",
        2: "P-1",
        3: "unrelated:S-3",
        4: "unknown:statement.pdf#4",
        5: "unknown:statement.pdf#5",
    }


def test_lines_with_the_same_amount_are_told_apart_by_description() -> None:
    same = truth(
        documents=[
            invoice("a.pdf"),
            {
                "file": "statement.pdf",
                "doc_type": "BANK_STATEMENT",
                "transactions": [
                    line("S-1", 5000, "CONTOSO CT-7"),
                    line("S-2", 5000, "NORTHWIND NW-2026-0042"),
                ],
            },
        ],
        duplicate_pairs=[],
        payments=[payment("P-1", ["S-2"], "EXACT", [("a.pdf", 5000)])],
    )
    lines = [observed_line(7, "statement.pdf", 5000, "NORTHWIND SUPPLIES NW-2026-0042")]
    assert identify_lines(same, lines) == {7: "P-1"}


# --- Matching ---


def test_matching_counts_twins_splits_and_unpaid_invoices() -> None:
    groups = (
        # The statement line and its listing twin are one payment.
        group("AUTO_MATCHED", {"a.pdf"}, {"P-1"}),
        group("SUGGESTED", {"b.pdf"}, {"P-2"}, score=70),
        # Paid in two parts.
        group("AUTO_MATCHED", {"c.pdf"}, {"P-3"}),
        group("AUTO_MATCHED", {"c.pdf"}, {"P-4"}),
    )
    scores = compute(truth(), Observations(all_read(), groups=groups))
    # d.pdf is a duplicate copy without a payment, and nothing proposes one: also right.
    assert metric(scores, "matching") == {
        "value": 1.0,
        "numerator": 4,
        "denominator": 4,
        "precision": 1.0,
        "recall": 1.0,
        "auto_precision": 1.0,
        "auto_pairs": 3,
        "wrong_auto_pairs": 0,
        "duplicate_mixups": 0,
        "partial_multi": 0,
    }


def test_the_best_suggestion_counts_and_automatic_matches_come_first() -> None:
    groups = (
        group("SUGGESTED", {"b.pdf"}, {"unrelated:S-3"}, score=60),
        group("SUGGESTED", {"b.pdf"}, {"P-2"}, score=80),
        group("SUGGESTED", {"a.pdf"}, {"P-1"}, score=95),
        # A wrong automatic match wins over the right suggestion.
        group("AUTO_MATCHED", {"a.pdf"}, {"P-2"}),
    )
    scores = compute(truth(), Observations(all_read(), groups=groups))
    matching = metric(scores, "matching")
    # b right; a wrong; c (unpaid in the observation, two payments in truth) wrong; d right.
    assert (matching["numerator"], matching["denominator"]) == (2, 4)
    assert (matching["auto_pairs"], matching["wrong_auto_pairs"], matching["auto_precision"]) == (
        1,
        1,
        0.0,
    )
    # Predicted pairs: (a, P-2) and (b, P-2); true pairs: a-P1, b-P2, c-P3, c-P4.
    assert (matching["precision"], matching["recall"]) == (0.5, 0.25)
    items = outcomes(scores, EvalMetricGroup.TRANSACTION_MATCHING)
    assert items["a.pdf"] is EvalOutcome.INCORRECT
    assert items["a.pdf|P-2"] is EvalOutcome.FP
    assert items["a.pdf|P-1"] is EvalOutcome.FN
    assert items["b.pdf|P-2"] is EvalOutcome.TP
    actual = {
        item.item_key: item.actual
        for item in scores.items
        if item.metric_group == EvalMetricGroup.TRANSACTION_MATCHING
    }
    assert actual["a.pdf"] == "P-2 (AUTO_MATCHED)"
    assert actual["c.pdf"] == "none"


def test_a_payment_of_several_invoices() -> None:
    several = truth(
        payments=[
            payment("P-9", ["S-1", "L-1"], "MULTI_INVOICE", [("a.pdf", 7000), ("b.pdf", 5000)])
        ],
    )
    groups = (group("AUTO_MATCHED", {"a.pdf", "b.pdf"}, {"P-9"}),)
    scores = compute(several, Observations(all_read(), groups=groups))
    matching = metric(scores, "matching")
    assert (matching["numerator"], matching["denominator"]) == (4, 4)
    assert (matching["auto_pairs"], matching["wrong_auto_pairs"]) == (2, 0)

    only_one = (group("AUTO_MATCHED", {"a.pdf"}, {"P-9"}),)
    matching = metric(compute(several, Observations(all_read(), groups=only_one)), "matching")
    assert matching["numerator"] == 3
    assert matching["recall"] == 0.5
    # a is right, but its payment also pays b, which got nothing.
    assert matching["partial_multi"] == 1


# --- Review ---


def test_human_review_and_review_usefulness() -> None:
    documents = all_read(
        **{
            "a.pdf": read("a.pdf", "NEEDS_REVIEW", total_minor=1),
            "b.pdf": read("b.pdf", total_minor=1),
            "c.pdf": ObservedDocument("FAILED", "UNKNOWN"),
            "listing.csv": ObservedDocument("MAPPING_REQUIRED", "TRANSACTION_LISTING"),
        }
    )
    scores = compute(truth(), Observations(documents))
    assert metric(scores, "human_review") == {
        "value": 0.5,
        "numerator": 3,
        "denominator": 6,
        "by_status": {"EXTRACTED": 3, "FAILED": 1, "MAPPING_REQUIRED": 1, "NEEDS_REVIEW": 1},
    }
    # Three invoices have a wrong value; a and c were flagged, b was not.
    usefulness = metric(scores, "review_usefulness")
    assert (usefulness["numerator"], usefulness["denominator"]) == (2, 3)
    items = {
        item.item_key: item
        for item in scores.items
        if item.metric_group == EvalMetricGroup.HUMAN_REVIEW
    }
    assert items["b.pdf"].outcome is EvalOutcome.NOT_FLAGGED
    assert items["b.pdf"].expected == "has a wrong value"
    assert items["d.pdf"].expected == "all values right"
    assert items["statement.pdf"].expected is None


@pytest.mark.parametrize("status", ["NEEDS_REVIEW", "FAILED"])
def test_flagged_statuses(status: str) -> None:
    documents = all_read(**{"a.pdf": read("a.pdf", status, total_minor=1)})
    usefulness = metric(compute(truth(), Observations(documents)), "review_usefulness")
    assert usefulness == {"value": 1.0, "numerator": 1, "denominator": 1}


def test_lines_are_paired_for_the_best_total_similarity() -> None:
    """Pairing line by line would give the first line the transaction it shares most words with,
    and leave the second line the wrong one.
    """
    acme = truth(
        documents=[
            invoice("a.pdf"),
            {
                "file": "statement.pdf",
                "doc_type": "BANK_STATEMENT",
                "transactions": [line("S-1", 5000, "ACME A1"), line("S-2", 5000, "RENT")],
            },
        ],
        duplicate_pairs=[],
        payments=[payment("P-1", ["S-1"], "EXACT", [("a.pdf", 5000)])],
    )
    lines = [
        observed_line(1, "statement.pdf", 5000, "ACME A1 RENT"),
        observed_line(2, "statement.pdf", 5000, "ACME A1"),
    ]
    assert identify_lines(acme, lines) == {1: "unrelated:S-2", 2: "P-1"}


def test_equal_lines_are_paired_in_order() -> None:
    twins = truth(
        documents=[
            {
                "file": "statement.pdf",
                "doc_type": "BANK_STATEMENT",
                "transactions": [line("S-2", 100, "FEE"), line("S-1", 100, "FEE")],
            },
        ],
        duplicate_pairs=[],
        payments=[],
    )
    lines = [
        observed_line(9, "statement.pdf", 100, "FEE"),
        observed_line(4, "statement.pdf", 100, "FEE"),
    ]
    # By line id, then by transaction key; the same every time.
    assert identify_lines(twins, lines) == {4: "unrelated:S-1", 9: "unrelated:S-2"}


def test_a_document_without_a_record_was_not_sent_for_review() -> None:
    documents = all_read(**{"a.pdf": read("a.pdf", total_minor=1)})
    del documents["b.pdf"]
    usefulness = metric(compute(truth(), Observations(documents)), "review_usefulness")
    # a and b are wrong; neither was flagged.
    assert usefulness == {"value": 0.0, "numerator": 0, "denominator": 2}


def test_a_payment_given_to_the_other_copy_of_a_duplicate() -> None:
    """c is truly paid by P-3 and P-4; its copy d has no payment of its own."""
    swapped = (group("AUTO_MATCHED", {"d.pdf"}, {"P-3", "P-4"}),)
    matching = metric(compute(truth(), Observations(all_read(), groups=swapped)), "matching")
    # a and b got nothing: two plain errors. d was given c's payments, and c got nothing while
    # d was given its payments: two mix-ups. The accuracy itself is unchanged by the count.
    assert (matching["numerator"], matching["denominator"]) == (0, 4)
    assert matching["duplicate_mixups"] == 2
    assert matching["partial_multi"] == 0

    shared = (
        group("AUTO_MATCHED", {"c.pdf"}, {"P-3", "P-4"}),
        group("SUGGESTED", {"d.pdf"}, {"P-3"}, score=70),
    )
    matching = metric(compute(truth(), Observations(all_read(), groups=shared)), "matching")
    # c is right; d is wrong, but P-3 alone is not c's set of payments: not a mix-up.
    assert (matching["numerator"], matching["duplicate_mixups"]) == (1, 0)


def test_mixups_need_a_true_duplicate_pair() -> None:
    swapped = (group("AUTO_MATCHED", {"b.pdf"}, {"P-1"}),)
    matching = metric(compute(truth(), Observations(all_read(), groups=swapped)), "matching")
    # a and b are not copies of each other, so giving b a's payment is a plain error.
    assert matching["duplicate_mixups"] == 0
