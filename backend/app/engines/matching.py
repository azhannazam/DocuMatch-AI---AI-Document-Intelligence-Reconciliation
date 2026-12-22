"""Which payment pays which invoice (specification 9.6, docs/phase-3-contract.md section 2).

A wrong automatic match is the worst possible result; a missed one only costs a person a click.
So a match is automatic only when every gate passes and nothing else fits about as well.
Allocations never exceed what is left of an invoice or a payment (business rule 3).
"""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date
from functools import cached_property, lru_cache
from itertools import chain, combinations, islice
from math import comb

import numpy as np
import numpy.typing as npt
from rapidfuzz import fuzz, process

from app.engines.similarity import (
    Description,
    Identifier,
    counterparty_name,
    identifier_score,
    is_bank_charge,
    name_similarity,
    naming,
    prepare,
    supplier_similarity,
)
from app.engines.twins import LISTING, STATEMENT, find_twins
from app.engines.types import (
    Candidate,
    EngineConfig,
    InvoiceFact,
    MatchingInput,
    MatchingPlan,
    MatchStatus,
    MatchType,
    Proposal,
    ReceiptFact,
    RuleCheck,
    ScoreBreakdown,
    TransactionFact,
    pair_key,
)
from app.pipelines.normalise import identifier, minor_to_text

AMOUNT_POINTS, IDENTIFIER_POINTS, SUPPLIER_POINTS, DATE_POINTS, RECEIPT_POINTS = 40, 35, 15, 10, 5
SUGGEST_MIN_SCORE = 50.0
# Hints of the model count for at most this much supplier similarity, and only for ranking and
# suggestions: an automatic match is decided on the stored texts alone.
HINT_SIMILARITY_CAP = 70.0
CANDIDATE_SIMILARITY = 70.0
# The amount score falls to 0 at this difference, as a share of the invoice.
AMOUNT_DECAY = 0.05
FULL_DATE_SCORE_DAYS = 30
RECEIPT_DAYS = 3
MAX_COMBINATION_SIZE = 5
MAX_COMBINATIONS = 10_000
# More candidates than this for one invoice are not all compared; none of them is then automatic.
# So with very many equal payments some equal invoices get no suggestion at all (accepted).
MAX_CANDIDATES = 100
_NOISE_SIMILARITY = 50.0
SAME_SUPPLIER = 85.0

CURRENCY_EQUAL = "CURRENCY_EQUAL"
AMOUNT_EQUAL = "AMOUNT_EQUAL"
DATE_WINDOW = "DATE_WINDOW"
IDENTIFIER_OR_SUPPLIER = "IDENTIFIER_OR_SUPPLIER"
SCORE = "SCORE"
UNAMBIGUOUS = "UNAMBIGUOUS"
DOCUMENTS_CHECKED = "DOCUMENTS_CHECKED"
ONE_TO_ONE = "ONE_TO_ONE"
ON_BANK_STATEMENT = "ON_BANK_STATEMENT"


# --- Policy ---


def amount_score(owed: int | None, paid: int) -> float:
    """1.0 when equal, falling in a straight line to 0 at a difference of 5 % of the invoice."""
    if owed is None or owed <= 0:
        return 0.0
    difference = abs(owed - paid)
    return max(0.0, 1.0 - difference / (AMOUNT_DECAY * owed))


def date_score(days: int | None, config: EngineConfig) -> float:
    """1.0 within 30 days of the invoice date, falling to 0 at the edge of the window."""
    if days is None or not in_window(days, config):
        return 0.0
    if abs(days) <= FULL_DATE_SCORE_DAYS:
        return 1.0
    edge = config.payment_window_days_after if days > 0 else config.payment_window_days_before
    return max(0.0, 1.0 - (abs(days) - FULL_DATE_SCORE_DAYS) / (edge - FULL_DATE_SCORE_DAYS))


def in_window(days: int, config: EngineConfig) -> bool:
    return -config.payment_window_days_before <= days <= config.payment_window_days_after


def is_clear_lead(score: float, other: float | None, config: EngineConfig) -> bool:
    """Whether a candidate is ahead of the next one by the margin. Equals are never clear."""
    if other is None:
        return True
    gap = round(score - other, 2)
    return gap > 0 and gap >= config.auto_match_min_margin


def total_points(
    amount: float, identifier_: float, supplier: float, days: float, receipt: bool
) -> ScoreBreakdown:
    """From scores of 0 to 1 (supplier 0 to 100) to points, the total capped at 100."""
    parts = (
        round(AMOUNT_POINTS * amount, 2),
        round(IDENTIFIER_POINTS * identifier_, 2),
        round(SUPPLIER_POINTS * supplier / 100, 2),
        round(DATE_POINTS * days, 2),
        float(RECEIPT_POINTS if receipt else 0),
    )
    return ScoreBreakdown(*parts, total=round(min(100.0, sum(parts)), 2))


# --- Facts, prepared once ---


@dataclass(frozen=True, slots=True)
class _Pair:
    """An invoice and a payment compared. Scores from 0 to 1, similarity from 0 to 100."""

    invoice: InvoiceFact
    transaction: TransactionFact
    owed: int | None
    paid: int
    days: int | None
    identifier: float
    similarity: float
    hint_similarity: float
    receipt: bool

    def score(
        self, config: EngineConfig, *, receipt: bool | None = None, hints: bool = True
    ) -> ScoreBreakdown:
        """With hints of the model for ranking; without them for deciding what is automatic."""
        hinted = min(self.hint_similarity, HINT_SIMILARITY_CAP) if hints else 0.0
        return total_points(
            amount_score(self.owed, self.paid),
            self.identifier,
            max(self.similarity, hinted),
            date_score(self.days, config),
            self.receipt if receipt is None else receipt,
        )

    def gates(self, config: EngineConfig) -> tuple[RuleCheck, ...]:
        return (
            _currency_check([self.invoice], [self.transaction]),
            _amount_check(self.owed, self.paid, config, several=False),
            _date_check([self], config),
            _identity_check([self], config),
        )

    def passes(self, config: EngineConfig) -> bool:
        return (
            self.invoice.currency == self.transaction.currency
            and self.owed is not None
            and abs(self.owed - self.paid) <= config.amount_tolerance_minor
            and self.days is not None
            and in_window(self.days, config)
            and self.identifies(config)
        )

    def identifies(self, config: EngineConfig) -> bool:
        return self.identifier > 0 or 0 < config.supplier_similarity_min <= self.similarity


