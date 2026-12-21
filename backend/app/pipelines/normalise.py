"""Turning printed text into values, deterministically. What is unclear is refused, not guessed."""

import re
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache

from app.pipelines.types import DateOrder

EARLIEST_YEAR = 2000
MAX_FUTURE = timedelta(days=366)
# Fits SQLite's 64-bit integers with room for sums.
MAX_MINOR = 10**15

AMBIGUOUS_DATE = "The day and month could be either way round"

# --- Identifiers and names ---

_LEGAL_SUFFIXES = (
    ("sdn", "bhd"),
    ("pte", "ltd"),
    ("ltd",),
    ("limited",),
    ("inc",),
    ("incorporated",),
    ("llc",),
    ("plc",),
    ("gmbh",),
    ("bhd",),
    ("pte",),
    ("co",),
    ("corp",),
    ("corporation",),
    ("company",),
)


ABBREVIATED_SUFFIXES = frozenset(word for suffix in _LEGAL_SUFFIXES for word in suffix) - {
    "limited",
    "incorporated",
    "company",
    "corporation",
}


def identifier(text: str | None) -> str | None:
    """INV-2026/0042 -> INV20260042"""
    return re.sub(r"[^A-Z0-9]", "", _plain(text).upper()) or None


def party_name(text: str | None) -> str | None:
    """Northwind Supplies Ltd. -> northwind supplies"""
    # Dots and apostrophes vanish, so that "Co." is "co" and "L.L.C." is "llc".
    plain = re.sub(r"[.'\u2019]", "", _plain(text).casefold())
    words = re.findall(r"[^\W_]+", plain)
    # Suffixes only end a name: "Company House Foods" keeps its first word.
    shortened = True
    while shortened:
        shortened = False
        for suffix in _LEGAL_SUFFIXES:
            if len(words) > len(suffix) and tuple(words[-len(suffix) :]) == suffix:
                words = words[: -len(suffix)]
                shortened = True
    return " ".join(words) or None


def _plain(text: str | None) -> str:
    return unicodedata.normalize("NFKC", text or "")


# --- Money ---

