"""Checks that a list of transactions agrees with its balances (specification 9.5.2 step 4)."""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import product

from app.pipelines.normalise import minor_to_text
from app.pipelines.types import TransactionRow

_DIRECTIONS = {
    **dict.fromkeys(("DR", "D", "DEBIT", "WITHDRAWAL", "PAYMENT", "OUT"), "DEBIT"),
    **dict.fromkeys(("CR", "C", "CREDIT", "DEPOSIT", "RECEIPT", "IN"), "CREDIT"),
}


def direction_of(marker: str) -> str | None:
    """Dr. -> DEBIT. None when the word is not known."""
    return _DIRECTIONS.get(marker.strip(". ").upper())


@dataclass(frozen=True, slots=True)
class SummaryRow:
    """A line that reads like a balance or total, but has a date and an amount like a payment."""

    label: str
    # Where it stands: the number of transactions before it.
    index: int
    kind: str
    amount: int
    balance: int | None


@dataclass(frozen=True, slots=True)
class _Check:
    compared: int
    broken: tuple[TransactionRow, ...]


def signed(row: TransactionRow) -> int:
    return row.amount_minor if row.direction == "CREDIT" else -row.amount_minor


def balance_issues(
    rows: Sequence[TransactionRow], opening: int | None = None, closing: int | None = None
) -> list[str]:
    """What does not add up, in words. Rows may be listed oldest or newest first."""
    issues = []
    forward, backward = _follow(rows, opening), _follow(rows[::-1], opening)
    check = backward if len(backward.broken) < len(forward.broken) else forward
    if check.broken:
        first = min(check.broken, key=lambda row: row.line_no)
        issues.append(
            f"The balance does not follow from the transactions in {len(check.broken)} of "
            f"{check.compared} places, first at row {first.line_no} ({first.txn_date}). "
            "A row may be missing or misread."
        )
    if opening is not None and closing is not None:
        total = sum(signed(row) for row in rows)
        if opening + total != closing:
            issues.append(
                f"The opening balance {minor_to_text(opening)} and the transactions "
                f"({minor_to_text(total)}) do not give the closing balance "
                f"{minor_to_text(closing)}."
            )
    return issues


def _follow(rows: Sequence[TransactionRow], opening: int | None) -> _Check:
    """Some banks print a balance only once a day, so amounts add up until the next one."""
    previous = opening
    since = 0
    compared = 0
    broken = []
    for row in rows:
        since += signed(row)
        if row.balance_minor is None:
            continue
        if previous is not None:
            compared += 1
            if previous + since != row.balance_minor:
                broken.append(row)
        previous, since = row.balance_minor, 0
    return _Check(compared, tuple(broken))


def directions_from_balances(
    amounts: Sequence[int], balances: Sequence[int | None], opening: int | None
) -> list[str | None]:
    """Whether each amount raised or lowered the balance; None where that cannot be told."""
    forward = _directions(amounts, balances, opening)
    backward = _directions(amounts[::-1], balances[::-1], opening)[::-1]
    known = [sum(item is not None for item in each) for each in (forward, backward)]
    if known[0] == known[1]:
        # Both orders fit equally well, so only what they agree on is certain.
        return [one if one == other else None for one, other in zip(forward, backward, strict=True)]
    return backward if known[1] > known[0] else forward


def _directions(
    amounts: Sequence[int], balances: Sequence[int | None], opening: int | None
) -> list[str | None]:
    result: list[str | None] = []
    previous = opening
    for amount, balance in zip(amounts, balances, strict=True):
        change = None if previous is None or balance is None else balance - previous
        if amount and change == abs(amount):
            result.append("CREDIT")
        elif amount and change == -abs(amount):
            result.append("DEBIT")
        else:
            result.append(None)
        previous = balance
    return result


# --- Money in or money out ---

_IN, _OUT = "CREDIT", "DEBIT"


@dataclass(frozen=True, slots=True)
class Flow:
    """An amount as printed, with everything around it that says where the money went."""

    # With its sign.
    minor: int
    # The column it stands in, if that is one for debits or for credits.
    column: str | None = None
    # What CR, DR or the column with the type says.
    marker: str | None = None
    balance: int | None = None

    @property
    def group(self) -> tuple[str | None, bool]:
        """Amounts for which a minus means the same."""
        if self.column and self.marker and self.column != self.marker:
            return "conflict", True
        return self.column or self.marker, self.column is None and self.marker is not None

    def direction(self, minus: str) -> str:
        """The direction if a minus means ``minus``. For a conflict, "CREDIT" stands for the marker
        and "DEBIT" for the column.
        """
        if self.group[0] == "conflict":
            return (self.marker if minus == _IN else self.column) or minus
        return minus if self.minor < 0 else _other(minus)


@dataclass(frozen=True, slots=True)
class Direction:
    # None when there is not even a likely answer.
    value: str | None
    is_certain: bool


_Group = tuple[str | None, bool]


def _other(direction: str) -> str:
    return _IN if direction == _OUT else _OUT