class _Book:
    """Everything matching needs to know, looked up quickly."""

    def __init__(self, data: MatchingInput, config: EngineConfig) -> None:
        self.data = data
        self.config = config
        self.invoices = {invoice.id: invoice for invoice in data.invoices}
        self.transactions = {line.id: line for line in data.transactions}
        self.receipts = {receipt.id: receipt for receipt in data.receipts}
        self.invoice_paid: dict[int, int] = defaultdict(int)
        self.transaction_used: dict[int, int] = defaultdict(int)
        self.receipts_used: set[int] = set()
        for group in data.approved:
            for key, minor in group.invoices.items():
                self.invoice_paid[key] += minor
            for key, minor in group.transactions.items():
                self.transaction_used[key] += minor
            self.receipts_used.update(group.receipt_ids)
        self.twins = find_twins(data.transactions, set(self.transaction_used))
        self.descriptions = {
            line.id: Description.of(line.description) for line in data.transactions
        }
        self.numbers: dict[int, Identifier] = {}
        for invoice in data.invoices:
            prepared = prepare(invoice.number)
            if prepared is not None:
                self.numbers[invoice.id] = prepared
        # Where candidates were left out, nothing may be automatic.
        self.crowded_invoices: set[int] = set()
        self.crowded_lines: set[int] = set()
        self._near_cache: dict[tuple[object, ...], tuple[tuple[int, ...], frozenset[int]]] = {}

    # --- Amounts left ---

    def owed(self, invoice: InvoiceFact) -> int | None:
        if invoice.total_minor is None:
            return None
        return invoice.total_minor - self.invoice_paid[invoice.id]

    def left(self, line: TransactionFact) -> int:
        return line.amount_minor - self.transaction_used[line.id]

    @cached_property
    def debits(self) -> tuple[TransactionFact, ...]:
        """Payments that can still be matched: in the batch's currency, with something left."""
        return tuple(
            line
            for line in sorted(self.data.transactions, key=lambda item: item.id)
            if line.direction == "DEBIT"
            and line.id not in self.twins
            and line.currency == self.data.currency
            and self.left(line) > 0
        )

    @cached_property
    def open_invoices(self) -> tuple[InvoiceFact, ...]:
        return tuple(
            invoice
            for invoice in sorted(self.data.invoices, key=lambda item: item.id)
            if invoice.currency == self.data.currency and (self.owed(invoice) or 0) > 0
        )

    # --- Names and numbers ---

    @cached_property
    def named(self) -> dict[int, frozenset[int]]:
        """Invoices of the batch whose number a transaction contains, by transaction id."""
        return naming(self.data.invoices, self.data.transactions)

    @cached_property
    def same_number(self) -> dict[str, list[InvoiceFact]]:
        found: dict[str, list[InvoiceFact]] = defaultdict(list)
        for invoice in sorted(self.data.invoices, key=lambda item: item.id):
            if invoice.number_norm:
                found[invoice.number_norm].append(invoice)
        return found

    @cached_property
    def _lines_of_supplier(self) -> dict[str, set[int]]:
        found: dict[str, set[int]] = defaultdict(set)
        for line_id, similar in self.similarities.items():
            for supplier in similar:
                found[supplier].add(line_id)
        return found

    @cached_property
    def _hinted(self) -> tuple[TransactionFact, ...]:
        return tuple(line for line in self.debits if line.hint is not None)

    @cached_property
    def _suppliers(self) -> dict[str, list[InvoiceFact]]:
        found: dict[str, list[InvoiceFact]] = defaultdict(list)
        for invoice in sorted(self.data.invoices, key=lambda item: item.id):
            if invoice.supplier_norm:
                found[invoice.supplier_norm].append(invoice)
        return found

    @cached_property
    def similarities(self) -> dict[int, dict[str, float]]:
        """Supplier similarity of the stored text, by transaction id and supplier. Only above 0."""
        suppliers = sorted(self._suppliers)
        lines = sorted(self.data.transactions, key=lambda item: item.id)
        result: dict[int, dict[str, float]] = defaultdict(dict)
        if not suppliers or not lines:
            return result
        # A fast first look in C; the exact measure follows only where it may find something.
        full = [" ".join(self.descriptions[line.id].all_words) for line in lines]
        names = [self.descriptions[line.id].name_text for line in lines]
        rough = process.cdist(
            suppliers, full, scorer=fuzz.token_set_ratio, score_cutoff=_NOISE_SIMILARITY, workers=-1
        )
        rough_names = process.cdist(
            suppliers,
            names,
            scorer=fuzz.token_set_ratio,
            score_cutoff=_NOISE_SIMILARITY,
            workers=-1,
        )
        for row, column in zip(*((rough > 0) | (rough_names > 0)).nonzero(), strict=True):
            line = lines[int(column)]
            supplier = suppliers[int(row)]
            value = supplier_similarity(supplier, self.descriptions[line.id])
            if value > 0:
                result[line.id][supplier] = value
        return result

    def similarity(self, invoice: InvoiceFact, line: TransactionFact) -> float:
        if not invoice.supplier_norm:
            return 0.0
        return self.similarities.get(line.id, {}).get(invoice.supplier_norm, 0.0)

    def hint_similarity(self, invoice: InvoiceFact, line: TransactionFact) -> float:
        if line.hint is None or not line.hint.counterparty or not invoice.supplier:
            return 0.0
        return name_similarity(line.hint.counterparty, invoice.supplier)

    def hint_names(self, invoice: InvoiceFact, line: TransactionFact) -> bool:
        if line.hint is None or not invoice.number_norm:
            return False
        return any(identifier(ref) == invoice.number_norm for ref in line.hint.references)

    def other_supplier(self, invoice: InvoiceFact, line: TransactionFact) -> str | None:
        """Another supplier of the batch that the description names more clearly."""
        own = self.similarity(invoice, line)
        found = self.similarities.get(line.id, {})
        for supplier, value in sorted(found.items(), key=lambda item: (-item[1], item[0])):
            minimum = self.config.supplier_similarity_min
            if supplier != invoice.supplier_norm and value >= minimum and own < minimum < value:
                return self._suppliers[supplier][0].supplier or supplier
        return None

    def longer_supplier(self, invoice: InvoiceFact, line: TransactionFact) -> str | None:
        """Another supplier of the batch whose name contains this one and that the description
        names, as "Acme Logistics" for an invoice of "Acme".
        """
        own = invoice.supplier_norm
        if not own:
            return None
        own_words = own.split()
        for supplier, value in sorted(self.similarities.get(line.id, {}).items()):
            other_words = supplier.split()
            if (
                supplier != own
                and value >= self.config.supplier_similarity_min
                and len(other_words) > len(own_words)
                and any(
                    other_words[start : start + len(own_words)] == own_words
                    for start in range(len(other_words))
                )
            ):
                return self._suppliers[supplier][0].supplier or supplier
        return None

    # --- Receipts ---

    @cached_property
    def _receipts_of(self) -> dict[int, list[ReceiptFact]]:
        return {
            invoice.id: [r for r in self.data.receipts if _receipt_fits_invoice(r, invoice)]
            for invoice in self.data.invoices
        }

    def receipts_for(self, invoice: InvoiceFact, lines: Sequence[TransactionFact]) -> list[int]:
        """Receipts that are evidence for this payment of this invoice, not yet in a match."""
        found = [
            receipt
            for receipt in self._receipts_of.get(invoice.id, ())
            if receipt.id not in self.receipts_used
            and any(_receipt_fits_payment(receipt, invoice, line) for line in lines)
        ]
        named = [r.id for r in found if r.invoice_number_norm == invoice.number_norm]
        if named:
            return sorted(named)
        return [min(found, key=lambda r: r.id).id] if found else []

    # --- Pairs ---

    def pair(self, invoice: InvoiceFact, line: TransactionFact) -> _Pair:
        days = None
        if invoice.invoice_date:
            days = _ordinal(line.txn_date) - _ordinal(invoice.invoice_date)
        number = self.numbers.get(invoice.id)
        found = 0.0
        if number is not None and line.id in self.lines_naming(invoice.id):
            found = identifier_score(number, line.reference, line.description)
        return _Pair(
            invoice=invoice,
            transaction=line,
            owed=self.owed(invoice),
            paid=self.left(line),
            days=days,
            identifier=found,
            similarity=self.similarity(invoice, line),
            hint_similarity=self.hint_similarity(invoice, line),
            receipt=any(
                self.receipts[key].is_checked for key in self.receipts_for(invoice, [line])
            ),
        )

    def lines_naming(self, invoice_id: int) -> frozenset[int]:
        return self._naming.get(invoice_id, frozenset())

    @cached_property
    def _naming(self) -> dict[int, frozenset[int]]:
        found: dict[int, set[int]] = defaultdict(set)
        for line_id, invoices in self.named.items():
            for invoice_id in invoices:
                found[invoice_id].add(line_id)
        return {key: frozenset(value) for key, value in found.items()}

    def is_candidate(self, pair: _Pair) -> bool:
        """Specification 9.6.2: equal amount, the number in the text, or the supplier in time."""
        config = self.config
        if pair.owed is not None and abs(pair.owed - pair.paid) <= config.amount_tolerance_minor:
            return True
        if pair.identifier > 0 or self.hint_names(pair.invoice, pair.transaction):
            return True
        named_by_name = max(pair.similarity, pair.hint_similarity) >= CANDIDATE_SIMILARITY
        return named_by_name and pair.days is not None and in_window(pair.days, config)

    @cached_property
    def debit_index(self) -> dict[int, TransactionFact]:
        return {line.id: line for line in self.debits}

    @cached_property
    def _by_amount(self) -> tuple[list[int], list[int]]:
        ordered = sorted((self.left(line), line.id) for line in self.debits)
        return [amount for amount, _ in ordered], [line_id for _, line_id in ordered]

    def _reach(self, owed: int) -> int | None:
        """How far a payment may differ from the invoice and still matter for planning.

        Without the invoice number a pair scores at most 40 points for the amount and 30 for the
        supplier, date and receipt. Below this it is neither suggested nor close to an automatic
        match. None when every amount matters.
        """
        config = self.config
        floor = min(SUGGEST_MIN_SCORE, config.auto_match_min_score - config.auto_match_min_margin)
        spare = AMOUNT_POINTS + SUPPLIER_POINTS + DATE_POINTS + RECEIPT_POINTS - (floor - 1)
        if spare >= AMOUNT_POINTS:
            return None
        return max(config.amount_tolerance_minor, int(owed * AMOUNT_DECAY * spare / AMOUNT_POINTS))

    def _near(self, invoice: InvoiceFact, owed: int) -> tuple[tuple[int, ...], frozenset[int]]:
        """Candidates by amount, or by name close to the amount, best first, at most
        MAX_CANDIDATES; and those left out. Equal invoices share the work.
        """
        key = (owed, invoice.supplier_norm, invoice.supplier, invoice.invoice_date)
        if key in self._near_cache:
            return self._near_cache[key]
        config, tolerance = self.config, self.config.amount_tolerance_minor
        reach = self._reach(owed)
        amounts, line_ids = self._by_amount
        if reach is None:
            band = line_ids
        else:
            first, last = bisect_left(amounts, owed - reach), bisect_right(amounts, owed + reach)
            band = line_ids[first:last]
        found = []
        for line_id in band:
            line = self.debit_index[line_id]
            difference = abs(self.left(line) - owed)
            named = max(
                self.similarity(invoice, line),
                min(self.hint_similarity(invoice, line), HINT_SIMILARITY_CAP),
            )
            days = None
            if invoice.invoice_date:
                days = _ordinal(line.txn_date) - _ordinal(invoice.invoice_date)
            near = difference <= tolerance
            in_time = days is not None and in_window(days, config)
            if near or (named >= CANDIDATE_SIMILARITY and in_time):
                distance = abs(days) if days is not None else 2**31
                found.append(((not near, difference, -named, distance), line_id))
        found.sort()
        result = (
            tuple(line_id for _, line_id in found[:MAX_CANDIDATES]),
            frozenset(line_id for _, line_id in found[MAX_CANDIDATES:]),
        )
        self._near_cache[key] = result
        return result

    def candidate_pairs(
        self, invoices: Iterable[InvoiceFact], *, every: bool = False
    ) -> list[_Pair]:
        """The candidates of these invoices among the open payments.

        For planning, payments far from the amount that do not carry the invoice number are left
        out, since they could neither be suggested nor make a match doubtful. `every` keeps them,
        to list all candidates of one invoice.
        """
        debits = self.debit_index
        result = []
        for invoice in invoices:
            if invoice.currency != self.data.currency:
                continue
            keys = {key for key in self.lines_naming(invoice.id) if key in debits}
            keys.update(line.id for line in self._hinted if self.hint_names(invoice, line))
            owed = self.owed(invoice)
            if owed is not None and owed > 0:
                near, left_out = self._near(invoice, owed)
                keys.update(near)
                if left_out:
                    self.crowded_invoices.add(invoice.id)
                    self.crowded_lines.update(left_out)
                    if every:
                        keys.update(left_out)
            if every:
                similar = self._lines_of_supplier.get(invoice.supplier_norm or "", set())
                keys.update(key for key in similar if key in debits)
                keys.update(
                    line.id for line in self._hinted if self.hint_similarity(invoice, line) > 0
                )
            for key in sorted(keys):
                pair = self.pair(invoice, debits[key])
                if self.is_candidate(pair):
                    result.append(pair)
        return result

    @cached_property
    def statement_periods(self) -> list[tuple[str, str]]:
        days: dict[int, list[str]] = defaultdict(list)
        for line in self.data.transactions:
            if line.source_type == STATEMENT:
                days[line.document_id].append(line.txn_date)
        return [(min(found), max(found)) for found in days.values()]

    def missing_from_statement(self, line: TransactionFact) -> bool:
        """A listing line without a twin in a statement that covers its date."""
        if line.source_type != LISTING or line.id in self.twins.values():
            return False
        return any(first <= line.txn_date <= last for first, last in self.statement_periods)


