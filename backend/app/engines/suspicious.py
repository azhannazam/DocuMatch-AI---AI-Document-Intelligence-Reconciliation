"""Transparent rules for payments that a person should look at (specification 9.8).

They are heuristics for review, not fraud detection.
"""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from functools import cached_property
from statistics import median

from rapidfuzz import fuzz, process, utils

from app.engines.similarity import (
    is_bank_charge,
    name_similarity,
    names_any,
    naming,
    only_charge_words,
)
from app.engines.types import (
    EngineConfig,
    ExceptionType,
    Finding,
    GroupFact,
    InvoiceFact,
    MatchStatus,
    Severity,
    SubjectType,
    TransactionFact,
    ValidationInput,
)
from app.pipelines.normalise import minor_to_text, party_name

_ROUND = 100_000
_MIN_INVOICES = 5
# Modified z-score: 0.6745 * deviation / MAD > 3.5, in whole numbers.
_Z_FACTOR, _Z_LIMIT = 6745, 35_000
# The spread is taken as at least 2 % of the typical amount, so that a cent is no outlier.
_MIN_SPREAD_PERCENT = 2
_KNOWN_SUPPLIER = 70.0


@dataclass
class Ledger:
    """Who is allocated what, from the stored groups."""

    data: ValidationInput
    config: EngineConfig

    @cached_property
    def invoices(self) -> dict[int, InvoiceFact]:
        return {invoice.id: invoice for invoice in self.data.invoices}

    @cached_property
    def transactions(self) -> dict[int, TransactionFact]:
        return {line.id: line for line in self.data.transactions}

    @cached_property
    def groups_of_line(self) -> dict[int, list[GroupFact]]:
        found: dict[int, list[GroupFact]] = defaultdict(list)
        for group in self.data.groups:
            for key in group.transactions:
                found[key].append(group)
        return found

    @cached_property
    def groups_of_invoice(self) -> dict[int, list[GroupFact]]:
        found: dict[int, list[GroupFact]] = defaultdict(list)
        for group in self.data.groups:
            for key in group.invoices:
                found[key].append(group)
        return found

    @cached_property
    def payments(self) -> list[TransactionFact]:
        """Debits that stand for a payment: twins that are left out are never subjects."""
        return sorted(
            (
                line
                for line in self.data.transactions
                if line.direction == "DEBIT" and line.id not in self.data.twins
            ),
            key=lambda line: (line.txn_date, line.id),
        )

    def is_charge(self, line: TransactionFact) -> bool:
        """A charge of the bank, unless it names a supplier of the batch or a counterparty that
        the rules found ("DD KPMG FEE" with an invoice of KPMG).
        """
        if not is_bank_charge(line.description):
            return False
        names = set(self._supplier_names)
        found = self.data.counterparties.get(line.id)
        if found and party_name(found) and not only_charge_words(found):
            names.add(party_name(found) or "")
        return not names_any(line.description, names)

    @cached_property
    def _supplier_names(self) -> frozenset[str]:
        return frozenset(i.supplier_norm for i in self.data.invoices if i.supplier_norm)

    def counterparty(self, line: TransactionFact) -> str | None:
        found = self.data.counterparties.get(line.id)
        if found:
            return found
        return line.hint.counterparty if line.hint and line.hint.counterparty else None

    def paid(self, invoice: InvoiceFact, *, decided_only: bool = False) -> int:
        return sum(
            group.invoices[invoice.id]
            for group in self.groups_of_invoice.get(invoice.id, ())
            if not decided_only or group.status in _DECIDED
        )

    def is_paid(self, invoice: InvoiceFact) -> bool:
        """Paid in full by automatic or approved matches; a suggestion pays nothing yet."""
        if invoice.total_minor is None or invoice.total_minor <= 0:
            return False
        paid = self.paid(invoice, decided_only=True)
        return paid >= invoice.total_minor - self.config.amount_tolerance_minor

    @cached_property
    def named(self) -> dict[int, frozenset[int]]:
        return naming(self.data.invoices, self.payments)

    def matched_invoices(self, line: TransactionFact) -> set[int]:
        return {
            key
            for group in self.groups_of_line.get(line.id, ())
            if group.status in _DECIDED
            for key in group.invoices
        }

    def knows_supplier(self, name: str) -> bool:
        return name in self._known_names

    @cached_property
    def _known_names(self) -> frozenset[str]:
        """Counterparties that are close to a supplier of an invoice."""
        suppliers = sorted({invoice.supplier for invoice in self.data.invoices if invoice.supplier})
        names = sorted(
            {name for line in self.payments if (name := self.counterparty(line))}
            | {
                line.hint.counterparty
                for line in self.payments
                if line.hint and line.hint.counterparty
            }
        )
        if not suppliers or not names:
            return frozenset()
        # A fast first look in C; the exact measure only where it may find something.
        rough = process.cdist(
            names, suppliers, scorer=fuzz.token_set_ratio, processor=utils.default_process,
            score_cutoff=_KNOWN_SUPPLIER, workers=-1,
        )  # fmt: skip
        known = set()
        for row, column in zip(*rough.nonzero(), strict=True):
            name, supplier = names[int(row)], suppliers[int(column)]
            if name_similarity(name, supplier) >= _KNOWN_SUPPLIER:
                known.add(name)
        return frozenset(known)


