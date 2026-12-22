"""The evaluation metrics, exactly as the Phase 4 contract defines them (section 5.2).

Pure functions: what the application produced goes in, numbers and per-item outcomes come out. A
metric with nothing to count has the value None, which the dashboard shows as "not measured": a
ratio over zero items is not 0 % and not 100 %.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import cache
from typing import Any

from rapidfuzz import fuzz

from app.engines.types import MatchStatus
from app.evaluation.ground_truth import GroundTruth, TrueInvoice, TrueTransaction
from app.models import DocStatus, DocType, EvalMetricGroup, EvalOutcome
from app.pipelines.normalise import identifier, minor_to_text, party_name

SUPPLIER_SIMILARITY = 90
# Documents that ask a person for attention after processing.
REVIEW_STATUSES = frozenset({DocStatus.NEEDS_REVIEW, DocStatus.FAILED, DocStatus.MAPPING_REQUIRED})
# What confidence scoring and validation can flag an invoice with.
FLAGGED_STATUSES = frozenset({DocStatus.NEEDS_REVIEW, DocStatus.FAILED})
NO_PAYMENT = "none"


@dataclass(frozen=True, slots=True)
class InvoiceValues:
    """The values the application produced, before any human correction."""

    invoice_number: str | None = None
    supplier_name: str | None = None
    invoice_date: str | None = None
    total_minor: int | None = None


@dataclass(frozen=True, slots=True)
class ObservedDocument:
    # After processing, before any column mapping is confirmed.
    status: str
    doc_type: str
    invoice: InvoiceValues | None = None


@dataclass(frozen=True, slots=True)
class ObservedLine:
    """A stored bank transaction and the dataset file it came from."""

    id: int
    file: str
    txn_date: str
    direction: str
    amount_minor: int
    description: str


@dataclass(frozen=True, slots=True)
class ObservedGroup:
    """A match. ``payments`` holds payment keys, as ``identify_lines`` gives them."""

    status: str
    score: float | None
    invoices: frozenset[str]
    payments: frozenset[str]


@dataclass(frozen=True, slots=True)
class Observations:
    documents: Mapping[str, ObservedDocument]
    # Pairs of files, each in sorted order.
    duplicate_pairs: frozenset[tuple[str, str]] = frozenset()
    # In the order the application made them; the first of equal scores wins.
    groups: tuple[ObservedGroup, ...] = ()


@dataclass(frozen=True, slots=True)
class Metric:
    numerator: int
    denominator: int
    extra: Mapping[str, Any] = field(default_factory=dict)

    @property
    def value(self) -> float | None:
        return ratio(self.numerator, self.denominator)

    def to_json(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "numerator": self.numerator,
            "denominator": self.denominator,
            **self.extra,
        }


@dataclass(frozen=True, slots=True)
class Item:
    metric_group: EvalMetricGroup
    item_key: str
    expected: str | None
    actual: str | None
    outcome: EvalOutcome


@dataclass(frozen=True, slots=True)
class Scores:
    metrics: dict[str, Metric]
    items: tuple[Item, ...]

    def metrics_json(self) -> dict[str, dict[str, Any]]:
        return {name: metric.to_json() for name, metric in self.metrics.items()}


def ratio(numerator: int, denominator: int) -> float | None:
    return None if denominator == 0 else numerator / denominator


def pair(first: str, second: str) -> tuple[str, str]:
    one, two = sorted((first, second))
    return one, two


def compute(truth: GroundTruth, observed: Observations) -> Scores:
    items: list[Item] = []
    metrics: dict[str, Metric] = {}
    wrong: set[str] = set()
    for check in _FIELD_CHECKS:
        metric, found = _field_accuracy(truth, observed, check)
        metrics[check.key] = metric
        items += found
        wrong |= {item.item_key for item in found if item.outcome is EvalOutcome.INCORRECT}
    for name, measure in (("duplicates", _duplicates), ("matching", _matching)):
        metric, found = measure(truth, observed)
        metrics[name] = metric
        items += found
    metrics["human_review"], found = _human_review(truth, observed, wrong)
    items += found
    metrics["review_usefulness"] = _review_usefulness(observed, wrong)
    return Scores(metrics, tuple(items))


# --- Line identification ---


# File, date, direction and amount: what a stored line must share with its transaction.
_LineKey = tuple[str, str, str, int]


def identify_lines(truth: GroundTruth, lines: Iterable[ObservedLine]) -> dict[int, str]:
    """The payment each stored line stands for, by line id.

    A line is a transaction of its file with the same date, direction and amount. Where several
    lines share these, they are paired with those transactions so that as many as possible are
    paired and the descriptions are as alike as possible in total. A statement line and its
    listing twin both get their payment's key. A line of no payment gets ``unrelated:<key>`` and
    one that is not in the dataset ``unknown:<file>#<id>``; neither is ever a correct link.
    """
    payment_of = truth.payment_of_transaction()
    candidates: dict[_LineKey, list[TrueTransaction]] = {}
    for doc in truth.documents:
        for item in doc.transactions:
            true_key: _LineKey = (
                doc.file,
                item.txn_date.isoformat(),
                item.direction,
                item.amount_minor,
            )
            candidates.setdefault(true_key, []).append(item)
    stored: dict[_LineKey, list[ObservedLine]] = {}
    for line in sorted(lines, key=lambda item: item.id):
        stored_key: _LineKey = (line.file, line.txn_date, line.direction, line.amount_minor)
        stored.setdefault(stored_key, []).append(line)

    found: dict[int, str] = {}
    for line_key, group in stored.items():
        choices = sorted(candidates.get(line_key, []), key=lambda item: item.key)
        for line, chosen in zip(group, _best_assignment(group, choices), strict=True):
            if chosen is None:
                found[line.id] = f"unknown:{line.file}#{line.id}"
            else:
                found[line.id] = payment_of.get(chosen.key, f"unrelated:{chosen.key}")
    return found


# Beyond this many transactions with the same file, date, direction and amount, the exact search
# would take too long; lines are then paired one by one, each with its most alike transaction.
_EXACT_LIMIT = 12


def _best_assignment(
    lines: list[ObservedLine], choices: list[TrueTransaction]
) -> list[TrueTransaction | None]:
    """For each line (in id order) its transaction, or None. Exact: over subsets of ``choices``,
    the most lines paired, then the greatest total similarity. Of equal answers, the one that pairs
    earlier lines with earlier transactions (by key) wins, so the result is deterministic.
    """
    scores = [
        [fuzz.token_sort_ratio(choice.description, line.description) for choice in choices]
        for line in lines
    ]
    if len(choices) > _EXACT_LIMIT:
        left = list(range(len(choices)))
        greedy: list[TrueTransaction | None] = []
        for row in scores:
            best = max(left, key=lambda index: row[index], default=None)
            greedy.append(None if best is None else choices[best])
            if best is not None:
                left.remove(best)
        return greedy

    @cache
    def solve(index: int, used: int) -> tuple[tuple[int, float], tuple[int, ...]]:
        """The best (paired, total) for lines from ``index`` on, and their choices (-1: none)."""
        if index == len(lines):
            return (0, 0.0), ()
        (paired, total), rest = solve(index + 1, used)
        best = ((paired, total), (-1, *rest))
        for choice in range(len(choices)):
            if used & (1 << choice):
                continue
            (paired, total), rest = solve(index + 1, used | (1 << choice))
            value = (paired + 1, total + scores[index][choice])
            if value > best[0]:
                best = (value, (choice, *rest))
        return best

    _, picks = solve(0, 0)
    return [None if pick < 0 else choices[pick] for pick in picks]


# --- Fields ---


@dataclass(frozen=True, slots=True)
class _FieldCheck:
    key: str
    group: EvalMetricGroup
    expected: Callable[[TrueInvoice], str]
    actual: Callable[[InvoiceValues], str | None]
    same: Callable[[str, str], bool]


def _same_number(expected: str, actual: str) -> bool:
    return identifier(actual) is not None and identifier(actual) == identifier(expected)


def _same_supplier(expected: str, actual: str) -> bool:
    one, two = party_name(expected), party_name(actual)
    return (
        one is not None
        and two is not None
        and fuzz.token_sort_ratio(one, two) >= SUPPLIER_SIMILARITY
    )


def _total_text(values: InvoiceValues) -> str | None:
    return None if values.total_minor is None else minor_to_text(values.total_minor)


_FIELD_CHECKS = (
    _FieldCheck(
        "invoice_number",
        EvalMetricGroup.INVOICE_NUMBER,
        lambda truth: truth.invoice_number,
        lambda values: values.invoice_number,
        _same_number,
    ),
    _FieldCheck(
        "total_amount",
        EvalMetricGroup.TOTAL_AMOUNT,
        lambda truth: minor_to_text(truth.total_minor),
        _total_text,
        lambda expected, actual: expected == actual,
    ),
    _FieldCheck(
        "invoice_date",
        EvalMetricGroup.INVOICE_DATE,
        lambda truth: truth.invoice_date.isoformat(),
        lambda values: values.invoice_date,
        lambda expected, actual: expected == actual,
    ),
    _FieldCheck(
        "supplier_name",
        EvalMetricGroup.SUPPLIER_NAME,
        lambda truth: truth.supplier_name,
        lambda values: values.supplier_name,
        _same_supplier,
    ),
)


def _invoice_values(document: ObservedDocument | None) -> InvoiceValues | str:
    """The values to compare, or why there are none: a failed or misclassified document counts as
    wrong.
    """
    if document is None:
        return "[not processed]"
    if document.status == DocStatus.FAILED:
        return "[failed]"
    if document.doc_type != DocType.INVOICE or document.invoice is None:
        return f"[read as {document.doc_type}]"
    return document.invoice


def _field_accuracy(
    truth: GroundTruth, observed: Observations, check: _FieldCheck
) -> tuple[Metric, list[Item]]:
    items = []
    for file, invoice in truth.invoices().items():
        expected = check.expected(invoice)
        values = _invoice_values(observed.documents.get(file))
        actual: str | None
        if isinstance(values, str):
            actual, is_right = values, False
        else:
            actual = check.actual(values)
            is_right = actual is not None and check.same(expected, actual)
        outcome = EvalOutcome.CORRECT if is_right else EvalOutcome.INCORRECT
        items.append(Item(check.group, file, expected, actual, outcome))
    right = sum(item.outcome is EvalOutcome.CORRECT for item in items)
    return Metric(right, len(items)), items


# --- Duplicates ---


def _duplicates(truth: GroundTruth, observed: Observations) -> tuple[Metric, list[Item]]:
    """Over unordered pairs. A flagged pair that the dataset does not list is a false positive,
    whatever the documents really are.
    """
    true_pairs = {pair(*item.files) for item in truth.duplicate_pairs}
    predicted = set(observed.duplicate_pairs)
    found = sorted(true_pairs & predicted)
    false = sorted(predicted - true_pairs)
    missed = sorted(true_pairs - predicted)
    items = [
        *(_pair_item(key, "duplicate", "flagged", EvalOutcome.TP) for key in found),
        *(_pair_item(key, "not a duplicate", "flagged", EvalOutcome.FP) for key in false),
        *(_pair_item(key, "duplicate", "not flagged", EvalOutcome.FN) for key in missed),
    ]
    tp, fp, fn = len(found), len(false), len(missed)
    extra = {
        "precision": ratio(tp, tp + fp),
        "recall": ratio(tp, tp + fn),
        "tp": tp,
        "fp": fp,
        "fn": fn,
    }
    # The headline value is the precision; the recall is in ``extra``.
    return Metric(tp, tp + fp, extra), items


def _pair_item(key: tuple[str, str], expected: str, actual: str, outcome: EvalOutcome) -> Item:
    return Item(EvalMetricGroup.DUPLICATE_DETECTION, "|".join(key), expected, actual, outcome)


# --- Matching ---


def predicted_payments(
    observed: Observations, invoice: str
) -> tuple[frozenset[str], MatchStatus | None]:
    """The payments of the invoice's automatic matches, else of its best suggestion, else none."""
    groups = [group for group in observed.groups if invoice in group.invoices]
    automatic = [group for group in groups if group.status == MatchStatus.AUTO_MATCHED]
    if automatic:
        return frozenset().union(*(group.payments for group in automatic)), MatchStatus.AUTO_MATCHED
    suggested = [group for group in groups if group.status == MatchStatus.SUGGESTED]
    if suggested:
        best = max(suggested, key=lambda group: group.score or 0.0)
        return best.payments, MatchStatus.SUGGESTED
    return frozenset(), None