# Thousands in groups of three, or Indian grouping (12,34,567), or no separators at all.
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})+,\d{3}|\d{1,3}(?:[ '\u2019]\d{3})+|\d+)"
_DECIMALS = r"(?:\.\d+)?"
_SIGNS = "$\u20ac\u00a3\u00a5\u20b9\u20a9\u0e3f\u20ab\u20b1\u20ba\u20bd\u20aa\u20b4\u20a6\u20a8"
_SYMBOL = (
    rf"(?:[A-Z]{{1,3}}[$\u00a5]|[{_SIGNS}]|RM|Rp|Rs\.?|[Kk]r\.?|z\u0142|K\u010d|Fr\.?|[A-Z]{{3}})"
)
_AMOUNT = re.compile(
    rf"(?P<open>\()?\s*(?P<sign1>[-+])?\s*(?:{_SYMBOL})?\s*(?P<sign2>[-+])?\s*"
    rf"(?P<number>{_NUMBER}{_DECIMALS}|\.\d+)\s*(?P<sign3>[-+])?\s*(?:{_SYMBOL})?\s*(?P<close>\))?"
)
_DASHES = str.maketrans(dict.fromkeys("\u2212\u2012\u2013\u2014\ufe63\uff0d", "-"))
_DECIMAL_COMMA = re.compile(
    r"(?<![\d.,])(?:\d{1,3}(?:[. ]\d{3})+,\d{1,2}|\d+,\d{1,2})(?![\d,]|\.\d)"
)
_MINOR_DIGITS = 2


def clean_amount_text(text: str) -> str:
    return " ".join(_plain(text).translate(_DASHES).split())


def amount_to_minor(text: str | None) -> int | None:
    """Minor units, or None when the text is not one amount written with a decimal point."""
    match = _AMOUNT.fullmatch(clean_amount_text(text or ""))
    if match is None or bool(match["open"]) != bool(match["close"]):
        return None
    signs = [sign for sign in (match["sign1"], match["sign2"], match["sign3"]) if sign]
    if len(signs) > 1 or (signs and match["open"]):
        return None
    whole, _, decimals = re.sub(r"[, '\u2019]", "", match["number"]).partition(".")
    # "1.234" may be a thousand with a European separator, so three decimals are never accepted.
    # Longer ones are, as long as nothing is lost: spreadsheets write 12.5000.
    if len(decimals) > _MINOR_DIGITS and (
        len(decimals) == _MINOR_DIGITS + 1 or decimals[_MINOR_DIGITS:].strip("0")
    ):
        return None
    minor = int(Decimal(f"{whole or '0'}.{decimals[:_MINOR_DIGITS] or '0'}") * 100)
    if minor > MAX_MINOR:
        return None
    return -minor if match["open"] or "-" in signs else minor


def minor_to_text(minor: int) -> str:
    """108000 -> "1080.00" """
    sign = "-" if minor < 0 else ""
    return f"{sign}{abs(minor) // 100}.{abs(minor) % 100:02d}"


def uses_decimal_comma(text: str | None) -> bool:
    """Whether an amount such as 1.234,50 is in the text."""
    return _DECIMAL_COMMA.search(clean_amount_text(text or "")) is not None


_MARKER = re.compile(r"(?i)(?<![a-z])(?P<marker>CR|DR|C|D)\.?\s*$|^\s*(?P<lead>CR|DR)\.?(?=[\s\d])")


def split_marker(text: str) -> tuple[str, str | None]:
    """("500.00 DR") -> ("500.00", "DR"). The marker is "CR", "DR" or None."""
    match = _MARKER.search(text)
    if match is None:
        return text, None
    marker = (match["marker"] or match["lead"]).upper()
    rest = (text[: match.start()] + text[match.end() :]).strip()
    return rest, {"C": "CR", "D": "DR"}.get(marker, marker)


# --- Dates ---

_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            "jan january",
            "feb february",
            "mar march",
            "apr april",
            "may",
            "jun june",
            "jul july",
            "aug august",
            "sep sept september",
            "oct october",
            "nov november",
            "dec december",
        ),
        1,
    )
    for name in names.split()
}
_MONTH = "(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")(?![a-z])\.?"
_YEAR = r"(?:(?:19|20)\d{2}|\d{2})"
_START, _END = r"(?<![\w.,/-])", r"(?![\w]|[.,/-]\d)"
_DATE_PATTERNS = (
    re.compile(
        rf"{_START}(?P<y>(?:19|20)\d{{2}})(?P<s>[-/.])(?P<m>\d{{1,2}})(?P=s)(?P<d>\d{{1,2}})(?:T[\d:.Z]+)?{_END}",
        re.IGNORECASE,
    ),
    re.compile(
        rf"{_START}(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?:\s+of)?[\s.,/-]*(?P<mon>{_MONTH})"
        rf"[\s.,/'\u2019-]*(?P<y>{_YEAR}){_END}",
        re.IGNORECASE,
    ),
    re.compile(
        rf"{_START}(?P<mon>{_MONTH})[\s./-]*(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?:\s*,\s*|[\s./-]+)"
        rf"['\u2019]?(?P<y>{_YEAR}){_END}",
        re.IGNORECASE,
    ),
    re.compile(
        rf"{_START}(?P<a>\d{{1,2}})\s?(?P<s>[-/.])\s?(?P<b>\d{{1,2}})\s?(?P=s)\s?(?P<y>{_YEAR}){_END}"
    ),
)
# Statements often print "05 JAN" or "05/01" and give the year once, in the heading.
_YEARLESS_PATTERNS = (
    re.compile(rf"{_START}(?P<d>\d{{1,2}})[\s.,/-]*(?P<mon>{_MONTH})(?!\w)", re.IGNORECASE),
    re.compile(rf"{_START}(?P<mon>{_MONTH})[\s./-]*(?P<d>\d{{1,2}}){_END}", re.IGNORECASE),
    re.compile(rf"{_START}(?P<a>\d{{1,2}})(?P<s>[-/])(?P<b>\d{{1,2}}){_END}"),
)


@dataclass(frozen=True, slots=True)
class DateText:
    """A date as printed. ``readings`` maps each possible order to a date; names of months give one
    reading for both. ``year`` is None when it was not printed.
    """

    text: str
    start: int
    end: int
    year: int | None
    day_month: dict[DateOrder, tuple[int, int]]

    def resolve(self, order: DateOrder | None, year: int | None = None) -> date | None:
        """None when it is ambiguous."""
        readings = self.readings(self.year if self.year is not None else year)
        distinct = set(readings.values())
        if len(distinct) == 1:
            return distinct.pop()
        return readings.get(order) if order else None

    def readings(self, year: int | None) -> dict[DateOrder, date]:
        """The orders under which this is a real date."""
        result = {}
        if year is not None:
            for order, (day, month) in self.day_month.items():
                try:
                    result[order] = date(year, month, day)
                except ValueError:
                    continue
        return result


