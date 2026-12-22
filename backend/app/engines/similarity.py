"""Names and identifiers in bank descriptions, compared with what invoices say."""

import re
import unicodedata
from bisect import bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache

from rapidfuzz import fuzz

from app.engines.types import InvoiceFact, TransactionFact
from app.pipelines.normalise import ABBREVIATED_SUFFIXES, identifier, party_name

# Words of banks and payment systems that say nothing about who was paid.
BANK_WORDS = frozenset(
    """
    trf tfr transfer transf xfer xfr payment payments pymt pmt paid pay to from by for ref reference
    giro fast faster bacs chaps sepa swift wire ach eft ft ibft ibg duitnow fpx online internet
    mobile banking bank debit direct dd so standing order card pos purchase visa mastercard
    contactless atm withdrawal cash cheque chq check deposit credit cr dr customer receipt inv
    invoice invoices bill no nr num number the and of a an via sent outward inward remittance
    instant immediate scheduled recurring jan feb mar apr may jun jul aug sep sept oct nov dec
    january february march april june july august september october november december
    """.split()  # noqa: SIM905
)
# Payment services that stand before the name of whoever was paid: "PAYPAL *NORTHWIND".
INTERMEDIARIES = frozenset(
    "paypal pp wise transferwise sq sumup stripe payoneer revolut gpay applepay venmo zelle".split()  # noqa: SIM905
)
# Words around a fee, interest or a charge of the bank or of a payment service.
_CHARGE_WORDS = (
    frozenset(
        """
    fee fees charge charges charged chg chgs commission comm interest int overdraft od service
    maintenance monthly annual yearly account levy stamp duty tax gst vat sst handling on sms alert
    alerts book tt telegraphic foreign transaction transactions txn keeping late interbank cross
    border fx exchange currency conversion processing admin administration penalty returned
    dishonoured minimum balance below dormant closure waiver reversal rev statement draft demand
    safe box replacement issuance
    """.split()  # noqa: SIM905
    )
    | INTERMEDIARIES
)
_CHARGE = re.compile(
    r"(?i)\b(?:fees?|charges?|chgs?|commission|interest|int|levy|stamp duty|overdraft)\b"
)
# Banks, whose name may stand beside their own charge: "IBG CHARGES CIMB".
_BANKS = frozenset(
    """
    maybank cimb rhb ambank hsbc ocbc uob citibank citi barclays lloyds natwest santander chase
    dbs posb scb hlb pbb affin bsn monzo starling ing rabobank commerzbank sparkasse anz nab westpac
    commbank asb kiwibank
    """.split()  # noqa: SIM905
)
LEGAL_SUFFIX_WORDS = ABBREVIATED_SUFFIXES | {"limited", "incorporated", "company", "corporation"}
# After a name, only these and numbers, legal suffixes and months are surely no more of it:
# "NORTHWIND SUPPLIES INV 0042". "ACME MOBILE", "ACME SERVICE CENTRE" and "ACME & SONS" may be
# other companies.
_NOT_A_NAME = frozenset(
    """
    trf tfr transfer transf xfer xfr payment payments pymt pmt paid to from by for via ref reference
    inv invoice invoices bill no nr num number giro ibg ibft duitnow fpx bacs chaps sepa ach eft ft
    dd so pos fee fees charge charges chg chgs commission interest levy instalment installment
    settlement refund jan feb mar apr may jun jul aug sep sept oct nov dec january february march
    april june july august september october november december
    """.split()  # noqa: SIM905
)
_WORD = re.compile(r"[^\W_]+")
_HAS_DIGIT = re.compile(r"\d")
# Below this a name says nothing at all.
_NOISE = 50.0
_SAME_WORD = 80.0
_MIN_PREFIX = 3
# The most a name scores when more of a name follows it: a candidate, never proof.
PART_OF_LONGER_NAME = 75.0


def words(text: str | None) -> tuple[str, ...]:
    """Casefolded words, with apostrophes and dots inside words removed: "L.L.C." -> "llc"."""
    plain = re.sub(r"(?<=\w)[.'\u2019](?=\w)", "", (text or "").casefold())
    return tuple(_WORD.findall(plain))