def _matching(truth: GroundTruth, observed: Observations) -> tuple[Metric, list[Item]]:
    truth_links = truth.payments_of_invoice()
    invoices = set(truth_links) | {file for group in observed.groups for file in group.invoices}
    predicted = {file: predicted_payments(observed, file) for file in sorted(invoices)}

    items = []
    correct = 0
    for file, expected in truth_links.items():
        payments, source = predicted[file]
        is_right = payments == expected
        correct += is_right
        actual = _keys_text(payments) + (f" ({source.value})" if source else "")
        outcome = EvalOutcome.CORRECT if is_right else EvalOutcome.INCORRECT
        items.append(
            Item(EvalMetricGroup.TRANSACTION_MATCHING, file, _keys_text(expected), actual, outcome)
        )

    true_pairs = {(file, key) for file, keys in truth_links.items() for key in keys}
    source_of = {
        (file, key): source
        for file, (keys, source) in predicted.items()
        for key in keys
        if source is not None
    }
    predicted_pairs = set(source_of)
    for file, key in sorted(true_pairs | predicted_pairs):
        is_true, is_predicted = (file, key) in true_pairs, (file, key) in predicted_pairs
        if is_true:
            outcome = EvalOutcome.TP if is_predicted else EvalOutcome.FN
        else:
            outcome = EvalOutcome.FP
        source = source_of.get((file, key))
        items.append(
            Item(
                EvalMetricGroup.TRANSACTION_MATCHING,
                f"{file}|{key}",
                "linked" if is_true else "not linked",
                source.value if source else "not linked",
                outcome,
            )
        )

    automatic = {
        (file, key)
        for group in observed.groups
        if group.status == MatchStatus.AUTO_MATCHED
        for file in group.invoices
        for key in group.payments
    }
    right_pairs = len(true_pairs & predicted_pairs)
    right_automatic = len(automatic & true_pairs)
    extra = {
        "precision": ratio(right_pairs, len(predicted_pairs)),
        "recall": ratio(right_pairs, len(true_pairs)),
        "auto_precision": ratio(right_automatic, len(automatic)),
        "auto_pairs": len(automatic),
        "wrong_auto_pairs": len(automatic) - right_automatic,
        **_matching_notes(truth, {file: keys for file, (keys, _) in predicted.items()}),
    }
    return Metric(correct, len(truth_links), extra), items