@lru_cache(maxsize=65536)
def _ordinal(text: str) -> int:
    return date.fromisoformat(text).toordinal()


def _receipt_fits_invoice(receipt: ReceiptFact, invoice: InvoiceFact) -> bool:
    """Specification 9.6.6: it names the invoice, or the same supplier, amount and a later date."""
    if receipt.currency != invoice.currency or receipt.amount_minor is None:
        return False
    if receipt.invoice_number_norm:
        return receipt.invoice_number_norm == invoice.number_norm
    return (
        receipt.amount_minor == invoice.total_minor
        and receipt.payment_date is not None
        and invoice.invoice_date is not None
        and receipt.payment_date >= invoice.invoice_date
        and name_similarity(receipt.payee, invoice.supplier) >= SAME_SUPPLIER
    )


def _receipt_fits_payment(
    receipt: ReceiptFact, invoice: InvoiceFact, line: TransactionFact
) -> bool:
    if receipt.amount_minor not in (line.amount_minor, invoice.total_minor):
        return False
    if receipt.payment_date is None:
        return False
    return abs(_ordinal(receipt.payment_date) - _ordinal(line.txn_date)) <= RECEIPT_DAYS


# --- Rule checks in words ---


def _currency_check(invoices: Sequence[InvoiceFact], lines: Sequence[TransactionFact]) -> RuleCheck:
    currencies = sorted({i.currency for i in invoices} | {line.currency for line in lines})
    if len(currencies) == 1:
        return RuleCheck(CURRENCY_EQUAL, True, f"Both are in {currencies[0]}.")
    return RuleCheck(
        CURRENCY_EQUAL,
        False,
        f"The currencies differ ({', '.join(currencies)}). Amounts are never converted.",
    )


