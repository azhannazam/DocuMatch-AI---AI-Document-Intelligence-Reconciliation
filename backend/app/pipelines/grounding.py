"""Finding values in the text of a document, so that nothing the model says is taken on trust."""

import re
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import cached_property

from app.pipelines.layout import Line, page_lines, union
from app.pipelines.normalise import (
    CURRENCIES,
    DateText,
    amount_to_minor,
    currency_marks,
    find_dates,
)
from app.pipelines.types import Box, PageText

_LINES_ABOVE = 3
_MAX_LABEL_DISTANCE_HEIGHTS = 6.0
# Longer texts, such as addresses, are found if their words are close together.
_LOOSE_WINDOW_LINES = 7
_LOOSE_MIN_WORDS = 2


@dataclass(frozen=True, slots=True)
class Spot:
    """A place in the document. ``line`` counts through all pages."""

    text: str
    line: int
    start: int
    end: int
    page: int
    box: Box | None


@dataclass(frozen=True, slots=True)
class AmountSpot:
    spot: Spot
    minor: int
    has_decimals: bool


@dataclass(frozen=True, slots=True)
class DateSpot:
    spot: Spot
    date: DateText


@dataclass(frozen=True, slots=True)
class Labels:
    """The words that say what a value is: before it on the line, and above it."""

    left: str
    above: str

    @property
    def nearest(self) -> str:
        return self.left or self.above


_NUMBER = re.compile(
    r"(?<![\d.,])(?:\d{1,3}(?:,\s?\d{3})+\.\d{2}|\d{1,3}(?:,\d{3})+(?:\.\d+)?"
    r"|\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d+)?|\d+(?:\.\d+)?)(?!\d|[.,]\d)"
)
_IDENTIFIER = re.compile(r"(?<![\w/-])(?=[\w/-]*\d)[A-Za-z0-9](?:[\w/-]*[A-Za-z0-9])?(?![\w%])")
_LETTERS_BEFORE = re.compile(r"[A-Za-z]+\.?$")
_LETTERS_AFTER = re.compile(r"^[A-Za-z]+")
_NOT_MONEY = re.compile(r"\s?%|[/:]\d|-\w")
_MONEY_PREFIXES = CURRENCIES | {"RM", "RP", "RS", "S", "US", "A", "C", "HK", "NZ"}
_MONEY_SUFFIXES = CURRENCIES | {"CR", "DR", "C", "D"}


