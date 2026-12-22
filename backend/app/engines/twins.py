"""The same payment in a bank statement and in a transaction listing (specification 9.5.3)."""

from collections import defaultdict, deque
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import date

from rapidfuzz import fuzz

from app.engines.similarity import name_words, words
from app.engines.types import TransactionFact
from app.pipelines.normalise import identifier

STATEMENT = "BANK_STATEMENT"
LISTING = "TRANSACTION_LISTING"
_MIN_SIMILARITY = 80
_MIN_REFERENCE = 4


def find_twins(
    transactions: Sequence[TransactionFact], approved: Collection[int] = ()
) -> dict[int, int]:
    """From the line that is left out to the line that stands for the payment.

    Lines are twins when they come from different sources and have the same direction, currency
    and amount, dates at most a day apart and similar descriptions. Each line has at most one
    twin. The statement line stands for the payment, unless only the listing line is in an
    approved match (``approved`` holds the ids of such transactions).
    """
    statements = [t for t in transactions if t.source_type == STATEMENT]
    listings: dict[tuple[str, str, int, date], list[TransactionFact]] = defaultdict(list)
    for line in transactions:
        if line.source_type == LISTING:
            listings[_key(line, _day(line.txn_date))].append(line)
    if not statements or not listings:
        return {}
    edges: dict[int, list[int]] = {}
    for line in sorted(statements, key=_order):
        day = _day(line.txn_date)
        options = [
            other
            for shift in (0, -1, 1)
            for other in listings.get(_key(line, day.fromordinal(day.toordinal() + shift)), ())
            if _alike(line, other)
        ]
        if options:
            edges[line.id] = [other.id for other in sorted(options, key=_preference(line))]
    pairs = _match(edges)
    result = {}
    for statement_id, listing_id in sorted(pairs.items()):
        if listing_id in approved and statement_id not in approved:
            result[statement_id] = listing_id
        else:
            result[listing_id] = statement_id
    return result


def _key(line: TransactionFact, day: date) -> tuple[str, str, int, date]:
    return line.direction, line.currency, line.amount_minor, day


def _day(text: str) -> date:
    return date.fromisoformat(text)


def _order(line: TransactionFact) -> tuple[str, int, int]:
    return line.txn_date, line.line_no, line.id


def _preference(line: TransactionFact) -> Callable[[TransactionFact], tuple[object, ...]]:
    def rank(other: TransactionFact) -> tuple[object, ...]:
        days = abs(_day(other.txn_date).toordinal() - _day(line.txn_date).toordinal())
        same_reference = bool(line.reference_norm) and line.reference_norm == other.reference_norm
        return (not same_reference, days, -description_similarity(line, other), other.id)

    return rank


def description_similarity(first: TransactionFact, second: TransactionFact) -> float:
    one, two = name_words(first.description), name_words(second.description)
    if one and two:
        return fuzz.token_set_ratio(" ".join(one), " ".join(two))
    return fuzz.token_sort_ratio(
        " ".join(words(first.description)), " ".join(words(second.description))
    )


def _alike(first: TransactionFact, second: TransactionFact) -> bool:
    references = [ref for ref in (first.reference_norm, second.reference_norm) if ref]
    if len(references) == 2 and len(references[0]) >= _MIN_REFERENCE:  # noqa: PLR2004
        if references[0] == references[1]:
            return True
        texts = (identifier(first.description) or "", identifier(second.description) or "")
        if not _within(references[0], references[1], texts):
            return False
    return description_similarity(first, second) >= _MIN_SIMILARITY


def _within(one: str, two: str, texts: Iterable[str]) -> bool:
    """Whether two different references can still be the same payment: one contains the other."""
    return one in two or two in one or any(one in text or two in text for text in texts)


def _match(edges: Mapping[int, list[int]]) -> dict[int, int]:
    """A largest one-to-one matching, trying the preferred partner first (augmenting paths)."""
    owner: dict[int, int] = {}
    partner: dict[int, int] = {}
    for start in edges:
        # Breadth-first search for a free listing line, moving others along the way.
        came_from: dict[int, tuple[int, int | None]] = {}
        queue = deque([start])
        seen_statements = {start}
        found: int | None = None
        while queue and found is None:
            current = queue.popleft()
            for listing in edges[current]:
                if listing in came_from:
                    continue
                came_from[listing] = (current, None)
                holder = owner.get(listing)
                if holder is None:
                    found = listing
                    break
                if holder not in seen_statements:
                    seen_statements.add(holder)
                    queue.append(holder)
        if found is None:
            continue
        listing_id: int | None = found
        while listing_id is not None:
            statement_id = came_from[listing_id][0]
            previous = partner.get(statement_id)
            owner[listing_id] = statement_id
            partner[statement_id] = listing_id
            listing_id = previous
    return partner