def name_words(text: str | None) -> tuple[str, ...]:
    """The words of a description that may be a name: without bank words, numbers and references."""
    return tuple(word for word in _without_references(text) if word not in BANK_WORDS)


def _without_references(text: str | None) -> tuple[str, ...]:
    """The words, without numbers and references: "BT-77702" is no word of a name."""
    kept = []
    for token in (text or "").split():
        if _HAS_DIGIT.search(token):
            # "NORTHWIND/INV-0042": only longer parts of plain letters may be a name.
            parts = re.split(r"[/\\|:;,-]+", token)
            kept += [part for part in parts if part.isalpha() and len(part) >= 4]  # noqa: PLR2004
        else:
            kept.append(token)
    return words(" ".join(kept))


@lru_cache(maxsize=65536)
def is_bank_charge(description: str) -> bool:
    """Fees, charges and interest of a bank or payment service, which no invoice is expected for.

    Every other word must be a word of such charges or the name of a bank or payment service
    ("WISE FEE", "IBG CHARGES CIMB"). Any other name is somebody who was paid: "DD KPMG FEE",
    "TRF NORTHWIND SERVICE CHARGE". Callers also check that no supplier of the batch is named.
    """
    return bool(_CHARGE.search(description)) and only_charge_words(description)


def only_charge_words(text: str) -> bool:
    """Whether the text names nobody but a bank or payment service."""
    return all(word in _CHARGE_WORDS or word in _BANKS for word in name_words(text))


@dataclass(frozen=True, slots=True)
class Description:
    """A bank line, prepared once for many comparisons."""

    all_words: tuple[str, ...]
    names: tuple[str, ...]
    # All words but numbers and references, bank words included.
    plain_words: tuple[str, ...] = ()

    @classmethod
    def of(cls, text: str) -> "Description":
        plain = _without_references(text)
        return cls(words(text), tuple(word for word in plain if word not in BANK_WORDS), plain)

    @property
    def name_text(self) -> str:
        return " ".join(self.names)


def supplier_similarity(supplier_norm: str | None, description: Description) -> float:
    return _similarity(
        supplier_norm, description.all_words, description.names, description.plain_words
    )


@lru_cache(maxsize=65536)
def _similarity(
    supplier_norm: str | None,
    all_words: tuple[str, ...],
    names: tuple[str, ...],
    plain_words: tuple[str, ...],
) -> float:
    """0 to 100: how surely the description names this supplier.

    Based on RapidFuzz's token set ratio, which is 100 whenever all words of one text are in the
    other. That is right when the description contains the whole name, but not when it shares only
    some of it: "services" says nothing about "Brightwater Cleaning Services".
    """
    supplier = words(supplier_norm)
    if not supplier or not all_words:
        return 0.0
    # "Acme" in "ACME LOGISTICS" may well be another company; the "BT" of "BT-77702" is no name,
    # unless the name itself has numbers ("3M").
    context = all_words if any(_HAS_DIGIT.search(word) for word in supplier) else plain_words
    followed = _followed_by_name(supplier, names) or _followed_by_name(supplier, context)
    limit = PART_OF_LONGER_NAME if followed else 100.0
    if _contains_phrase(all_words, supplier):
        return limit
    if not names:
        return 0.0
    ratio = fuzz.token_set_ratio(" ".join(supplier), " ".join(names))
    if ratio < _NOISE:
        return 0.0
    covered = _covered(supplier, names)
    letters = sum(len(word) for word in supplier)
    coverage = 100.0 * sum(len(word) for word in covered) / letters
    if coverage < 100:  # noqa: PLR2004
        result = min(ratio, coverage)
    elif len(supplier) == 1 and not _same_word(supplier[0], names[0], is_last=len(names) == 1):
        # A one-word name in the middle of others, such as "Prime" in "Amazon Prime".
        result = min(ratio, fuzz.token_sort_ratio(supplier[0], " ".join(names)))
    elif len(supplier) > 1 and not _in_order(supplier, names):
        result = min(ratio, fuzz.token_sort_ratio(" ".join(supplier), " ".join(names)))
    else:
        result = ratio
    result = min(result, limit)
    return 0.0 if result < _NOISE else round(result, 1)


