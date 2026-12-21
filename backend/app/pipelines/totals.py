"""Whether the document itself says that an amount is its total.

An amount counts as confirmed when it stands at a label such as "Total" or "Amount due", or when a
printed subtotal, the tax and other printed amounts add up to it. Anything else is for a person.
"""

from collections.abc import Sequence
from functools import cached_property
from itertools import combinations

from app.pipelines import labels
from app.pipelines.grounding import AmountSpot, SearchableText
from app.pipelines.labels import AmountKind
from app.pipelines.normalise import CURRENCIES

_MAX_PARTS = 6
_LINES_ABOVE = 3
_TOTALS = frozenset({AmountKind.TOTAL, AmountKind.DUE})


def is_explained(difference: int, parts: Sequence[int]) -> bool:
    """Whether shipping, discounts and the like account for the difference."""
    signed = [amount for each in parts[:_MAX_PARTS] for amount in (each, -each)]
    return difference == 0 or any(
        difference == sum(chosen)
        for size in range(1, min(len(parts), 3) + 1)
        for chosen in combinations(signed, size)
    )


class PrintedTotals:
    """The amounts of an invoice or receipt with what their labels call them."""

    def __init__(self, text: SearchableText, item_lines: frozenset[int]) -> None:
        self._text = text
        self._item_lines = item_lines
        has_cents = any(amount.has_decimals for amount in text.amounts)
        self._amounts = [amount for amount in text.amounts if amount.has_decimals or not has_cents]
        self._by_line: dict[int, list[AmountSpot]] = {}
        for amount in self._amounts:
            self._by_line.setdefault(amount.spot.line, []).append(amount)

    @cached_property
    def labelled(self) -> list[tuple[AmountKind, AmountSpot]]:
        """Amounts whose label says what they are, without those of line items."""
        return [
            (kind, amount)
            for amount in self._amounts
            if amount.spot.line not in self._item_lines and (kind := self._kind(amount))
        ]

    def minors(self, *kinds: AmountKind) -> list[int]:
        return [abs(amount.minor) for kind, amount in self.labelled if kind in kinds]

    # --- What an amount is called ---

    def _kind(self, amount: AmountSpot) -> AmountKind | None:
        label = self._text.labels(amount.spot)
        above = self._heading_kind(amount)
        row_label = label.left or self._row_label(amount)
        if not row_label:
            return above
        kind = self._named(row_label)
        if self._is_followed(amount) or (not label.left and kind in _TOTALS and above):
            # A row of figures: "Total   1,000.00   80.00   1,080.00". The columns say more.
            return above if kind in _TOTALS else None
        if kind is None and labels.amount_kind(row_label) is None and above is AmountKind.DUE:
            return above
        return kind

    @staticmethod
    def _named(label: str) -> AmountKind | None:
        kind = labels.amount_kind(label)
        return None if kind in _TOTALS and not labels.names_a_total(label) else kind

    def _heading_kind(self, amount: AmountSpot) -> AmountKind | None:
        """From the heading of the column, unless it is one of a list of items."""
        above = self._text.labels(amount.spot).above
        lines = self._text.lines
        line = amount.spot.line
        heading = next(
            (
                index
                for index in range(line - 1, max(-1, line - 1 - _LINES_ABOVE), -1)
                if above in lines[index].text
            ),
            None,
        )
        if not above or heading is None or heading in self._by_line:
            return None
        return None if labels.ITEM_HEADING.search(lines[heading].text) else self._named(above)

    def _row_label(self, amount: AmountSpot) -> str:
        """The label at the start of a row of figures."""
        before = [
            other
            for other in self._by_line[amount.spot.line]
            if other.spot.start < amount.spot.start
        ]
        return self._text.labels(before[0].spot).left if before else ""

    def _is_followed(self, amount: AmountSpot) -> bool:
        """Whether another figure stands right after it, as in a row of several columns.

        The same total in another currency does not count.
        """
        row = self._by_line[amount.spot.line]
        index = row.index(amount)
        if index + 1 == len(row) or row[index + 1].minor == amount.minor:
            return False
        following = row[index + 1].spot
        between = self._text.lines[amount.spot.line].text[amount.spot.end : following.start]
        words = between.split()
        return not self._text.labels(following).left and not any(
            word.upper() in CURRENCIES for word in words
        )

    # --- Confirming a total ---

    def confirms(self, read: int, *, is_receipt: bool) -> bool:
        wanted = {AmountKind.TOTAL, AmountKind.PAID} if is_receipt else _TOTALS
        places = [
            amount
            for amount in self._text.amounts
            if abs(amount.minor) == read and self._says_total(amount, wanted, is_receipt)
        ]
        if places:
            return not self._goes_on(read, max(amount.spot.line for amount in places))
        return self._is_sum(read) or (not is_receipt and self._is_without_earlier(read))

    # --- Balances of earlier invoices ---

    @cached_property
    def _earlier(self) -> set[int]:
        """What was still open before this invoice. Empty when it has been paid."""
        previous = self.minors(AmountKind.PREVIOUS)
        paid = self.minors(AmountKind.PAID)
        if 0 in previous or sum(set(paid)) in previous or set(previous) & set(paid):
            return set()
        rest = {minor - payment for minor in previous for payment in {sum(set(paid)), *paid}}
        return {minor for minor in {*previous, sum(set(previous)), *rest} if minor > 0}

    def _is_without_earlier(self, read: int) -> bool:
        """Whether a printed total is this amount together with an earlier balance."""
        totals = self.minors(*_TOTALS)
        return any(read + earlier in totals for earlier in self._earlier)

    def earlier_balance_in(self, read: int) -> int | None:
        """An unpaid earlier balance that the total may contain, as nothing shows otherwise."""
        is_own = read in self.minors(AmountKind.CURRENT) or self.adds_up(read)
        if not self._earlier or is_own or self._is_without_earlier(read):
            return None
        return min(self._earlier)

    def _says_total(
        self, amount: AmountSpot, wanted: frozenset[AmountKind] | set[AmountKind], is_receipt: bool
    ) -> bool:
        label = self._text.labels(amount.spot)
        if amount in self._by_line.get(amount.spot.line, ()):
            kind = self._kind(amount)
        else:
            # Written without cents although others have them.
            kind = self._named(label.left)
        if is_receipt and kind is AmountKind.TOTAL and labels.OF_INVOICE.search(label.nearest):
            return False  # What was billed may be more than what was paid.
        plain = is_receipt and labels.PLAIN_AMOUNT.search(label.left) is not None
        return kind in wanted or plain

    def _goes_on(self, read: int, line: int) -> bool:
        """Whether tax, shipping or a tip is still added below, and nothing calls that a total."""
        parts = self.minors(AmountKind.TAX, AmountKind.ADJUSTMENT)
        return any(
            abs(amount.minor) > read and is_explained(abs(amount.minor) - read, parts)
            for amount in self._amounts
            if amount.spot.line > line and self._kind(amount) is None
        )

    def _is_sum(self, read: int) -> bool:
        """Whether it is the only printed amount that a subtotal and the tax add up to."""
        if not self.adds_up(read):
            return False
        return not any(
            abs(amount.minor) != read and self.adds_up(abs(amount.minor))
            for amount in self._amounts
            if amount.spot.line not in self._item_lines and self._kind(amount) is None
        )

    def adds_up(self, total: int) -> bool:
        taxes = self.minors(AmountKind.TAX)[:_MAX_PARTS]
        others = self.minors(AmountKind.ADJUSTMENT)
        sums = {
            sum(chosen) for size in range(1, len(taxes) + 1) for chosen in combinations(taxes, size)
        } or {0}
        return any(
            total != subtotal and is_explained(total - subtotal - tax, others)
            for subtotal in set(self.minors(AmountKind.SUBTOTAL))
            for tax in sums
        )

    def includes_tax(self, total: int, tax: int) -> bool:
        """Whether the document says that the tax is a part of this total."""
        says_so = any(labels.TAX_INCLUDED.search(line.text) for line in self._text.lines)
        return says_so and not any(abs(each.minor) == total + tax for each in self._amounts)

    # --- Other totals in the same document ---

    def contradicting(
        self, read: int, last_line: int, subtotal: int | None, *, is_receipt: bool
    ) -> list[int]:
        """Other amounts that are called a total or amount due, and are not explained."""
        wanted = _TOTALS | {AmountKind.PAID if is_receipt else AmountKind.CURRENT}
        rates = self._parts_by_rate(read)
        return sorted(
            {
                abs(amount.minor)
                for kind, amount in self.labelled
                if kind in wanted
                and amount not in rates
                and abs(amount.minor) != read
                and not self._agrees(kind, amount, read, last_line, subtotal)
            }
        )

    def _parts_by_rate(self, read: int) -> list[AmountSpot]:
        """The sums for each tax rate, in a column called "Total", if they add up to the total."""
        parts = [
            amount
            for kind, amount in self.labelled
            if kind is AmountKind.TOTAL
            and abs(amount.minor) != read
            and not self._text.labels(amount.spot).left
            and not self._row_label(amount)
        ]
        return parts if sum(abs(amount.minor) for amount in parts) == read else []

    def _agrees(
        self, kind: AmountKind, other: AmountSpot, read: int, last_line: int, subtotal: int | None
    ) -> bool:
        """Whether another total agrees with the one that was read: before tax, shipping or a
        discount when it stands above it, or what is left to pay when it stands below.
        """
        minor = abs(other.minor)
        if minor - read in self._earlier:
            return True
        if kind is AmountKind.DUE:
            paid = self.minors(AmountKind.PAID)
            if paid:
                return minor in {read - payment for payment in {sum(set(paid)), *paid}}
        if other.spot.line >= last_line:
            return False
        difference = read - minor
        is_net = minor == subtotal and difference > 0
        return is_net or is_explained(
            difference, self.minors(AmountKind.TAX) + self.minors(AmountKind.ADJUSTMENT)
        )