def _matching_notes(truth: GroundTruth, predicted: Mapping[str, frozenset[str]]) -> dict[str, int]:
    """Two counts that explain the accuracy; neither changes it.

    ``duplicate_mixups``: wrong invoices whose error is the other copy of a true duplicate pair
    taking its payment. Either the invoice was given the other copy's true payments, or it got
    nothing while the other copy was given this invoice's true payments. The copies cannot be told
    apart from the documents, so the matcher cannot know which one is paid.

    ``partial_multi``: right invoices whose payment also pays an invoice that got no prediction.
    """
    links = truth.payments_of_invoice()
    partners: dict[str, set[str]] = {}
    for item in truth.duplicate_pairs:
        first, second = item.files
        partners.setdefault(first, set()).add(second)
        partners.setdefault(second, set()).add(first)

    def mixed_up(file: str) -> bool:
        mine, expected = predicted.get(file, frozenset()), links.get(file, frozenset())
        for other in partners.get(file, ()):
            theirs = links.get(other, frozenset())
            if mine and mine == theirs:
                return True
            if not mine and expected and predicted.get(other, frozenset()) == expected:
                return True
        return False

    paid_by: dict[str, set[str]] = {}
    for payment in truth.payments:
        for allocation in payment.allocations:
            paid_by.setdefault(payment.key, set()).add(allocation.invoice)

    def partial(file: str) -> bool:
        mine = predicted.get(file, frozenset())
        return any(
            not predicted.get(other) for key in mine for other in paid_by.get(key, set()) - {file}
        )

    wrong = [file for file, keys in links.items() if predicted.get(file, frozenset()) != keys]
    right = [file for file, keys in links.items() if keys and predicted.get(file) == keys]
    return {
        "duplicate_mixups": sum(mixed_up(file) for file in wrong),
        "partial_multi": sum(partial(file) for file in right),
    }