def _amount_check(owed: int | None, paid: int, config: EngineConfig, *, several: bool) -> RuleCheck:
    owes = "the invoices still owe" if several else "the invoice still owes"
    if owed is None:
        return RuleCheck(AMOUNT_EQUAL, False, "The invoice has no total.")
    difference = paid - owed
    if difference == 0:
        return RuleCheck(
            AMOUNT_EQUAL, True, f"{minor_to_text(paid)} was paid, exactly what {owes}."
        )
    side = "more" if difference > 0 else "less"
    detail = (
        f"{minor_to_text(paid)} was paid; {owes} {minor_to_text(owed)} "
        f"({minor_to_text(abs(difference))} {side})"
    )
    within = abs(difference) <= config.amount_tolerance_minor
    if within:
        detail += f", within the tolerance of {minor_to_text(config.amount_tolerance_minor)}"
    return RuleCheck(AMOUNT_EQUAL, within, detail + ".")


def _days(count: int) -> str:
    return f"{count} day{'' if count == 1 else 's'}"


def window_text(config: EngineConfig) -> str:
    """The payment window in words, e.g. "on the invoice date or up to 90 days after it"."""
    before, after = config.payment_window_days_before, config.payment_window_days_after
    if before == 0 and after == 0:
        return "on the invoice date"
    if before == 0:
        return f"on the invoice date or up to {_days(after)} after it"
    if after == 0:
        return f"on the invoice date or up to {_days(before)} before it"
    return f"between {_days(before)} before and {_days(after)} after the invoice date"


def score_text(value: float) -> str:
    """A score with at most one decimal, as the review pages show it: 89.5, or 90 for 90.0."""
    return f"{round(value, 1):g}"


def _date_check(pairs: Sequence[_Pair], config: EngineConfig) -> RuleCheck:
    window = window_text(config)
    for pair in pairs:
        number = pair.invoice.number or f"#{pair.invoice.id}"
        if pair.days is None:
            return RuleCheck(DATE_WINDOW, False, f"Invoice {number} has no invoice date.")
        if not in_window(pair.days, config):
            when = f"{_days(abs(pair.days))} {'after' if pair.days >= 0 else 'before'}"
            return RuleCheck(
                DATE_WINDOW,
                False,
                f"Paid {when} the date of invoice {number}; payments must be made {window}.",
            )
    if len(pairs) == 1 and pairs[0].days is not None:
        days = pairs[0].days
        when = (
            "on the invoice date"
            if days == 0
            else (f"{_days(abs(days))} {'after' if days > 0 else 'before'} the invoice date")
        )
        return RuleCheck(DATE_WINDOW, True, f"Paid {when}.")
    return RuleCheck(DATE_WINDOW, True, f"All payments were made {window}.")