_CARD_TITLE = re.compile(
    r"(?i)\b(?:credit|charge) card\b|\bcard (?:statement|account|member)\b|\bcardmember\b"
    r"|\bcredit limit\b|\bavailable credit\b|\bminimum (?:payment|amount)\b"
    r"|\b(?:amount|balance) ow(?:ed|ing)\b|\w (?<!debit )card\W*$"
)
_CARD_PAYMENT = re.compile(
    r"(?i)\bpayments? received\b|\bpayment\b.*\bthank you\b|\bthank you\b.*\bpayment\b"
)


def is_card_account(titles: Iterable[str], rows: Iterable[tuple[str, Flow]]) -> bool:
    """Whether the balance is what the customer owes, so that a purchase raises it.

    The numbers alone cannot tell this from a bank account that receives money. The title can, and
    so can a payment that was received, but is printed with a minus.
    """
    listed = list(rows)
    has_balance = any(flow.balance is not None for _, flow in listed)
    return (has_balance and any(_CARD_TITLE.search(title) for title in titles)) or any(
        flow.minor < 0 and flow.group == (None, False) and _CARD_PAYMENT.search(description)
        for description, flow in listed
    )


def decide_directions(
    flows: Sequence[Flow],
    opening: int | None,
    minus: str | None = None,
    *,
    is_card: bool = False,
) -> list[Direction]:
    """Whether each amount is money in or out, and whether the document really says so.

    Certain is what a debit or credit column, a marker or a type says, as long as the signs in it
    can only be read in one way, and what the balances prove. ``minus`` is what a minus in a
    single column of amounts means, when somebody has decided it. With ``is_card``, unmarked
    amounts that raise the balance are probably purchases, which nothing proves.
    """
    members: dict[_Group, list[Flow]] = {}
    for flow in flows:
        members.setdefault(flow.group, []).append(flow)
    meanings = {group: _meaning(group, found) for group, found in members.items()}
    unmarked = (None, False)
    if minus and unmarked in members:
        meanings[unmarked] = Direction(minus, True)
    marked = {flow.marker for flow in flows if flow.marker}
    only_plus = unmarked in members and all(flow.minor > 0 for flow in members[unmarked])
    if only_plus and not minus:
        # When only one of the two is marked, the unmarked ones are probably the other.
        meanings[unmarked] = Direction(marked.pop() if len(marked) == 1 else None, False)
    meanings |= _proven_meanings(flows, members, meanings, opening, decided=minus is not None)

    inferred = directions_from_balances(
        [flow.minor for flow in flows], [flow.balance for flow in flows], opening
    )
    result = []
    for flow, proven in zip(flows, inferred, strict=True):
        meaning = meanings[flow.group]
        if is_card and not minus and flow.group == unmarked and meaning.value != _IN:
            likely = _IN if flow.minor < 0 or proven == _OUT else _OUT
            result.append(Direction(likely, False))
            continue
        read = flow.direction(meaning.value) if meaning.value else None
        # "-20.00 DR" among positive debits would be a reversal, which DR denies.
        is_denied = flow.group[0] != "conflict" and flow.marker not in (None, read)
        if meaning.is_certain and read and not is_denied:
            result.append(Direction(read, True))
        elif proven:
            result.append(Direction(proven, True))
        else:
            result.append(Direction(read, False))
    return result


def _meaning(group: _Group, flows: Sequence[Flow]) -> Direction:
    """What a minus means in these amounts, judged by the amounts alone."""
    side, is_marked = group
    minuses = sum(flow.minor < 0 for flow in flows)
    pluses = len(flows) - minuses
    if side == "conflict":
        # The marker is closer to the amount than the heading, but that proves nothing.
        return Direction(_IN, False)
    if side is None:
        # Banks write payments with a minus, card companies write refunds with one.
        return Direction(_OUT, pluses == 0)
    if minuses == 0:
        return Direction(_other(side), True)
    if side == _OUT and pluses == 0:
        # Some banks write all withdrawals with a minus.
        return Direction(_OUT, True)
    # A few of them are reversals. With as many as there are others, nothing is certain.
    return Direction(
        _other(side) if pluses >= minuses or side == _IN else _OUT,
        pluses > minuses and not is_marked,
    )