class SearchableText:
    """The lines of a document with an index of its amounts and dates."""

    def __init__(self, pages: Sequence[PageText]) -> None:
        self.lines: list[Line] = [line for page in pages for line in page_lines(page)]
        self._labels: dict[tuple[int, int, int], Labels] = {}

    # --- Values ---

    @cached_property
    def amounts(self) -> list[AmountSpot]:
        return [
            amount
            for index, line in enumerate(self.lines)
            for match in _NUMBER.finditer(line.text)
            if (amount := self._amount(index, match)) is not None
        ]

    def _amount(self, index: int, match: re.Match[str]) -> AmountSpot | None:
        text = self.lines[index].text
        start, end = match.span()
        negative = _sign(text[:start], text[end:])
        digits = re.sub(r"\s", "", match.group())
        minor = amount_to_minor(digits)
        if negative is None or minor is None:
            return None
        return AmountSpot(
            self._spot(index, start, end), -minor if negative else minor, "." in digits
        )

    @cached_property
    def dates(self) -> list[DateSpot]:
        return [
            DateSpot(self._spot(index, date.start, date.end), date)
            for index, line in enumerate(self.lines)
            for date in find_dates(line.text)
        ]

    @cached_property
    def numbers(self) -> list[Spot]:
        """Words with digits that are neither dates nor prices: possible invoice numbers etc."""
        taken: defaultdict[int, list[Spot]] = defaultdict(list)
        for spot in self.dates:
            taken[spot.spot.line].append(spot.spot)
        for amount in self.amounts:
            if amount.has_decimals:
                taken[amount.spot.line].append(amount.spot)
        return [
            self._spot(index, match.start(), match.end())
            for index, line in enumerate(self.lines)
            for match in _IDENTIFIER.finditer(line.text)
            if not any(
                match.start() < other.end and other.start < match.end()
                for other in taken.get(index, ())
            )
        ]

    @cached_property
    def currencies(self) -> list[tuple[str, Spot]]:
        return [
            (code, self._spot(index, start, end))
            for index, line in enumerate(self.lines)
            for code, start, end in currency_marks(line.text)
        ]

    # --- Text ---

    def find(self, value: str) -> list[Spot]:
        """Places with this text, whatever the case, spacing and punctuation inside it.

        Only whole words count: 42 is not found in INV-42.
        """
        pattern = _loose_pattern(value)
        if pattern is None:
            return []
        spots = []
        for match in pattern.finditer(self._joined):
            first, last = self._line_at(match.start()), self._line_at(match.end() - 1)
            if self.lines[first].page != self.lines[last].page or last - first > 1:
                continue
            offset = self._offsets[first]
            if first == last:
                spots.append(self._spot(first, match.start() - offset, match.end() - offset))
                continue
            # The value continues on the next line.
            head = self._spot(first, match.start() - offset, len(self.lines[first].text))
            tail = self._spot(last, 0, match.end() - self._offsets[last])
            boxes = [box for box in (head.box, tail.box) if box is not None]
            text = f"{head.text} {tail.text}"
            box = union(boxes) if boxes else None
            spots.append(Spot(text, first, head.start, head.end, head.page, box))
        return spots

    def find_loosely(self, value: str) -> Spot | None:
        """The place where all words of the value are close together.

        Addresses span several lines, often next to another column of text.
        """
        words = _words(value)
        if len(words) < _LOOSE_MIN_WORDS:
            return None
        wanted = set(words)
        line_words = [set(_words(line.text)) & wanted for line in self.lines]
        for first, found in enumerate(line_words):
            if not found:
                continue
            seen: set[str] = set()
            last = first
            for index in range(first, min(len(self.lines), first + _LOOSE_WINDOW_LINES)):
                if self.lines[index].page != self.lines[first].page:
                    break
                if line_words[index]:
                    seen |= line_words[index]
                    last = index
            if seen != wanted:
                continue
            # Nothing says which column they are in, so only words of the value count.
            boxes = [
                token.box
                for line in self.lines[first : last + 1]
                for token in line.tokens
                if set(_words(token.text)) & wanted
            ]
            box = union(boxes) if boxes else None
            return Spot(value, first, 0, 0, self.lines[first].page, box)
        return None

    # --- Labels ---

    def labels(self, spot: Spot) -> Labels:
        # Asked again for every field.
        key = spot.line, spot.start, spot.end
        if key not in self._labels:
            self._labels[key] = Labels(self._label_left(spot), self._label_above(spot))
        return self._labels[key]

    def _label_left(self, spot: Spot) -> str:
        before = self.lines[spot.line].text[: spot.start]
        for segment in reversed(before.split("   ")):
            # In "Subtotal 100.00 Tax 8.00" the label of 8.00 starts after 100.00.
            # A rate belongs to the label, as in "VAT 8%".
            numbers = [
                number
                for number in _NUMBER.finditer(segment)
                if segment[number.end() : number.end() + 2].lstrip()[:1] != "%"
            ]
            if numbers:
                # So does a date after words, as in "Amount due by 7 Feb 2026".
                dates = [date for date in find_dates(segment) if _has_words(segment[: date.start])]
                numbers = [
                    number
                    for number in numbers
                    if not any(date.start <= number.start() < date.end for date in dates)
                ]
            label = segment[numbers[-1].end() :] if numbers else segment
            if _has_words(label):
                return label.strip()
            if numbers:
                return ""  # Another value stands between this one and any label.
        return ""

    def _label_above(self, spot: Spot) -> str:
        if spot.box is None:
            return ""
        x0, y0, x1, y1 = spot.box
        margin = (x1 - x0) / max(len(spot.text), 1)
        for index in range(spot.line - 1, max(-1, spot.line - 1 - _LINES_ABOVE), -1):
            line = self.lines[index]
            if line.page != spot.page:
                break
            over = [
                token
                for token in line.tokens
                if token.box[0] < x1 + margin and token.box[2] > x0 - margin
            ]
            if not over:
                continue
            if y0 - over[0].box[3] > _MAX_LABEL_DISTANCE_HEIGHTS * (y1 - y0):
                break
            # The whole heading, of which only one word may be right above.
            first = line.tokens.index(over[0])
            start, end = line.starts[first], line.starts[line.tokens.index(over[-1])]
            segment_start = line.text.rfind("   ", 0, start + 1)
            segment_end = line.text.find("   ", end)
            label = line.text[
                segment_start + 3 if segment_start >= 0 else 0 : segment_end
                if segment_end >= 0
                else len(line.text)
            ]
            if _has_words(label):
                return label.strip()
        return ""

    # --- Positions ---

    @cached_property
    def _joined(self) -> str:
        return "\n".join(line.text for line in self.lines)

    @cached_property
    def _offsets(self) -> list[int]:
        offsets, position = [], 0
        for line in self.lines:
            offsets.append(position)
            position += len(line.text) + 1
        return offsets

    def _line_at(self, position: int) -> int:
        return bisect_right(self._offsets, position) - 1

    def _spot(self, index: int, start: int, end: int) -> Spot:
        line = self.lines[index]
        tokens = line.token_range(start, end) if line.tokens else ()
        box = union(token.box for token in tokens) if tokens else None
        return Spot(line.text[start:end], index, start, end, line.page, box)