_DECIDED = (MatchStatus.AUTO_MATCHED, MatchStatus.APPROVED)


def find_suspicious(ledger: Ledger) -> Iterator[Finding]:
    enabled = ledger.config.enabled_suspicious_rules
    checks = (
        ("SUS-1", _same_payment_twice),
        ("SUS-2", _paid_before_invoice),
        ("SUS-3", _round_amounts),
        ("SUS-4", _unknown_counterparties),
        ("SUS-5", _unusual_amounts),
        ("SUS-6", _invoice_paid_again),
        ("SUS-7", _more_than_invoiced),
    )
    for rule, check in checks:
        if rule in enabled:
            yield from check(ledger)


def _days(first: str, second: str) -> int:
    return abs((date.fromisoformat(first) - date.fromisoformat(second)).days)


def _same_payment_twice(ledger: Ledger) -> Iterator[Finding]:
    """SUS-1: the same amount to the same counterparty within a few days."""
    window = ledger.config.duplicate_payment_window_days
    groups: dict[tuple[str, str, int], list[TransactionFact]] = defaultdict(list)
    for line in ledger.payments:
        name = ledger.counterparty(line)
        key = party_name(name) if name and not ledger.is_charge(line) else None
        if key:
            groups[key, line.currency, line.amount_minor].append(line)
    for lines in groups.values():
        for index, line in enumerate(lines):
            for earlier in reversed(lines[:index]):
                if _days(line.txn_date, earlier.txn_date) > window:
                    break
                matched = ledger.matched_invoices(line), ledger.matched_invoices(earlier)
                if all(matched) and not matched[0] & matched[1]:
                    continue  # Each pays its own invoice.
                named = ledger.named.get(line.id), ledger.named.get(earlier.id)
                if named[0] and named[1] and not named[0] & named[1]:
                    continue  # Each names its own invoice.
                yield Finding(
                    ExceptionType.DUPLICATE_PAYMENT, "SUS-1", Severity.HIGH,
                    SubjectType.BANK_TRANSACTION, line.id,
                    f"SUS-1:{min(line.id, earlier.id)}:{max(line.id, earlier.id)}",
                    f"{minor_to_text(line.amount_minor)} was paid to {ledger.counterparty(line)} "
                    f"on {line.txn_date}, and the same amount on {earlier.txn_date}. It may have "
                    "been paid twice.",
                    {"transactions": [earlier.id, line.id], "amount_minor": line.amount_minor,
                     "dates": [earlier.txn_date, line.txn_date]},
                    SubjectType.BANK_TRANSACTION, earlier.id,
                )  # fmt: skip
                break


def _paid_before_invoice(ledger: Ledger) -> Iterator[Finding]:
    """SUS-2: the payment of a match is dated before the invoice."""
    for group in ledger.data.groups:
        for line_id in sorted(group.transactions):
            line = ledger.transactions[line_id]
            for invoice_id in sorted(group.invoices):
                invoice = ledger.invoices[invoice_id]
                if line.id in ledger.data.twins or not invoice.invoice_date:
                    continue
                if line.txn_date < invoice.invoice_date:
                    yield Finding(
                        ExceptionType.SUSPICIOUS_TRANSACTION, "SUS-2", Severity.MEDIUM,
                        SubjectType.BANK_TRANSACTION, line.id, f"SUS-2:{line.id}:{invoice.id}",
                        f"The payment of {line.txn_date} is dated before invoice "
                        f"{invoice.number or 'without a number'} of {invoice.invoice_date}.",
                        {"txn_date": line.txn_date, "invoice_date": invoice.invoice_date},
                        SubjectType.INVOICE, invoice.id,
                    )  # fmt: skip


def _round_amounts(ledger: Ledger) -> Iterator[Finding]:
    """SUS-3: a round amount of at least the threshold with no invoice."""
    threshold = ledger.config.round_amount_threshold_minor
    for line in ledger.payments:
        unmatched = line.id not in ledger.groups_of_line
        is_round = line.amount_minor % _ROUND == 0 and line.amount_minor >= threshold
        if unmatched and is_round and line.currency == ledger.data.currency:
            yield Finding(
                ExceptionType.SUSPICIOUS_TRANSACTION, "SUS-3", Severity.LOW,
                SubjectType.BANK_TRANSACTION, line.id, f"SUS-3:{line.id}",
                f"A round amount of {minor_to_text(line.amount_minor)} was paid on {line.txn_date} "
                "with no invoice.",
                {"amount_minor": line.amount_minor, "txn_date": line.txn_date},
            )  # fmt: skip