def _followed_by_name(supplier: Sequence[str], names: Sequence[str]) -> bool:
    """Whether the name stands in these words only followed by more of a name.

    A legal suffix ("SDN BHD"), a number or a word that cannot be part of a name ("INV") is no
    more of a name.
    """
    size, joined, last = len(supplier), "".join(supplier), len(names) - 1
    ends = []
    for start in range(len(names)):
        if size > 1 and names[start] == joined:
            ends.append(start + 1)
        elif start + size <= len(names) and all(
            _same_word(word, names[start + offset], is_last=start + offset == last)
            for offset, word in enumerate(supplier)
        ):
            ends.append(start + size)
    return bool(ends) and all(end < len(names) and _is_more_name(names[end]) for end in ends)


def _is_more_name(word: str) -> bool:
    """When unsure, a word is more of a name."""
    return not (word in _NOT_A_NAME or word in LEGAL_SUFFIX_WORDS or _HAS_DIGIT.search(word))


def _contains_phrase(text: Sequence[str], phrase: Sequence[str]) -> bool:
    """The whole name, word by word, or written as one word. Not if it is only bank words."""
    if all(word in BANK_WORDS for word in phrase):
        return False
    size = len(phrase)
    if size == 1 and text[0] != phrase[0] and _first_name(text) != phrase[0]:
        return False
    if any(tuple(text[index : index + size]) == tuple(phrase) for index in range(len(text))):
        return True
    joined = "".join(phrase)
    return size > 1 and len(joined) >= 6 and joined in text  # noqa: PLR2004


def _first_name(text: Sequence[str]) -> str | None:
    return next(
        (
            word
            for word in text
            if word not in BANK_WORDS and word not in INTERMEDIARIES and not word.isdigit()
        ),
        None,
    )


def _same_word(wanted: str, found: str, *, is_last: bool) -> bool:
    if wanted == found:
        return True
    # Banks cut descriptions off, so the last word may be the start of one.
    if is_last and len(found) >= _MIN_PREFIX and wanted.startswith(found):
        return True
    return min(len(wanted), len(found)) >= 4 and fuzz.ratio(wanted, found) >= _SAME_WORD  # noqa: PLR2004


def _covered(supplier: Sequence[str], names: Sequence[str]) -> list[str]:
    last = len(names) - 1
    return [
        word
        for word in supplier
        if any(_same_word(word, found, is_last=index == last) for index, found in enumerate(names))
    ]


def _in_order(supplier: Sequence[str], names: Sequence[str]) -> bool:
    """Whether the words of the name follow each other in the description."""
    last = len(names) - 1
    for start in range(len(names) - len(supplier) + 1):
        if all(
            _same_word(word, names[start + offset], is_last=start + offset == last)
            for offset, word in enumerate(supplier)
        ):
            return True
    return False


def same_party(first: str | None, second: str | None) -> bool:
    """Two normalised names of the same company, allowing a misread letter."""
    if not first or not second:
        return False
    return first == second or fuzz.ratio(first, second) >= 90  # noqa: PLR2004


# --- Identifiers ---

# Right before a short number, only these say that it is an invoice's: "INV NO. 1001", "#1001".
_INVOICE_LABEL = r"(?:(?:invoice|inv|bill)(?:[\s.:#-]{0,3}(?:no|nr|num|number))?\.?|#)"
# A number right after one of these is an account, order, phone or card, never an invoice.
_OTHER_LABELS = frozenset(
    """
    acct acc account ac card po order ord tel phone mobile hp fax cust customer member mbr policy
    loan contract cheque chq check id tid mid terminal staff emp ic nric passport reg vehicle tin
    """.split()  # noqa: SIM905
)
_LABEL_BEFORE = re.compile(
    r"([A-Za-z]+(?:/[A-Za-z]+)?)[\s.:#-]*(?:(?:no|nr|num|number)\b[\s.:#-]*)?$", re.IGNORECASE
)
_DATE = re.compile(r"\d{1,4}([-/.])\d{1,2}\1\d{1,4}")