def _identity_check(pairs: Sequence[_Pair], config: EngineConfig) -> RuleCheck:
    reasons = []
    for pair in pairs:
        number = pair.invoice.number or f"#{pair.invoice.id}"
        if pair.identifier >= 1:
            reasons.append(f"The reference is the invoice number {number}.")
        elif pair.identifier > 0:
            reasons.append(f"The payment mentions the invoice number {number}.")
        elif pair.identifies(config):
            reasons.append(
                f'The description names the supplier "{pair.invoice.supplier}" '
                f"(similarity {pair.similarity:.0f})."
            )
        else:
            supplier = pair.invoice.supplier or "unknown"
            return RuleCheck(
                IDENTIFIER_OR_SUPPLIER,
                False,
                f"The payment neither mentions invoice {number} nor clearly names its supplier "
                f'"{supplier}" (similarity {pair.similarity:.0f}, at least '
                f"{config.supplier_similarity_min:.0f} needed).",
            )
    return RuleCheck(IDENTIFIER_OR_SUPPLIER, True, " ".join(dict.fromkeys(reasons)))


def _condition(rule: str, passed: bool, detail: str) -> RuleCheck:
    return RuleCheck(rule, passed, detail, is_gate=False)


# --- Planning ---


@dataclass
class _Planner:
    book: _Book
    pairs: list[_Pair]
    proposals: list[Proposal]
    taken_invoices: set[int]
    taken_lines: set[int]

    @property
    def config(self) -> EngineConfig:
        return self.book.config

    def is_rejected(self, invoices: Iterable[int], lines: Iterable[int]) -> bool:
        return (
            pair_key(dict.fromkeys(invoices, 0), dict.fromkeys(lines, 0)) in self.book.data.rejected
        )

    def is_free(self, invoice_id: int, line_id: int) -> bool:
        return invoice_id not in self.taken_invoices and line_id not in self.taken_lines

    # --- Pairs and their rivals ---

    @cached_property
    def by_invoice(self) -> dict[int, list[_Pair]]:
        found: dict[int, list[_Pair]] = defaultdict(list)
        for pair in self.pairs:
            found[pair.invoice.id].append(pair)
        return found

    @cached_property
    def by_line(self) -> dict[int, list[_Pair]]:
        found: dict[int, list[_Pair]] = defaultdict(list)
        for pair in self.pairs:
            found[pair.transaction.id].append(pair)
        return found

    @cached_property
    def scores(self) -> dict[tuple[int, int], float]:
        return {
            (pair.invoice.id, pair.transaction.id): pair.score(self.config).total
            for pair in self.pairs
        }

    def total(self, pair: _Pair) -> float:
        return self.scores[pair.invoice.id, pair.transaction.id]

    @cached_property
    def plain_scores(self) -> dict[tuple[int, int], float]:
        """Without hints of the model."""
        return {
            (pair.invoice.id, pair.transaction.id): pair.score(self.config, hints=False).total
            for pair in self.pairs
        }

    def plain(self, pair: _Pair) -> float:
        return self.plain_scores[pair.invoice.id, pair.transaction.id]

    def rivals(self, pair: _Pair) -> list[_Pair]:
        """Other payments for the invoice and other invoices for the payment, best first."""
        others = [
            other
            for other in (*self.by_invoice[pair.invoice.id], *self.by_line[pair.transaction.id])
            if other is not pair
        ]
        return sorted(others, key=lambda other: (-self.total(other), _ids(other)))

    def contradicted(self, pair: _Pair) -> bool:
        """The payment names other invoices, or another supplier, and not this invoice."""
        named = self.book.named.get(pair.transaction.id, frozenset())
        if named and pair.invoice.id not in named:
            return True
        return (
            pair.identifier == 0
            and self.book.other_supplier(pair.invoice, pair.transaction) is not None
        )

    def doubts(self, pair: _Pair) -> list[str]:
        """Why a pair that passes the gates is still not certain enough to be automatic."""
        found = []
        rivals = self.rivals(pair)
        # Judged with and without hints, so that a hint can never make a pair certain.
        for scored in (self.total, self.plain):
            best_rival = min(rivals, key=lambda other: (-scored(other), _ids(other)), default=None)
            if best_rival is not None and not is_clear_lead(
                scored(pair), scored(best_rival), self.config
            ):
                found.append(_rival_text(pair, best_rival, scored(best_rival)))
                break
        book, invoice, line = self.book, pair.invoice, pair.transaction
        if invoice.id in book.crowded_invoices or line.id in book.crowded_lines:
            found.append(
                f"More than {MAX_CANDIDATES} payments or invoices fit about as well; not all "
                "were compared."
            )
        others = sorted(
            key
            for key in book.named.get(line.id, frozenset()) - {invoice.id}
            if book.invoices[key].number_norm != invoice.number_norm
        )
        if others:
            listed = ", ".join(book.invoices[key].number or f"#{key}" for key in others[:3])
            found.append(f"The payment also mentions invoice {listed}.")
        also = sorted(
            key for key in book.lines_naming(invoice.id) - {line.id} if key in book.debit_index
        )
        if also:
            other = book.transactions[also[0]]
            found.append(
                f"Another open payment ({other.txn_date}, {minor_to_text(other.amount_minor)}) "
                f"also mentions invoice {invoice.number}."
            )
        twins = [
            other
            for other in book.same_number.get(invoice.number_norm or "", ())
            if other.id != invoice.id
        ]
        if twins:
            strangers = [other for other in twins if not _same_supplier(invoice, other)]
            found.append(
                f"Another invoice in this batch has the same number {invoice.number}"
                + (
                    f', from "{strangers[0].supplier}".'
                    if strangers
                    else " (possibly a duplicate)."
                )
            )
        longer = book.longer_supplier(invoice, line)
        if longer:
            found.append(f'The description names "{longer}", a longer name than the supplier\'s.')
        other_name = book.other_supplier(invoice, line)
        if other_name:
            found.append(f'The description names another supplier, "{other_name}".')
        elif (
            pair.similarity < self.config.supplier_similarity_min
            and book.descriptions[line.id].names
        ):
            # A number alone may belong to another company's invoice.
            if invoice.supplier_norm:
                found.append(
                    f'The description names "{counterparty_name(line.description)}", '
                    f'which does not clearly match the supplier "{invoice.supplier}".'
                )
            else:
                found.append("The invoice has no supplier name to compare with the description.")
        return found

    # --- Proposals ---

    def propose_pair(self, pair: _Pair, *, automatic: bool) -> None:
        receipts = self.book.receipts_for(pair.invoice, [pair.transaction])
        has_receipt = any(self.book.receipts[key].is_checked for key in receipts)
        score = pair.score(self.config, receipt=has_receipt)
        owed = pair.owed or 0
        allocated = min(owed, pair.paid)
        plain = pair.score(self.config, receipt=has_receipt, hints=False)
        checks = (*pair.gates(self.config), *self.conditions(pair, plain.total, score.total))
        ambiguous: tuple[Candidate, ...] = ()
        close = [
            other
            for other in self.rivals(pair)
            if not is_clear_lead(self.total(pair), self.total(other), self.config)
        ]
        if close:
            ambiguous = tuple(self.candidate(each) for each in [pair, *close][:3])
        all_passed = all(check.passed for check in checks if check.is_gate)
        status = MatchStatus.AUTO_MATCHED if automatic else MatchStatus.SUGGESTED
        if automatic and not (all_passed and all(check.passed for check in checks)):
            status = MatchStatus.SUGGESTED  # Receipts changed the score; never by accident.
        invoices = {pair.invoice.id: allocated}
        lines = {pair.transaction.id: allocated}
        self.add(Proposal(
            MatchType.ONE_TO_ONE, status, pair_key(invoices, lines), invoices, lines,
            tuple(receipts), checks, all_passed, score, ambiguous,
        ))  # fmt: skip

    def conditions(self, pair: _Pair, plain: float, hinted: float) -> tuple[RuleCheck, ...]:
        """`plain` is the score without hints of the model, which alone counts for SCORE."""
        config, book = self.config, self.book
        doubts = self.doubts(pair)
        checked = pair.invoice.is_checked and pair.transaction.is_checked
        unchecked = [
            name
            for name, fact in (("invoice", pair.invoice), ("bank document", pair.transaction))
            if not fact.is_checked
        ]
        missing = book.missing_from_statement(pair.transaction)
        return (
            _condition(
                SCORE,
                plain >= config.auto_match_min_score,
                f"Score {score_text(plain)} of 100"
                + (f" ({score_text(hinted)} with the model's reading)" if hinted != plain else "")
                + f"; {score_text(config.auto_match_min_score)} is needed for an automatic match.",
            ),
            _condition(
                UNAMBIGUOUS,
                not doubts,
                " ".join(doubts) or "No other invoice or payment fits about as well.",
            ),
            _condition(
                DOCUMENTS_CHECKED,
                checked,
                "Both documents were read without problems."
                if checked
                else f"Still to be reviewed: the {' and the '.join(unchecked)}.",
            ),
            _condition(ONE_TO_ONE, True, "One payment for one invoice."),
            _condition(ON_BANK_STATEMENT, not missing, self.statement_text(pair.transaction)),
        )

    def statement_text(self, line: TransactionFact) -> str:
        if line.source_type == STATEMENT:
            return "The payment is in the bank statement."
        if self.book.missing_from_statement(line):
            return "This listing line is missing from the bank statement for its date."
        if line.id in self.book.twins.values():
            return "The bank statement shows the same payment."
        return "No bank statement covers this date."

    def candidate(self, pair: _Pair) -> Candidate:
        return Candidate(
            pair.transaction.id, pair.invoice.id, pair.gates(self.config), pair.score(self.config)
        )

    def add(self, proposal: Proposal) -> None:
        self.proposals.append(proposal)
        self.taken_invoices.update(proposal.invoices)
        self.taken_lines.update(proposal.transactions)
        self.book.receipts_used.update(proposal.receipt_ids)

    def is_automatic(self, pair: _Pair) -> bool:
        config = self.config
        return (
            pair.passes(config)
            and self.plain(pair) >= config.auto_match_min_score
            and pair.invoice.is_checked
            and pair.transaction.is_checked
            and not self.book.missing_from_statement(pair.transaction)
            and not self.doubts(pair)
        )

    def ranked(self) -> list[_Pair]:
        return sorted(self.pairs, key=lambda pair: (-self.total(pair), _ids(pair)))

    def run(self) -> None:
        ranked = self.ranked()
        # Decided before anything is assigned, so that taking one pair never makes another certain.
        automatic = [pair for pair in ranked if self.is_automatic(pair)]
        for pair in automatic:
            if self.is_free(pair.invoice.id, pair.transaction.id):
                self.propose_pair(pair, automatic=True)
        for pair in ranked:
            if (
                self.is_free(pair.invoice.id, pair.transaction.id)
                and pair.passes(self.config)
                and not self.contradicted(pair)
            ):
                self.propose_pair(pair, automatic=False)
        self.one_payment_several_invoices()
        self.several_payments_one_invoice()
        for pair in ranked:
            if not self.is_free(pair.invoice.id, pair.transaction.id) or self.contradicted(pair):
                continue
            names_it = pair.identifier > 0
            if names_it or self.total(pair) >= SUGGEST_MIN_SCORE:
                self.propose_pair(pair, automatic=False)

    # --- Combinations ---

    def one_payment_several_invoices(self) -> None:
        book = self.book
        cache: dict[tuple[int, ...], _Sums] = {}
        for line in book.debits:
            if line.id in self.taken_lines:
                continue
            left = book.left(line)
            named = sorted(
                key
                for key in book.named.get(line.id, frozenset())
                if self.usable(book.invoices[key], line)
            )
            if len(named) >= 2:  # noqa: PLR2004
                owed = sum(book.owed(book.invoices[key]) or 0 for key in named)
                close = abs(owed - left) * 20 <= owed  # Within 5 %, as the amount score.
                if close and not self.is_rejected(named, [line.id]):
                    self.propose_group(named, [line.id], MatchType.ONE_TO_MANY)
                    continue
            eligible = self.supplier_invoices(line)
            if len(eligible) < 2:  # noqa: PLR2004
                continue
            key = tuple(invoice.id for invoice in eligible)
            if key not in cache:
                cache[key] = _Sums([(invoice.id, book.owed(invoice) or 0) for invoice in eligible])
            tolerance = self.config.amount_tolerance_minor
            solutions = [
                combo
                for combo in cache[key].between(left - tolerance, left + tolerance)
                if set(named) <= set(combo) and not self.is_rejected(combo, [line.id])
            ]
            if len(solutions) > 1:
                solutions = [combo for combo in solutions if set(combo) == set(named)]
            if len(solutions) == 1:
                self.propose_group(list(solutions[0]), [line.id], MatchType.ONE_TO_MANY)

    def usable(self, invoice: InvoiceFact, line: TransactionFact) -> bool:
        return (
            invoice.id not in self.taken_invoices
            and invoice.currency == line.currency
            and (self.book.owed(invoice) or 0) > 0
            and not (self.book.data.rejected and self.is_rejected([invoice.id], [line.id]))
        )

    @cached_property
    def _open_by_supplier(self) -> dict[str, tuple[list[int], list[InvoiceFact]]]:
        """Open invoices with a date, by supplier, in order of date."""
        found: dict[str, list[tuple[int, int, InvoiceFact]]] = defaultdict(list)
        for invoice in self.book.open_invoices:
            if invoice.supplier_norm and invoice.invoice_date:
                found[invoice.supplier_norm].append(
                    (_ordinal(invoice.invoice_date), invoice.id, invoice)
                )
        return {
            supplier: ([day for day, _, _ in sorted(items)], [i for _, _, i in sorted(items)])
            for supplier, items in found.items()
        }

    def supplier_invoices(self, line: TransactionFact) -> list[InvoiceFact]:
        """Open invoices of the supplier that the payment names, inside the date window."""
        book, config = self.book, self.config
        minimum = config.supplier_similarity_min
        if line.hint is not None and line.hint.counterparty:
            possible = [
                invoice
                for invoice in book.open_invoices
                if invoice.invoice_date
                and max(book.similarity(invoice, line), book.hint_similarity(invoice, line))
                >= max(minimum, 1e-9)
            ]
        else:
            # Paid at most so many days after the invoice, or before it.
            paid_on = _ordinal(line.txn_date)
            first = paid_on - config.payment_window_days_after
            last = paid_on + config.payment_window_days_before
            possible = []
            for supplier, value in book.similarities.get(line.id, {}).items():
                if value < minimum or value <= 0 or supplier not in self._open_by_supplier:
                    continue
                dates, invoices = self._open_by_supplier[supplier]
                possible += invoices[bisect_left(dates, first) : bisect_right(dates, last)]
        result = []
        for invoice in sorted(possible, key=lambda item: item.id):
            days = _ordinal(line.txn_date) - _ordinal(invoice.invoice_date or line.txn_date)
            if invoice.invoice_date and in_window(days, config) and self.usable(invoice, line):
                result.append(invoice)
        return result

    def several_payments_one_invoice(self) -> None:
        book = self.book
        naming: dict[int, list[TransactionFact]] = defaultdict(list)
        for line in book.debits:
            named = book.named.get(line.id, frozenset())
            if len(named) == 1 and line.id not in self.taken_lines:
                naming[next(iter(named))].append(line)
        for invoice_id, lines in sorted(naming.items()):
            invoice = book.invoices[invoice_id]
            owed = book.owed(invoice)
            if invoice_id in self.taken_invoices or owed is None or owed <= 0:
                continue
            chosen: list[int] = []
            paid = 0
            for line in sorted(lines, key=lambda item: (item.txn_date, item.id)):
                left = book.left(line)
                if (
                    self.usable(invoice, line)
                    and paid + left <= owed + self.config.amount_tolerance_minor
                ):
                    chosen.append(line.id)
                    paid += left
            if len(chosen) >= 2 and not self.is_rejected([invoice_id], chosen):  # noqa: PLR2004
                self.propose_group([invoice_id], chosen, MatchType.MANY_TO_ONE)

    def propose_group(
        self, invoice_ids: Sequence[int], line_ids: Sequence[int], kind: MatchType
    ) -> None:
        book = self.book
        invoices = [book.invoices[key] for key in sorted(invoice_ids)]
        lines = [book.transactions[key] for key in sorted(line_ids)]
        owed = [(invoice.id, book.owed(invoice) or 0) for invoice in invoices]
        left = [(line.id, book.left(line)) for line in lines]
        allocation = allocate(owed, left)
        if allocation is None:
            return
        pairs = [book.pair(invoice, line) for invoice in invoices for line in lines]
        receipts = sorted(
            {key for invoice in invoices for key in book.receipts_for(invoice, lines)}
        )
        checks, score = group_checks(
            pairs, sum(minor for _, minor in owed), sum(minor for _, minor in left),
            any(book.receipts[key].is_checked for key in receipts), self.config,
        )  # fmt: skip
        several = "invoices" if kind is MatchType.ONE_TO_MANY else "payments"
        conditions = (
            _condition(
                SCORE,
                score.total >= self.config.auto_match_min_score,
                f"Score {score_text(score.total)} of 100.",
            ),
            _condition(
                ONE_TO_ONE,
                False,
                f"One {'payment' if several == 'invoices' else 'invoice'} with several {several}: "
                "a person has to confirm it.",
            ),
        )
        all_passed = all(check.passed for check in checks)
        self.add(Proposal(
            kind, MatchStatus.SUGGESTED, pair_key(*allocation), allocation[0], allocation[1],
            tuple(receipts), (*checks, *conditions), all_passed, score,
        ))  # fmt: skip