def _unknown_counterparties(ledger: Ledger) -> Iterator[Finding]:
    """SUS-4: a payment to somebody who is on no invoice of the batch."""
    if not any(invoice.supplier for invoice in ledger.data.invoices):
        return
    for line in ledger.payments:
        name = ledger.counterparty(line)
        if not name or ledger.is_charge(line) or line.id in ledger.groups_of_line:
            continue
        hint = line.hint.counterparty if line.hint else None
        if ledger.knows_supplier(name) or (hint and ledger.knows_supplier(hint)):
            continue
        yield Finding(
            ExceptionType.SUSPICIOUS_TRANSACTION, "SUS-4", Severity.MEDIUM,
            SubjectType.BANK_TRANSACTION, line.id, f"SUS-4:{line.id}",
            f"{minor_to_text(line.amount_minor)} was paid on {line.txn_date} to {name}, who is on "
            "no invoice in this batch.",
            {"amount_minor": line.amount_minor, "txn_date": line.txn_date,
             "description": line.description},
        )  # fmt: skip


def is_outlier(amount: int, others: list[int]) -> bool:
    """Modified z-score above 3.5 (Iglewicz and Hoaglin), with a smallest spread of 2 %."""
    doubled = sorted(2 * value for value in others)
    middle = round(median(doubled))
    spread = round(median(abs(value - middle) for value in doubled))
    spread = max(spread, middle * _MIN_SPREAD_PERCENT // 100, 1)
    return _Z_FACTOR * abs(2 * amount - middle) > _Z_LIMIT * spread


def _unusual_amounts(ledger: Ledger) -> Iterator[Finding]:
    """SUS-5: an invoice total far from the usual ones of its supplier."""
    by_supplier: dict[str, list[InvoiceFact]] = defaultdict(list)
    for invoice in ledger.data.invoices:
        # Credit notes are no usual amount of a supplier.
        if (
            invoice.supplier_norm
            and invoice.total_minor is not None
            and invoice.total_minor > 0
            and invoice.currency == ledger.data.currency
        ):
            by_supplier[invoice.supplier_norm].append(invoice)
    for invoices in by_supplier.values():
        if len(invoices) < _MIN_INVOICES:
            continue
        totals = [invoice.total_minor or 0 for invoice in invoices]
        typical = round(median(totals))
        for invoice in sorted(invoices, key=lambda item: item.id):
            if is_outlier(invoice.total_minor or 0, totals):
                yield Finding(
                    ExceptionType.SUSPICIOUS_TRANSACTION, "SUS-5", Severity.LOW,
                    SubjectType.INVOICE, invoice.id, f"SUS-5:{invoice.id}",
                    f"Invoice {invoice.number or 'without a number'} of {invoice.supplier} is for "
                    f"{minor_to_text(invoice.total_minor or 0)}, far from the usual "
                    f"{minor_to_text(typical)} of this supplier.",
                    {"total_minor": invoice.total_minor},
                )  # fmt: skip


def _invoice_paid_again(ledger: Ledger) -> Iterator[Finding]:
    """SUS-6: a further payment names an invoice that matches already pay in full."""
    for line in ledger.payments:
        if line.id in ledger.groups_of_line:
            continue
        for invoice_id in sorted(ledger.named.get(line.id, ())):
            invoice = ledger.invoices[invoice_id]
            if not ledger.is_paid(invoice):
                continue
            yield Finding(
                ExceptionType.DUPLICATE_PAYMENT, "SUS-6", Severity.HIGH,
                SubjectType.BANK_TRANSACTION, line.id, f"SUS-6:{line.id}:{invoice.id}",
                f"The payment of {minor_to_text(line.amount_minor)} on {line.txn_date} names "
                f"invoice {invoice.number}, which is already paid in full. It may have been paid "
                "twice.",
                {"amount_minor": line.amount_minor, "txn_date": line.txn_date,
                 "invoice_total_minor": invoice.total_minor},
                SubjectType.INVOICE, invoice.id,
            )  # fmt: skip


def _more_than_invoiced(ledger: Ledger) -> Iterator[Finding]:
    """SUS-7: a payment larger than the invoices of its match."""
    tolerance = ledger.config.amount_tolerance_minor
    for group in ledger.data.groups:
        if len(group.transactions) != 1:
            continue
        line = ledger.transactions[next(iter(group.transactions))]
        invoices = [ledger.invoices[key] for key in sorted(group.invoices)]
        if line.id in ledger.data.twins or any(i.total_minor is None for i in invoices):
            continue
        elsewhere = sum(
            other.transactions[line.id]
            for other in ledger.groups_of_line[line.id]
            if other.id != group.id and other.status in _DECIDED
        )
        total = sum(invoice.total_minor or 0 for invoice in invoices)
        if line.amount_minor - elsewhere > total + tolerance:
            yield Finding(
                ExceptionType.SUSPICIOUS_TRANSACTION, "SUS-7", Severity.MEDIUM,
                SubjectType.BANK_TRANSACTION, line.id, f"SUS-7:{line.id}:{invoices[0].id}",
                f"The payment of {minor_to_text(line.amount_minor - elsewhere)} is more than the "
                f"{minor_to_text(total)} invoiced.",
                {"paid_minor": line.amount_minor - elsewhere, "invoiced_minor": total},
                SubjectType.INVOICE, invoices[0].id,
            )  # fmt: skip