@dataclass(frozen=True, slots=True)
class Identifier:
    """An invoice number as it may be written in a bank description."""

    norm: str
    # Only digits and fewer than six of them, or shorter than four characters: such numbers are
    # found by chance, so they count only after a word such as "invoice" or as a whole reference.
    is_weak: bool
    # Letters and digits as printed, such as ("INV", "2026", "0042").
    atoms: tuple[str, ...]

    @property
    def is_digits(self) -> bool:
        return self.norm.isdigit()

    @property
    def pattern(self) -> re.Pattern[str]:
        return _patterns(self.atoms)[0]

    @property
    def labelled(self) -> re.Pattern[str]:
        return _patterns(self.atoms)[1]


@lru_cache(maxsize=8192)
def prepare(number: str | None) -> Identifier | None:
    norm = identifier(number)
    if norm is None or not _HAS_DIGIT.search(norm):
        return None
    atoms = re.findall(r"[A-Z]+|\d+", unicodedata.normalize("NFKC", number or "").upper())
    is_weak = len(norm) < 4 or (norm.isdigit() and len(norm) < 6)  # noqa: PLR2004
    return Identifier(norm, is_weak, tuple(atoms))


@lru_cache(maxsize=8192)
def _patterns(atoms: tuple[str, ...]) -> tuple[re.Pattern[str], re.Pattern[str]]:
    """Compiled only for numbers that occur in some text, since compiling takes time."""
    body = "(?P<number>" + r"[\W_]{0,3}".join(map(re.escape, atoms)) + ")"
    # Not part of a longer word or number. "INV-1" is not in "INV-12", "1001" not in "210015" or
    # "1,001.50", "0050" not in "OC/26/0050". A word of three letters or more may be joined with a
    # slash, as in "NORTHWIND/INV-0042".
    before = (
        r"(?<![^\W_])(?<![^\W_][-_&.])(?<!\d/)"
        r"(?<!(?<![A-Za-z])[A-Za-z]/)(?<!(?<![A-Za-z])[A-Za-z]{2}/)"
    )
    if atoms[0].isdigit():
        before += r"(?<![A-Za-z]/)"
    after = r"(?![^\W_])(?![-_&.,][^\W_])(?!/\d)(?!/[A-Za-z]{1,2}(?![A-Za-z]))"
    flags = re.IGNORECASE | re.ASCII
    pattern = re.compile(before + body + after, flags)
    labelled = re.compile(rf"(?<![^\W_]){_INVOICE_LABEL}[\s.:#/-]{{0,3}}" + body + after, flags)
    return pattern, labelled


def _whole_tokens(text: str) -> Iterable[str]:
    return (token.strip(".,;:()[]#") for token in text.split())


def _other_label_before(text: str, position: int) -> bool:
    """Whether "ACCT NO", "PO", "TEL" or the like stands right before this place."""
    found = _LABEL_BEFORE.search(text[:position])
    return found is not None and found.group(1).replace("/", "").casefold() in _OTHER_LABELS


def _counts(number: Identifier, text: str, found: re.Match[str]) -> bool:
    """A number of only digits must be one run of digits as printed on the invoice, not a date,
    and not an account, order, phone or card number.
    """
    if not number.is_digits:
        return True
    printed = found.group("number")
    if _DATE.fullmatch(printed) or tuple(re.findall(r"\d+", printed)) != number.atoms:
        return False
    label_end = found.start("number") if found.group(0)[:1] != "#" else found.start()
    return not _other_label_before(text, label_end)