def _ids(pair: _Pair) -> tuple[int, int]:
    return pair.invoice.id, pair.transaction.id


def _same_supplier(invoice: InvoiceFact, other: InvoiceFact) -> bool:
    if not invoice.supplier_norm or not other.supplier_norm:
        return True
    return fuzz.ratio(invoice.supplier_norm, other.supplier_norm) >= SAME_SUPPLIER


def _rival_text(pair: _Pair, rival: _Pair, rival_score: float) -> str:
    if rival.invoice.id == pair.invoice.id:
        line = rival.transaction
        what = f"Another payment ({line.txn_date}, {minor_to_text(line.amount_minor)})"
    elif rival.invoice.number_norm and rival.invoice.number_norm == pair.invoice.number_norm:
        what = "Another invoice with the same number"
    else:
        what = f"Invoice {rival.invoice.number or 'without a number'}"
    return f"{what} fits about as well (score {rival_score:.0f})."


class _Sums:
    """Sums of 2 to 5 of these invoices, the first 10,000 combinations in a fixed order."""

    def __init__(self, owed: Sequence[tuple[int, int]]) -> None:
        self.ids = np.array([key for key, _ in owed], dtype=np.int64)
        amounts = np.array([minor for _, minor in owed], dtype=np.int64)
        self.parts: list[tuple[npt.NDArray[np.int64], npt.NDArray[np.int64]]] = []
        budget = MAX_COMBINATIONS
        for size in range(2, MAX_COMBINATION_SIZE + 1):
            count = min(comb(len(owed), size), budget)
            if count <= 0:
                break
            flat = chain.from_iterable(islice(combinations(range(len(owed)), size), count))
            members = np.fromiter(flat, dtype=np.int64, count=count * size).reshape(count, size)
            self.parts.append((members, amounts[members].sum(axis=1)))
            budget -= count

    def between(self, low: int, high: int) -> list[tuple[int, ...]]:
        found = []
        for members, sums in self.parts:
            for row in np.flatnonzero((sums >= low) & (sums <= high)):
                found.append(tuple(int(key) for key in self.ids[members[row]]))
        return found


