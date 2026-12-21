"""Which currency the rows of a statement are in. What is unclear is reported, never ignored."""

import re
from collections.abc import Iterable, Sequence

from app.pipelines.normalise import (
    currency_marks,
    currency_names,
    known_currency,
    resolve_currency,
    split_marker,
    stated_currency,
)

_MAX_ISSUES = 3
_LABEL = re.compile(
    r"(?i)\b(?:currency|ccy)\b(?: code)?(?P<sign>\s*[:=]|\s+is\b)?\s*(?P<name>\S+(?: \S+){0,2})"
)
_AMOUNTS_IN = re.compile(
    r"(?i)\b(?:amounts?|figures|values|balances?|payable|expressed|stated) "
    r"(?:are |is |shown |stated |expressed |payable )*in\s+(?P<name>\S+(?: \S+){0,2})"
)
_LETTER_OR_SIGN = re.compile(r"[^\d\s.,+()-]")
_NUMBER = re.compile(r"[\d.,+()-]+")


def marks_in(text: str) -> set[str]:
    """Every currency that a heading or a title names, by code, sign or name."""
    return (
        {mark for mark, _, _ in currency_marks(text)}
        | currency_names(text)
        | labelled_currencies(text)
    )


def labelled_currencies(text: str) -> set[str]:
    """What stands after "Currency:", also when it is not a currency this program knows."""
    found = set()
    for match in _LABEL.finditer(text):
        mark = _first_currency(match["name"])
        if mark is None and match["sign"]:
            mark = stated_currency(match["name"].split()[0])
        if mark:
            found.add(mark)
    return found


def said_of_all_amounts(text: str) -> set[str]:
    """What a note such as "All amounts are in euros" says."""
    marks = (_first_currency(match["name"]) for match in _AMOUNTS_IN.finditer(text))
    return {mark for mark in marks if mark}


def _first_currency(text: str) -> str | None:
    """The currency that the text starts with: "USD No 12" -> "USD"."""
    words = text.split()
    parts = (" ".join(words[:size]) for size in range(len(words), 0, -1))
    return next((mark for part in parts if (mark := known_currency(part))), None)


def marks_of_amount(text: str) -> set[str]:
    """What is written beside the number of an amount, as in "60.00 EUR"."""
    if not _LETTER_OR_SIGN.search(text):
        return set()
    text = re.sub(r"(?i)(?<![a-z])OD$", "", split_marker(text)[0])
    beside = _NUMBER.sub(" ", text).strip()
    if not beside:
        return set()
    found = {mark for mark, _, _ in currency_marks(text)}
    mark = None if found else stated_currency(beside)
    return found or ({mark} if mark else set())


class RowCurrencies:
    """Combines what an amount itself says with what the document says about all of them."""

    def __init__(self, general: Iterable[str]) -> None:
        self._general = frozenset(general)
        self._problems: dict[str, None] = {}

    @property
    def issues(self) -> list[str]:
        return list(self._problems)[:_MAX_ISSUES]

    def of_row(self, levels: Sequence[set[str]]) -> str | None:
        """``levels`` holds what belongs to this row only, the nearest to the amount first."""
        everything = self._general.union(*levels)
        _, problem = resolve_currency(everything)
        if problem:
            self._problems[problem] = None
        codes = (resolve_currency(level)[0] for level in (*levels, everything))
        return next((code for code in codes if code), None)