def _proven_meanings(
    flows: Sequence[Flow],
    members: dict[_Group, list[Flow]],
    meanings: dict[_Group, Direction],
    opening: int | None,
    *,
    decided: bool,
) -> dict[_Group, Direction]:
    """What the balances say about the signs, tried out for all groups together."""
    if all(flow.balance is None for flow in flows):
        return {}
    open_groups = []
    for group, found in members.items():
        has_minus = any(flow.minor < 0 for flow in found)
        is_unmarked = group == (None, False)
        # Unmarked amounts without any minus may go both ways, so no single rule is assumed.
        is_open = (
            not decided and (has_minus or meanings[group].value is not None)
            if is_unmarked
            else has_minus or group[0] == "conflict"
        )
        if is_open:
            open_groups.append(group)
    if not open_groups or any(meaning.value is None for meaning in meanings.values()):
        return {}
    balances = [flow.balance for flow in flows]
    scores = {}
    for choice in product((_OUT, _IN), repeat=len(open_groups)):
        chosen = {group: meaning.value or _OUT for group, meaning in meanings.items()}
        chosen |= dict(zip(open_groups, choice, strict=True))
        moves = [
            abs(flow.minor) * (1 if flow.direction(chosen[flow.group]) == _IN else -1)
            for flow in flows
        ]
        scores[choice] = max(
            _agreement(moves, balances, opening), _agreement(moves[::-1], balances[::-1], opening)
        )
    best = max(scores.values())
    if best <= 0:
        return {}
    winners = [choice for choice, score in scores.items() if score == best]
    # Without any minus, one balance that does not fit means that they go both ways.
    compared = sum(balance is not None for balance in balances) - (opening is None)
    doubted = {
        group
        for group in open_groups
        if best < compared and all(flow.minor > 0 for flow in members[group])
    }
    return {
        group: Direction(winners[0][index], True)
        for index, group in enumerate(open_groups)
        if group not in doubted and len({choice[index] for choice in winners}) == 1
    }


def _agreement(moves: Sequence[int], balances: Sequence[int | None], opening: int | None) -> int:
    """How many more balances follow from the amounts than do not."""
    previous, since, score = opening, 0, 0
    for move, balance in zip(moves, balances, strict=True):
        since += move
        if balance is None:
            continue
        if previous is not None:
            score += 1 if previous + since == balance else -1
        previous, since = balance, 0
    return score


def sign_problem(flows: Sequence[Flow], *, is_card: bool) -> tuple[str, str | None]:
    """What a minus means in a single column of amounts, and why somebody has to decide it."""
    signs = {flow.minor < 0 for flow in flows if flow.group == (None, False)}
    if not signs:
        return _OUT, None
    if signs == {False}:
        return _OUT, (
            "All amounts are positive. Choose whether they are money going out or coming in."
        )
    found = decide_directions(flows, None, is_card=is_card)
    if is_card and not all(each.is_certain for each in found):
        return _IN, (
            "This looks like a card account, where the balance is what is owed. Choose whether "
            "negative amounts are money going out or coming in."
        )
    meaning = next(
        each
        for flow, each in zip(flows, found, strict=True)
        if flow.group == (None, False) and flow.minor < 0
    )
    if meaning.is_certain and meaning.value and _is_rule(flows, found, meaning.value):
        return meaning.value, None
    if any(flow.balance is not None for flow in flows):
        return _OUT, "The balances do not show whether negative amounts are money going out."
    return _OUT, (
        "Some amounts are negative and there is no balance to compare them with. Choose "
        "whether negative amounts are money going out or coming in."
    )


def _is_rule(flows: Sequence[Flow], found: Sequence[Direction], minus: str) -> bool:
    """Whether the signs of all unmarked amounts mean the same."""
    return all(
        each.is_certain and each.value == flow.direction(minus)
        for flow, each in zip(flows, found, strict=True)
        if flow.group == (None, False)
    )


def direction_issues(uncertain: Sequence[str]) -> list[str]:
    """``uncertain`` holds what is known of each row whose direction is only likely."""
    if not uncertain:
        return []
    return [
        f"The document does not show clearly whether {len(uncertain)} amount(s) are money in or "
        f'money out. First: "{uncertain[0]}". Compare them with the document.'
    ]


def summary_issues(
    summaries: Sequence[SummaryRow],
    rows: Sequence[TransactionRow],
    opening: int | None,
    closing: int | None,
) -> list[str]:
    """The lines left out as balances or totals that may have been payments."""
    adds_up = (
        opening is not None
        and closing is not None
        and opening + sum(signed(row) for row in rows) == closing
    )
    doubtful = [
        summary
        for summary in summaries
        if not (_is_proven(summary, rows) or (adds_up and summary.kind != "total"))
    ]
    return [
        f'"{summary.label}" was left out as a balance or total, although it has a date and an '
        f"amount of {minor_to_text(summary.amount)}. Check whether it is a transaction."
        for summary in doubtful
    ]


def _is_proven(summary: SummaryRow, rows: Sequence[TransactionRow]) -> bool:
    """Whether the balances around it show that no money moved."""
    before = rows[: summary.index]
    amount = abs(summary.amount)
    if summary.kind == "total":
        sums = {
            sum(row.amount_minor for row in before if row.direction == direction)
            for direction in ("DEBIT", "CREDIT")
        }
        if amount in sums:
            return True
    if summary.balance is not None and abs(summary.balance) == amount:
        return True
    previous = before[-1].balance_minor if before else None
    if previous is not None and previous in {summary.balance, amount, -amount}:
        return True
    following = rows[summary.index] if summary.index < len(rows) else None
    if following is None or following.balance_minor is None:
        return False
    return abs(following.balance_minor - signed(following)) == amount