def allocate(
    invoices: Sequence[tuple[int, int]], lines: Sequence[tuple[int, int]]
) -> tuple[dict[int, int], dict[int, int]] | None:
    """How much of each payment goes to each invoice, in order, never more than is left on
    either side. None when a member would get nothing.
    """
    total = min(sum(minor for _, minor in invoices), sum(minor for _, minor in lines))
    sides = []
    for members in (invoices, lines):
        left = total
        shares = {}
        for key, minor in members:
            share = min(minor, left)
            if share <= 0:
                return None
            shares[key] = share
            left -= share
        sides.append(shares)
    return sides[0], sides[1]


def group_checks(
    pairs: Sequence[_Pair], owed: int, paid: int, has_receipt: bool, config: EngineConfig
) -> tuple[tuple[RuleCheck, ...], ScoreBreakdown]:
    invoices = list({pair.invoice.id: pair.invoice for pair in pairs}.values())
    lines = list({pair.transaction.id: pair.transaction for pair in pairs}.values())
    several = len(invoices) > 1
    checks = (
        _currency_check(invoices, lines),
        _amount_check(
            owed if all(i.total_minor is not None for i in invoices) else None,
            paid,
            config,
            several=several,
        ),
        _date_check(pairs, config),
        _identity_check(pairs, config),
    )
    score = total_points(
        amount_score(owed, paid),
        min(pair.identifier for pair in pairs),
        min(max(pair.similarity, min(pair.hint_similarity, HINT_SIMILARITY_CAP)) for pair in pairs),
        min(date_score(pair.days, config) for pair in pairs),
        has_receipt,
    )
    return checks, score