def _keys_text(keys: frozenset[str]) -> str:
    return ", ".join(sorted(keys)) or NO_PAYMENT


# --- Human review ---


def _human_review(
    truth: GroundTruth, observed: Observations, wrong: set[str]
) -> tuple[Metric, list[Item]]:
    invoices = truth.invoices()
    by_status: dict[str, int] = {}
    items = []
    for doc in truth.documents:
        found = observed.documents.get(doc.file)
        status = found.status if found else DocStatus.FAILED.value
        by_status[status] = by_status.get(status, 0) + 1
        expected = None
        if doc.file in invoices:
            expected = "has a wrong value" if doc.file in wrong else "all values right"
        flagged = status in REVIEW_STATUSES
        outcome = EvalOutcome.FLAGGED if flagged else EvalOutcome.NOT_FLAGGED
        items.append(Item(EvalMetricGroup.HUMAN_REVIEW, doc.file, expected, status, outcome))
    flagged_count = sum(item.outcome is EvalOutcome.FLAGGED for item in items)
    extra = {"by_status": dict(sorted(by_status.items()))}
    return Metric(flagged_count, len(items), extra), items


def _review_usefulness(observed: Observations, wrong: set[str]) -> Metric:
    """Of the invoices with a wrong value, those that were sent for review."""

    def flagged(file: str) -> bool:
        # A document the run has no record of was not sent anywhere.
        found = observed.documents.get(file)
        return found is not None and found.status in FLAGGED_STATUSES

    return Metric(sum(flagged(file) for file in wrong), len(wrong))