def find_dates(text: str, *, yearless: bool = False) -> Iterator[DateText]:
    """Every date in the text, in order of appearance."""
    found: list[DateText] = []
    for pattern in _DATE_PATTERNS + (_YEARLESS_PATTERNS if yearless else ()):
        for match in pattern.finditer(text):
            if any(match.start() < other.end and other.start < match.end() for other in found):
                continue
            found.append(_date_text(match))
    yield from sorted(found, key=lambda item: item.start)


def _date_text(match: re.Match[str]) -> DateText:
    parts = match.groupdict()
    year = None
    if parts.get("y"):
        year = int(parts["y"])
        year = year + 2000 if year < 100 else year  # noqa: PLR2004
    if parts.get("a"):
        first, second = int(parts["a"]), int(parts["b"])
        readings = {DateOrder.DMY: (first, second), DateOrder.MDY: (second, first)}
    else:
        month = int(parts["m"]) if parts.get("m") else _MONTHS[parts["mon"].lower().rstrip(".")]
        readings = dict.fromkeys(DateOrder, (int(parts["d"]), month))
    return DateText(match.group(), match.start(), match.end(), year, readings)


def implausible(day: date, today: date | None = None) -> str | None:
    """Why a date cannot be right on a business document, or None."""
    if day.year < EARLIEST_YEAR:
        return f"The date is before {EARLIEST_YEAR}"
    if day > (today or date.today()) + MAX_FUTURE:
        return "The date is more than a year in the future"
    return None


@lru_cache(maxsize=4096)
def _single_date(text: str) -> DateText | None:
    dates = list(find_dates(text))
    return dates[0] if len(dates) == 1 else None


def parse_date(
    text: str | None, order: DateOrder | None, *, today: date | None = None
) -> tuple[str | None, str | None]:
    """The ISO date in the text, or None and the reason. Words around the date are ignored."""
    printed = " ".join(_plain(text).translate(_DASHES).split())
    if not printed:
        return None, "There is no date"
    found = _single_date(printed)
    if found is None:
        return None, "This is not one recognisable date"
    if not found.readings(found.year):
        return None, "This date does not exist"
    day = found.resolve(order)
    if day is None:
        return None, AMBIGUOUS_DATE
    reason = implausible(day, today)
    return (None, reason) if reason else (day.isoformat(), None)


_SHORT_DATE = re.compile(r"(\d{2})\s?[-/.]\s?(\d{2})\s?[-/.]\s?(\d{2})")
# A two-digit year this far back is less likely than a year at the start.
_RECENT_YEARS = 3


def may_start_with_year(text: str, today: date | None = None) -> bool:
    """Whether 26/01/05 may mean 5 January 2026 rather than 26 January 2005."""
    match = _SHORT_DATE.fullmatch(text.strip())
    if match is None:
        return False
    this_year = (today or date.today()).year
    recent = range(this_year - _RECENT_YEARS, this_year + 2)
    first, month, last = (int(part) for part in match.groups())
    if first + 2000 not in recent or last + 2000 in recent:
        return False
    return 1 <= month <= 12 and 1 <= last <= 31  # noqa: PLR2004


YEAR_FIRST = "It could start with the year"

# --- Currencies ---