# --- The interface ---


def plan_matches(data: MatchingInput, config: EngineConfig) -> MatchingPlan:
    book = _Book(data, config)
    pairs = [
        pair
        for pair in book.candidate_pairs(book.open_invoices)
        if not _is_rejected_pair(data.rejected, pair)
    ]
    planner = _Planner(book, pairs, [], set(), set())
    planner.run()
    return MatchingPlan(tuple(planner.proposals), dict(book.twins), counterparties(book))


def _is_rejected_pair(rejected: frozenset[str], pair: _Pair) -> bool:
    return pair_key({pair.invoice.id: 0}, {pair.transaction.id: 0}) in rejected


def counterparties(book: _Book) -> dict[int, str]:
    result = {}
    minimum = book.config.supplier_similarity_min
    for line in sorted(book.data.transactions, key=lambda item: item.id):
        found = book.similarities.get(line.id, {})
        best = sorted(found.items(), key=lambda item: (-item[1], item[0]))
        if best and best[0][1] >= minimum and best[0][1] > 0:
            invoice = book._suppliers[best[0][0]][0]
            result[line.id] = invoice.supplier or best[0][0]
            continue
        name = counterparty_name(line.description)
        if name:
            result[line.id] = name
    return result


def rank_candidates(
    data: MatchingInput, config: EngineConfig, invoice_id: int
) -> tuple[Candidate, ...]:
    # Only this invoice is compared, which saves comparing every supplier with every payment.
    invoice = next((item for item in data.invoices if item.id == invoice_id), None)
    if invoice is None:
        raise ValueError(f"Invoice {invoice_id} is not in this batch")
    book = _Book(replace(data, invoices=(invoice,)), config)
    owed = book.owed(invoice)
    if owed is not None and owed <= 0:
        return ()
    pairs = book.candidate_pairs([invoice], every=True)
    ranked = sorted(pairs, key=lambda pair: (-pair.score(config).total, pair.transaction.id))
    return tuple(
        Candidate(pair.transaction.id, invoice_id, pair.gates(config), pair.score(config))
        for pair in ranked
    )


def transactions_to_ask(data: MatchingInput, config: EngineConfig) -> tuple[int, ...]:
    book = _Book(data, config)
    minimum = config.supplier_similarity_min
    return tuple(
        line.id
        for line in book.debits
        if line.hint is None
        and not book.named.get(line.id)
        and not any(value >= minimum for value in book.similarities.get(line.id, {}).values())
        and not is_bank_charge(line.description)
    )


def check_selection(
    data: MatchingInput,
    config: EngineConfig,
    invoice_ids: Sequence[int],
    transaction_ids: Sequence[int],
    receipt_ids: Sequence[int],
) -> tuple[tuple[RuleCheck, ...], ScoreBreakdown]:
    if not invoice_ids or not transaction_ids:
        raise ValueError("A match needs at least one invoice and one payment")
    chosen = set(invoice_ids)
    _require_known("Invoice", chosen, {invoice.id for invoice in data.invoices})
    _require_known("Transaction", set(transaction_ids), {line.id for line in data.transactions})
    _require_known("Receipt", set(receipt_ids), {receipt.id for receipt in data.receipts})
    book = _Book(replace(data, invoices=tuple(i for i in data.invoices if i.id in chosen)), config)
    invoices = [book.invoices[key] for key in sorted(chosen)]
    lines = [book.transactions[key] for key in sorted(set(transaction_ids))]
    pairs = [book.pair(invoice, line) for invoice in invoices for line in lines]
    owed = sum(book.owed(invoice) or 0 for invoice in invoices)
    paid = sum(book.left(line) for line in lines)
    has_receipt = any(book.receipts[key].is_checked for key in receipt_ids)
    return group_checks(pairs, owed, paid, has_receipt, config)


def _require_known(kind: str, wanted: set[int], known: set[int]) -> None:
    unknown = sorted(wanted - known)
    if unknown:
        listed = ", ".join(str(key) for key in unknown)
        verb = "is" if len(unknown) == 1 else "are"
        raise ValueError(f"{kind} {listed} {verb} not in this batch")