def _sign(before: str, after: str) -> bool | None:
    """Whether the amount between these texts is negative. None when it is not an amount but part
    of a date, an identifier or a percentage.
    """
    letters = _LETTERS_BEFORE.search(before)
    if letters:
        if letters.group().rstrip(".").upper() not in _MONEY_PREFIXES:
            return None
        before = before[: letters.start()]
    following = _LETTERS_AFTER.match(after)
    if (following and following.group().upper() not in _MONEY_SUFFIXES) or _NOT_MONEY.match(after):
        return None
    before = before.rstrip("$\u20ac\u00a3\u00a5\u20b9 ")
    if before.endswith(("/", "#")):
        return None
    if before.endswith(("-", "\u2212", "\u2013")):
        # A minus sign stands alone; a hyphen follows something.
        stands_alone = len(before) == 1 or before[-2].isspace() or before[-2] == "("
        return True if stands_alone else None
    in_brackets = before.endswith("(") and after.lstrip().startswith(")")
    return in_brackets or re.match(r"[-\u2212](?!\w)", after) is not None


def best_spot(
    spots: Iterable[Spot], score: Callable[[Spot], float], *, prefer_last: bool = False
) -> Spot | None:
    """The spot with the highest score; the first one of equals unless ``prefer_last``."""
    ranked = list(spots)
    if prefer_last:
        ranked.reverse()
    return max(ranked, key=score, default=None)


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.casefold())


def _has_words(text: str) -> bool:
    words = re.findall(r"[A-Za-z]{2,}|#", text)
    return any(word.upper() not in _MONEY_PREFIXES for word in words)


def _loose_pattern(value: str) -> re.Pattern[str] | None:
    # "INV2026" and "INV 2026" are the same number, so letters and digits may be separated.
    atoms = re.findall(r"[^\W\d_]+|\d+", value)
    if not atoms:
        return None
    body = r"[\W_]{0,4}".join(map(re.escape, atoms))
    return re.compile(
        rf"(?<![^\W_])(?<![^\W_][-/_&])(?<!\d[.,]){body}(?![^\W_])(?![-/_&][^\W_])(?![.,]\d)",
        re.IGNORECASE,
    )