# Codes that are also common words or abbreviations on documents (ALL, TOP, TRY) are left out.
_CODES = """
    AED AUD BDT BHD BND BRL CAD CHF CLP CNY COP CZK DKK EGP EUR GBP HKD HUF IDR ILS INR ISK JPY
    KES KRW KWD LKR MAD MMK MOP MUR MXN MYR NGN NOK NPR NZD OMR PEN PHP PKR PLN QAR RON SAR SEK
    SGD THB TWD TZS UAH UGX USD VND ZAR
"""
CURRENCIES = frozenset(_CODES.split())
DOLLARS = frozenset({"AUD", "BND", "CAD", "HKD", "NZD", "SGD", "TWD", "USD"})
_SYMBOLS = {
    "S$": "SGD",
    "US$": "USD",
    "A$": "AUD",
    "AU$": "AUD",
    "C$": "CAD",
    "CA$": "CAD",
    "HK$": "HKD",
    "NZ$": "NZD",
    "NT$": "TWD",
    "R$": "BRL",
    "RM": "MYR",
    "RP": "IDR",
    "RMB": "CNY",
    "CN\u00a5": "CNY",
    "JP\u00a5": "JPY",
    "\u20ac": "EUR",
    "\u00a3": "GBP",
    "\u20b9": "INR",
    "\u20a9": "KRW",
    "\u0e3f": "THB",
    "\u20ab": "VND",
    "\u20b1": "PHP",
    "\u20ba": "TRY",
    "\u20bd": "RUB",
    "\u20aa": "ILS",
    "\u20b4": "UAH",
    "\u20a6": "NGN",
    "Z\u0141": "PLN",
    "K\u010c": "CZK",
}
# Signs and names that several countries use, and what they can mean.
AMBIGUOUS_CURRENCIES: dict[str, frozenset[str]] = {
    "$": DOLLARS,
    "\u00a5": frozenset({"JPY", "CNY"}),
    "kr": frozenset({"SEK", "NOK", "DKK", "ISK"}),
    "Rs": frozenset({"INR", "PKR", "LKR", "NPR", "MUR"}),
    "peso": frozenset({"MXN", "PHP", "CLP", "COP"}),
    "dirham": frozenset({"AED", "MAD"}),
    "riyal": frozenset({"SAR", "QAR", "OMR"}),
    "dinar": frozenset({"KWD", "BHD"}),
    "pound": frozenset({"GBP", "EGP"}),
    "shilling": frozenset({"KES", "TZS", "UGX"}),
    "franc": frozenset({"CHF"}),
    "lira": frozenset({"TRY"}),
    "ruble": frozenset({"RUB"}),
}
_AMBIGUOUS_SPELLINGS = {
    "$": "$",
    "\uff04": "$",
    "\u00a5": "\u00a5",
    "\uffe5": "\u00a5",
    "\u20a8": "Rs",
    "kr": "kr",
    "rs": "Rs",
}
_CURRENCY_MARK = re.compile(
    r"(?<![A-Za-z])(?:(?P<code>[A-Z]{3})(?![A-Za-z])"
    r"|(?P<symbol>[A-Z]{1,2}[$\u00a5]|RM(?![A-Za-z])|R[Pp](?=[\s.]*\d)|(?:[Kk]r|Rs)(?=[\s.]*\d)"
    r"|(?:[Zz][\u0142\u0141]|K[\u010d\u010c])(?!\w))"
    rf"|(?P<sign>[{_SIGNS}\uff04\uffe5]))"
    r"|(?<=\d)\s?(?P<after>[Kk]r)(?![A-Za-z])"
)


def currency_marks(text: str) -> Iterator[tuple[str, int, int]]:
    """Each currency as a code, or as a key of ``AMBIGUOUS_CURRENCIES``, such as "$"."""
    for match in _CURRENCY_MARK.finditer(text):
        found = match["after"] or match.group()
        code = found if found in CURRENCIES else _SYMBOLS.get(found.upper())
        code = code or _AMBIGUOUS_SPELLINGS.get(found.lower())
        if code:
            yield code, match.end() - len(found), match.end()


def printed_currency(text: str) -> str | None:
    """The one currency that the text names. "$" does not say which one, so it names none."""
    codes = {code for code, _, _ in currency_marks(text)} - AMBIGUOUS_CURRENCIES.keys()
    return codes.pop() if len(codes) == 1 else None


