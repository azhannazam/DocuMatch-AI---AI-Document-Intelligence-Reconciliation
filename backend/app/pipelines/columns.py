"""Column headings of bank statements and transaction listings."""

import re

from app.pipelines.normalise import CURRENCIES, CURRENCY_NAME_WORDS, find_dates

DATE_TARGETS = frozenset({"txn_date", "value_date"})
MONEY_TARGETS = frozenset({"debit", "credit", "amount", "balance"})

# The most specific heading first: it wins when a file has several for the same target.
SYNONYMS: dict[str, tuple[str, ...]] = {
    "txn_date": (
        "transaction date",
        "txn date",
        "trans date",
        "tran date",
        "date",
        "posting date",
        "post date",
        "posted date",
        "date posted",
        "booking date",
        "entry date",
        "payment date",
        "posted",
    ),
    "value_date": ("value date", "val date", "effective date"),
    "description": (
        "description",
        "transaction description",
        "transaction details",
        "transaction particulars",
        "description of transaction",
        "payment details",
        "details",
        "narrative",
        "narration",
        "particulars",
        "memo",
        "remarks",
        "transaction",
        "transactions",
        "payee",
        "merchant",
        "counterparty",
        "beneficiary",
    ),
    "reference": (
        "reference",
        "reference no",
        "reference number",
        "transaction reference",
        "bank reference",
        "ref",
        "ref no",
        "ref number",
        "cheque no",
        "cheque number",
        "cheque",
        "check no",
        "check number",
        "chq no",
        "chq",
        "transaction id",
        "document no",
        "doc no",
        "voucher no",
    ),
    "debit": (
        "debit",
        "debits",
        "debit amount",
        "debit amt",
        "withdrawal",
        "withdrawals",
        "withdrawal amount",
        "withdrawal amt",
        "paid out",
        "money out",
        "amount out",
        "out",
        "payments",
        "dr",
    ),
    "credit": (
        "credit",
        "credits",
        "credit amount",
        "credit amt",
        "deposit",
        "deposits",
        "deposit amount",
        "deposit amt",
        "paid in",
        "money in",
        "amount in",
        "in",
        "receipts",
        "cr",
    ),
    "amount": (
        "amount",
        "transaction amount",
        "txn amount",
        "amt",
        "payment amount",
        "amount paid",
        "net amount",
        "value",
    ),
    "type": (
        "type",
        "transaction type",
        "txn type",
        "dr cr",
        "cr dr",
        "debit credit",
        "credit debit",
        "d c",
        "c d",
        "indicator",
        "dr cr indicator",
    ),
    "balance": (
        "balance",
        "running balance",
        "running bal",
        "bal",
        "account balance",
        "available balance",
        "closing balance",
        "balance amount",
        "ledger balance",
    ),
}
_TARGETS = {phrase: target for target, phrases in SYNONYMS.items() for phrase in phrases}

# Kept apart from the targets: nobody has to choose this column.
_CURRENCY_WORDS = frozenset({"currency", "ccy", "curr", "currencies"})
_NOT_A_CURRENCY = frozenset({"amount", "rate", "conversion", "fee", "value", "balance"})

FLOW_TARGETS = frozenset({"debit", "credit", "amount"})

OPENING = re.compile(
    r"(?i)\b(?:opening|beginning|previous|start|starting) balance\b"
    r"|\bbalance (?:brought (?:forward|down)|b/?[fd]|forward)\b|^\s*(?:brought forward|b/f)\b"
)
CLOSING = re.compile(
    r"(?i)\b(?:closing|end|ending|final) balance\b"
    r"|\bbalance (?:carried (?:forward|down)|c/?[fd])\b|^\s*(?:carried forward|c/f)\b"
)
TOTAL = re.compile(r"(?i)^\s*(?:grand |sub[- ]?)?totals?\b")
# Printed at the turn of a page. These are only the first and last balance of the whole list when
# no transactions stand before or after them.
FORWARD = re.compile(r"(?i)\bforward\b|\b[bc]/?f\b")
# Words that may surround "opening balance" or "total" without making it a transaction.
_AROUND_SUMMARIES = """
    a account all amount amounts and as at available balance balances book brought by c carried
    cleared closing credit credits current date day debit debits deposit deposits down end ending
    entries f b d bf cf bd cd final for forward from grand in is items ledger money month movement
    no number of on opening out page paid payments per period receipts start statement sub
    subtotal the this to total totals transactions turnover until withdrawal withdrawals year your
    beginning previous starting rm dr cr
    """
_SUMMARY_WORDS = frozenset(_AROUND_SUMMARIES.split())


def summary_kind(text: str) -> str | None:
    """ "opening", "closing" or "total" when the text says nothing else.

    "Closing balance 31 Jan 2026" is one, "Final balance INV-42 Northwind" and "Total Energies"
    are payments.
    """
    kind = mentioned_summary(text)
    if kind is None:
        return None
    rest = text
    for date in reversed(list(find_dates(text, yearless=True))):
        rest = f"{rest[: date.start]} {rest[date.end :]}"
    words = re.findall(r"[^\W_]+", rest)
    others = [
        word
        for word in words
        if word.casefold() not in _SUMMARY_WORDS
        and word.upper() not in CURRENCIES
        and not word.isdigit()
        and not _MONTH_WORD.fullmatch(word)
    ]
    return None if others else kind


_MONTH_WORD = re.compile(
    r"(?i)jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
)


def mentioned_summary(text: str) -> str | None:
    """The same, also when it is only a part of the text."""
    if OPENING.search(text):
        return "opening"
    if CLOSING.search(text):
        return "closing"
    return "total" if TOTAL.search(text) else None


def normalise_heading(text: str) -> str:
    """Amount (MYR) -> amount, Debit in euros -> debit"""
    plain = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", text)
    words = re.findall(r"[^\W_]+", plain)
    kept = [
        word
        for word in words
        if word.upper() not in CURRENCIES | {"RM", "RMB"}
        and word.casefold() not in CURRENCY_NAME_WORDS
    ]
    if len(kept) < len(words) and len(kept) > 1 and kept[-1].casefold() == "in":
        kept.pop()
    return " ".join(kept).casefold()


def heading_target(text: str) -> str | None:
    """What a column with this heading holds, or None when it is not a known heading."""
    return _TARGETS.get(normalise_heading(text))


_NOT_DONE = re.compile(r"(?i)\b(?:declined|failed|rejected|cancell?ed|pending|void(?:ed)?)\b")


def is_status_heading(text: str) -> bool:
    return normalise_heading(text) in {"status", "state", "transaction status"}


def says_not_done(status: str) -> bool:
    """Whether the money did not move, or not yet."""
    return _NOT_DONE.search(status) is not None


def is_currency_heading(text: str) -> bool:
    """Also "Payment currency", but not "Currency rate"."""
    words = set(normalise_heading(text).split())
    return bool(words & _CURRENCY_WORDS) and not words & _NOT_A_CURRENCY


def heading_rank(target: str, text: str) -> int:
    """Lower is more specific."""
    return SYNONYMS[target].index(normalise_heading(text))