def finds(number: Identifier, text: str | None, *, is_reference: bool = False) -> bool:
    """Whether the number stands on its own in the text (docs/phase-3-contract.md, Identifiers).

    Separators may differ, except in a number of only digits.
    """
    if not text or number.norm not in (identifier(text) or ""):
        return False
    if is_reference and identifier(text) == number.norm:
        whole = text.strip()
        return not number.is_digits or (
            tuple(re.findall(r"\d+", whole)) == number.atoms and not _DATE.fullmatch(whole)
        )
    search = number.labelled if number.is_weak else number.pattern
    if any(_counts(number, text, found) for found in search.finditer(text)):
        return True
    if number.is_weak or number.is_digits:
        return False
    # "INV-2026/0042" written as "INV20260042" or the other way round, as a word of its own.
    return any(
        identifier(token) == number.norm
        and len(number.norm) >= 6  # noqa: PLR2004
        and all(len(group) >= 2 for group in re.findall(r"\d+", token))  # noqa: PLR2004
        for token in _whole_tokens(text)
    )


def identifier_score(number: Identifier, reference: str | None, description: str) -> float:
    """1.0 when the reference is the number, 0.7 when the number is found in the texts.

    A weak number is never more than 0.7, so it alone cannot lead to an automatic match.
    """
    if finds(number, reference, is_reference=True):
        exact = identifier(reference) == number.norm
        return 1.0 if exact and not number.is_weak else 0.7
    return 0.7 if finds(number, description) else 0.0


# --- Names found in descriptions ---


def counterparty_name(description: str) -> str | None:
    """The words that may name whoever was paid, as printed. None for charges of the bank."""
    if is_bank_charge(description):
        return None
    wanted = set(name_words(description))
    if not any(len(word) >= _MIN_PREFIX for word in wanted):
        return None
    tokens = [
        token.strip(".,;:()[]")
        for token in re.split(r"[\s/\\|]+", description)
        if not _HAS_DIGIT.search(token)
    ]
    kept = [index for index, token in enumerate(tokens) if set(words(token)) & wanted]
    # From the first to the last word of the name, so that "HOLLIS AND SONS" keeps its "AND".
    shown = tokens[kept[0] : kept[-1] + 1] if kept else []
    return " ".join(token for token in shown if token)[:120] or None


def naming(
    invoices: Sequence[InvoiceFact], transactions: Sequence[TransactionFact]
) -> dict[int, frozenset[int]]:
    """Invoices whose number stands in a transaction's description or reference, by transaction.

    All texts are searched at once for each number; only where it occurs is it checked closely.
    """
    lines = sorted(transactions, key=lambda line: line.id)
    starts, parts, position = [], [], 0
    for line in lines:
        text = f"{identifier(line.description) or ''}|{line.reference_norm or ''}"
        starts.append(position)
        parts.append(text)
        position += len(text) + 1
    joined = "\n".join(parts)
    found: dict[int, set[int]] = {}
    for invoice in sorted(invoices, key=lambda item: item.id):
        number = prepare(invoice.number)
        if number is None:
            continue
        place = joined.find(number.norm)
        while place >= 0:
            index = bisect_right(starts, place) - 1
            line = lines[index]
            if finds(number, line.reference, is_reference=True) or finds(number, line.description):
                found.setdefault(line.id, set()).add(invoice.id)
            following = starts[index + 1] if index + 1 < len(starts) else len(joined)
            place = joined.find(number.norm, following)
    return {key: frozenset(value) for key, value in found.items()}


@lru_cache(maxsize=65536)
def name_similarity(name: str | None, other: str | None) -> float:
    """For two names, such as a counterparty and a supplier."""
    if not name or not other:
        return 0.0
    return supplier_similarity(_party(other), Description.of(name))


@lru_cache(maxsize=8192)
def _party(name: str) -> str | None:
    return party_name(name)


def contains_name(text: str, name: str) -> bool:
    """Whether a name the model gave is in the text, so that it can be trusted as a hint."""
    wanted = words(name)
    return bool(wanted) and _contains_phrase(words(text), wanted)


def names_any(description: str, suppliers: Iterable[str]) -> bool:
    """Whether the description contains the whole name of one of these suppliers (normalised)."""
    found = words(description)
    return bool(found) and any(
        (wanted := words(supplier)) and _contains_words(found, wanted) for supplier in suppliers
    )


def _contains_words(text: Sequence[str], phrase: Sequence[str]) -> bool:
    size = len(phrase)
    return any(tuple(text[index : index + size]) == tuple(phrase) for index in range(len(text)))