# Names, in the singular. Those of one country first, then those that several countries use.
_CURRENCY_NAMES = {
    "us dollar": "USD",
    "u.s. dollar": "USD",
    "united states dollar": "USD",
    "american dollar": "USD",
    "singapore dollar": "SGD",
    "australian dollar": "AUD",
    "canadian dollar": "CAD",
    "hong kong dollar": "HKD",
    "new zealand dollar": "NZD",
    "taiwan dollar": "TWD",
    "brunei dollar": "BND",
    "euro": "EUR",
    "pound sterling": "GBP",
    "british pound": "GBP",
    "sterling": "GBP",
    "egyptian pound": "EGP",
    "malaysian ringgit": "MYR",
    "ringgit": "MYR",
    "japanese yen": "JPY",
    "yen": "JPY",
    "chinese yuan": "CNY",
    "yuan": "CNY",
    "renminbi": "CNY",
    "indian rupee": "INR",
    "pakistani rupee": "PKR",
    "sri lankan rupee": "LKR",
    "nepalese rupee": "NPR",
    "mauritian rupee": "MUR",
    "swiss franc": "CHF",
    "baht": "THB",
    "rupiah": "IDR",
    "korean won": "KRW",
    "vietnamese dong": "VND",
    "philippine peso": "PHP",
    "mexican peso": "MXN",
    "swedish krona": "SEK",
    "swedish kronor": "SEK",
    "norwegian krone": "NOK",
    "norwegian kroner": "NOK",
    "danish krone": "DKK",
    "danish kroner": "DKK",
    "zloty": "PLN",
    "z\u0142oty": "PLN",
    "forint": "HUF",
    "czech koruna": "CZK",
    "koruna": "CZK",
    "brazilian real": "BRL",
    "south african rand": "ZAR",
    "naira": "NGN",
    "hryvnia": "UAH",
    "shekel": "ILS",
    "taka": "BDT",
    "uae dirham": "AED",
    "moroccan dirham": "MAD",
    "saudi riyal": "SAR",
    "qatari riyal": "QAR",
    "omani rial": "OMR",
    "kuwaiti dinar": "KWD",
    "bahraini dinar": "BHD",
    "turkish lira": "TRY",
    "russian ruble": "RUB",
    "dollar": "$",
    "rupee": "Rs",
    "krona": "kr",
    "kronor": "kr",
    "krone": "kr",
    "kroner": "kr",
    "peso": "peso",
    "pound": "pound",
    "franc": "franc",
    "dirham": "dirham",
    "riyal": "riyal",
    "dinar": "dinar",
    "shilling": "shilling",
    "lira": "lira",
    "ruble": "ruble",
}
_CURRENCY_NAME = re.compile(
    r"(?<!\w)(?P<name>"
    + "|".join(re.escape(name) for name in sorted(_CURRENCY_NAMES, key=len, reverse=True))
    + r")s?(?!\w)(?P<company> (?!(?:Account|Current|Savings|Statement|Currency)\b)[A-Z][a-z])?",
    re.IGNORECASE,
)
CURRENCY_NAME_WORDS = frozenset(
    word + plural for name in _CURRENCY_NAMES for word in name.split() for plural in ("", "s")
)
_UNKNOWN_CURRENCY = "?"


def currency_names(text: str) -> set[str]:
    """Names such as "US dollars", in the form that ``currency_marks`` has.

    "Euro Car Parts" is a company.
    """
    return {
        _CURRENCY_NAMES[match["name"].casefold()]
        for match in _CURRENCY_NAME.finditer(text)
        if not (match["company"] and match["company"][1].isupper())
    }


def known_currency(text: str) -> str | None:
    """The currency when the text is nothing but its code, sign or name, whatever the case."""
    word = " ".join(text.split()).strip(" .:;,()[]-")
    if not word:
        return None
    name = _CURRENCY_NAME.fullmatch(word)
    if name:
        return _CURRENCY_NAMES[name["name"].casefold()]
    if word.upper() in CURRENCIES:
        return word.upper()
    return _SYMBOLS.get(word.upper()) or _AMBIGUOUS_SPELLINGS.get(word.lower())


def stated_currency(text: str) -> str | None:
    """What a text says that can only be a currency, as in a column called "Currency".

    Gives a code, a key of ``AMBIGUOUS_CURRENCIES``, or "?" and the text when it is not known.
    """
    word = " ".join(text.split()).strip(" .:;,()[]-")
    if not word:
        return None
    marks = {mark for mark, _, _ in currency_marks(word)} | currency_names(word)
    codes = marks - AMBIGUOUS_CURRENCIES.keys()
    if len(codes or marks) == 1:
        return next(iter(codes or marks))
    if re.fullmatch(r"[A-Za-z]{3}", word):
        return word.upper()  # A code this program has no other use for.
    return known_currency(word) or _UNKNOWN_CURRENCY + word


def resolve_currency(marks: Iterable[str]) -> tuple[str | None, str | None]:
    """The one currency that all of these mean, and what is unclear about it.

    "$" alone gives no currency and is no problem: it is the dollar of the batch.
    """
    found = set(marks)
    unknown = sorted(mark for mark in found if mark.startswith(_UNKNOWN_CURRENCY))
    codes = found - AMBIGUOUS_CURRENCIES.keys() - set(unknown)
    if len(codes) > 1:
        listed = ", ".join(sorted(codes))
        return None, f"This document names several currencies ({listed}). Check the amounts."
    code = next(iter(codes), None)
    if unknown:
        return code, f'The currency "{unknown[0][1:21]}" was not recognised.'
    for mark in sorted(found - codes):
        possible = AMBIGUOUS_CURRENCIES[mark]
        if code and code not in possible:
            return code, f'This document names both "{mark}" and {code}. Check the amounts.'
        if code is None and mark != "$":
            meaning = " or ".join(sorted(possible, reverse=mark == "\u00a5"))
            return None, f'The currency sign "{mark}" can mean {meaning}.'
    return code, None
