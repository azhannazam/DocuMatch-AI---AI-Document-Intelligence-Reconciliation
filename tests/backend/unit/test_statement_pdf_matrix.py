"""Every way to print signs and currencies, in PDF statements and in spreadsheets: right, or
flagged. Clear ones must pass without a person.
"""

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from itertools import product
from pathlib import Path

import openpyxl
import pytest

from app.pipelines.extraction import Extractor
from app.pipelines.statement_pdf import read_statement
from app.pipelines.tabular import CSV_MIME, import_rows, read_sheets, suggest_mapping
from app.pipelines.types import TextSource, TransactionRow
from pipeline_support import FakeLlm, page

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# What was read, and whether a person has to look at it.
Outcome = tuple[Sequence[TransactionRow], bool]
Table = list[list[str]]
WIDTHS = {"Description": 34}


def from_pdf(table: Table, above: str = "Meridian Bank", below: str = "") -> Outcome:
    width = 14
    places = [0]
    for heading in table[0]:
        places.append(places[-1] + max(WIDTHS.get(heading, width), len(heading) + 3))
    lines = []
    for row in table:
        line = ""
        for place, cell in zip(places, row, strict=False):
            line = line.ljust(place) + cell
        lines.append(line)
    text = "\n".join([above, *lines, below])
    extractor = Extractor(FakeLlm(*[RuntimeError("The model was asked.")] * 3))
    pages = [page(text, 1, TextSource.OCR)]
    result, _ = read_statement(Path("unused.pdf"), pages, None, extractor)
    return result.rows, bool(result.issues)


def from_csv(path: Path, table: Table, above: str = "Meridian Bank", below: str = "") -> Outcome:
    rows = [[above], *table, *([["", below]] if below else [])]
    path.write_text("\n".join(",".join(f'"{cell}"' for cell in row) for row in rows), "utf-8")
    sheet = read_sheets(path, CSV_MIME)[0]
    mapping, unclear = suggest_mapping(sheet, None)
    if unclear or mapping is None:
        return (), True
    result = import_rows(sheet, mapping)
    return result.rows, bool(result.issues)


@pytest.fixture(params=["pdf", "csv"])
def read(request: pytest.FixtureRequest, tmp_path: Path) -> Callable[..., Outcome]:
    if request.param == "pdf":
        return from_pdf
    return lambda *args, **more: from_csv(tmp_path / "bank.csv", *args, **more)


# --- Signs ---


@dataclass(frozen=True)
class Payment:
    """Negative for money going out. A reversal is printed on the side of what it takes back."""

    change: int
    is_reversal: bool = False

    @property
    def side(self) -> str:
        return "debit" if (self.change < 0) != self.is_reversal else "credit"


def money(value: int) -> str:
    return f"{value:.2f}"


def _in_columns(cells: Callable[[Payment], str]) -> Callable[[Payment], list[str]]:
    return lambda each: [cells(each), ""] if each.side == "debit" else ["", cells(each)]


def _mark(change: int) -> str:
    return "DR" if change < 0 else "CR"


Style = tuple[list[str], Callable[[Payment], list[str]]]
COLUMNS, AMOUNT = ["Debit", "Credit"], ["Amount"]


def _with_reversal(sign: int) -> Callable[[Payment], str]:
    """``sign`` is that of ordinary debits."""

    def cell(each: Payment) -> str:
        usual = sign if each.side == "debit" else 1
        return money(abs(each.change) * usual * (-1 if each.is_reversal else 1))

    return cell


STYLES: dict[str, Style] = {
    "columns": (COLUMNS, _in_columns(_with_reversal(1))),
    "debits with a minus": (COLUMNS, _in_columns(_with_reversal(-1))),
    "columns and markers": (
        COLUMNS,
        _in_columns(lambda each: f"{money(abs(each.change))} {_mark(each.change)}"),
    ),
    "bank signs": (AMOUNT, lambda each: [money(each.change)]),
    "card signs": (AMOUNT, lambda each: [money(-each.change)]),
    "no signs": (AMOUNT, lambda each: [money(abs(each.change))]),
    "CR and DR": (AMOUNT, lambda each: [f"{money(abs(each.change))} {_mark(each.change)}"]),
    "only CR": (
        AMOUNT,
        lambda each: [money(abs(each.change)) + (" CR" if each.change > 0 else "")],
    ),
    "only DR": (
        AMOUNT,
        lambda each: [money(abs(each.change)) + (" DR" if each.change < 0 else "")],
    ),
    "type": (
        [*AMOUNT, "Type"],
        lambda each: [money(abs(each.change)), "Debit" if each.change < 0 else "Credit"],
    ),
    "type and bank signs": (
        [*AMOUNT, "Type"],
        lambda each: [money(each.change), "Debit" if each.change < 0 else "Credit"],
    ),
}
LISTS = {
    "mixed": [Payment(-60), Payment(5), Payment(-20), Payment(-30), Payment(100)],
    "equal amounts": [Payment(-50), Payment(50), Payment(-50), Payment(-50)],
    "only out": [Payment(-60), Payment(-20)],
    "only in": [Payment(60), Payment(20)],
    "one": [Payment(-60)],
    "tie": [Payment(-60), Payment(5, True), Payment(100)],
    "one reversal": [Payment(-60), Payment(-20), Payment(5, True), Payment(-30), Payment(9)],
    "chargeback": [Payment(-60), Payment(70), Payment(40), Payment(-30, True)],
}
# Every list with these is clear without a balance, except where a reversal ties.
CLEAR = {"columns", "CR and DR", "columns and markers", "type", "type and bank signs"}
# Decided: amounts that are all negative are money going out. This misreads a card statement that
# holds nothing but payments to the card, and nothing in it could tell.
IMPOSSIBLE = {("card signs", "only in", "none")}


def sign_cases() -> Iterator[tuple[str, str, str, Table]]:
    for style, name, balance in product(STYLES, LISTS, ("none", "each row", "newest first")):
        headings, cells = STYLES[style]
        rows, total = [], 1000
        for day, payment in enumerate(LISTS[name], 1):
            total += payment.change
            row = [f"2026-01-{day:02}", f"Payment {name}", *cells(payment)]
            rows.append([*row, money(total)] if balance != "none" else row)
        if balance == "newest first":
            rows.reverse()
        extra = ["Balance"] if balance != "none" else []
        yield style, name, balance, [["Date", "Description", *headings, *extra], *rows]


def test_direction_is_right_or_flagged(read: Callable[..., Outcome]) -> None:
    unflagged, needless, count = [], [], 0
    for style, name, balance, table in sign_cases():
        count += 1
        rows, flagged = read(table)
        found = [row.amount_minor * (1 if row.direction == "CREDIT" else -1) for row in rows]
        right = [payment.change * 100 for payment in LISTS[name]]
        if balance == "newest first":
            right.reverse()
        case = (style, name, balance)
        if found != right and not flagged and case not in IMPOSSIBLE:
            unflagged.append((case, found))
        has_reversal = any(payment.is_reversal for payment in LISTS[name])
        is_clear = style in CLEAR and not has_reversal
        proven = style in {"bank signs", "card signs"} and name == "mixed" and balance != "none"
        if flagged and (is_clear or proven):
            needless.append(case)
    assert count == len(STYLES) * len(LISTS) * 3
    assert (unflagged, needless) == ([], [])


@pytest.mark.parametrize("cells", [("20.00 CR", ""), ("", "20.00 DR"), ("-20.00 DR", "")])
def test_markers_against_their_column(read: Callable[..., Outcome], cells: tuple[str, str]) -> None:
    table = [["Date", "Description", *COLUMNS, "Balance"]]
    table += [["2026-01-05", "Fee", "60.00", "", ""], ["2026-01-06", "Deposit", "", "7.00", ""]]
    table.append(["2026-01-07", "Other", *cells, ""])
    assert read(table)[1]


# --- Card accounts, whose balance is what is owed ---

CARD_TITLES = ["Meridian Credit Card", "Meridian Card", "Credit limit 5,000.00", "Meridian Bank"]
THANKS = ["Payment received", "PAYMENT RECEIVED - THANK YOU", "Autopay payment thank you"]


@pytest.mark.parametrize("newest_first", [True, False])
@pytest.mark.parametrize("signed", [True, False])
def test_card_balances_are_not_taken_for_bank_balances(
    read: Callable[..., Outcome], signed: bool, newest_first: bool
) -> None:
    for title, thanks in product(CARD_TITLES, [*THANKS, "Transfer 123"]):
        rows = [
            ["2026-01-15", "Staples", "60.00", "160.00"],
            ["2026-01-16", thanks, "-100.00" if signed else "100.00", "60.00"],
            ["2026-01-17", "Uber", "20.00", "80.00"],
        ]
        heading = ["Date", "Description", "Amount", "Balance"]
        has_evidence = title != "Meridian Bank" or (signed and thanks in THANKS)
        if has_evidence:
            found = read([heading, *(rows[::-1] if newest_first else rows)], above=title)
            assert found[1], (title, thanks)


@pytest.mark.parametrize("above", ["Meridian Bank", "Business current account and debit card"])
def test_bank_balances_need_no_review(read: Callable[..., Outcome], above: str) -> None:
    table = [
        ["Date", "Description", "Amount", "Balance"],
        ["2026-01-15", "Payment received Acme", "60.00", "160.00"],
        ["2026-01-16", "Card payment Staples", "-100.00", "60.00"],
        ["2026-01-17", "Payment to Uber", "-20.00", "40.00"],
    ]
    rows, flagged = read(table, above=above)
    assert ([row.direction for row in rows], flagged) == (["CREDIT", "DEBIT", "DEBIT"], False)


@pytest.mark.parametrize("balance", ["Balance", "Running Bal.", "Running balance"])
def test_start_and_end_balance(read: Callable[..., Outcome], balance: str) -> None:
    table = [
        ["Date", "Description", "Money out", "Money in", balance],
        ["2026-01-01", "Start balance", "", "", "1,000.00"],
        ["2026-01-15", "Staples", "60.00", "", "940.00"],
        ["2026-01-31", "End balance", "", "", "940.00"],
    ]
    rows, flagged = read(table)
    assert ([row.balance_minor for row in rows], flagged) == ([94000], False)


# --- Currencies ---

NAMED: list[tuple[str, str | None]] = [
    ("USD", "USD"),
    ("EUR", "EUR"),
    ("Euro", "EUR"),
    ("\u20ac", "EUR"),
    ("US Dollars", "USD"),
    ("Ringgit", "MYR"),
    ("RM", "MYR"),
    ("Pound Sterling", "GBP"),
    ("PLN", "PLN"),
    ("z\u0142", "PLN"),
    ("Swiss francs", "CHF"),
    # Not known, or not clear.
    ("\u00a5", None),
    ("Yen", "JPY"),
    ("Rupees", None),
]
PLACES: dict[str, Callable[[Table, str], dict[str, str]]] = {
    "label": lambda table, name: {"above": f"Currency: {name}"},
    "account label": lambda table, name: {"above": f"Account currency: {name}"},
    "account": lambda table, name: {"above": f"{name} account 12345"},
    "account in": lambda table, name: {"above": f"Statement of your account in {name}"},
    "closing balance": lambda table, name: {"below": f"Closing balance {name}"},
    "debit heading": lambda table, name: _heading(table, 2, name),
    "balance heading": lambda table, name: _heading(table, 4, name),
}


def _heading(table: Table, column: int, name: str) -> dict[str, str]:
    table[0][column] += f" ({name})"
    return {}


def small_table() -> Table:
    return [
        ["Date", "Description", "Debit", "Credit", "Balance"],
        ["2026-01-05", "Card fee GBP 4.00", "60.00", "", "940.00"],
        ["2026-01-06", "Purchase", "40.00", "", "900.00"],
    ]


def is_wrong(outcome: Outcome, expected: str | None) -> bool:
    """Whether a currency is missing or wrong and nobody is told."""
    rows, flagged = outcome
    if expected is None:
        return not flagged
    return flagged or [row.currency for row in rows] != [expected] * 2


def test_currency_is_found_or_flagged(read: Callable[..., Outcome]) -> None:
    wrong = []
    for place, (name, expected) in product(PLACES, NAMED):
        table = small_table()
        more = PLACES[place](table, name)
        if place == "closing balance":
            table.append(["", more.pop("below"), "", "", "900.00"])
        if is_wrong(read(table, **more), expected):
            wrong.append((place, name))
    assert wrong == []


def test_currency_beside_the_amounts(read: Callable[..., Outcome]) -> None:
    wrong = []
    signs = [each for each in NAMED if " " not in each[0] and each[0] not in {"Rupees"}]
    signs += [("kr", None), ("S$", "SGD")]
    for (name, expected), before, columns in product(signs, (True, False), ((2, 4), (2,), (4,))):
        if name in {"Euro", "Yen", "Ringgit"}:
            continue
        table = small_table()
        for row, column in product(table[1:], columns):
            row[column] = f"{name} {row[column]}" if before else f"{row[column]} {name}"
        if is_wrong(read(table), expected):
            wrong.append((name, before, columns))
    assert wrong == []


@pytest.mark.parametrize("above", ["Meridian Bank", "Currency: $", "Account 12 (US$)"])
def test_dollars_need_no_review(read: Callable[..., Outcome], above: str) -> None:
    table = small_table()
    table[1][2] = "$60.00"
    rows, flagged = read(table, above=above)
    assert not flagged
    assert {row.currency for row in rows} <= {None, "USD"}


@pytest.mark.parametrize(
    "above",
    [
        "Accounts in USD and EUR",
        "Currency: Quatloo",
        "Currency: \u00a5",
        "USD account  GBP account",
    ],
)
def test_unclear_currencies_are_flagged(read: Callable[..., Outcome], above: str) -> None:
    assert read(small_table(), above=above)[1]


@pytest.mark.parametrize(
    ("heading", "name", "expected"),
    [
        *(
            (heading, *each)
            for heading in ("Payment currency", "Ccy", "Currency")
            for each in NAMED
        ),
        # Under another name, only codes tell that the column holds currencies.
        ("Devise", "EUR", "EUR"),
    ],
)
def test_currency_columns(tmp_path: Path, heading: str, name: str, expected: str | None) -> None:
    table = small_table()
    for row, cell in zip(table, (heading, name, name), strict=True):
        row.append(cell)
    assert not is_wrong(from_csv(tmp_path / "bank.csv", table), expected)


FORMATS = [
    "#,##0.00 [${}-407]",
    "[${}] #,##0.00",
    '"{}" #,##0.00',
    '#,##0.00\\ "{}"',
    "_-[${}-2]* #,##0.00_-;-[${}-2]* #,##0.00_-",
]


@pytest.mark.parametrize("number_format", FORMATS)
def test_currency_formats(tmp_path: Path, number_format: str) -> None:
    wrong = []
    for (name, expected), column in product(NAMED, "CE"):
        book = openpyxl.Workbook()
        for row in small_table():
            book.active.append(
                [
                    float(cell) if index > 1 and row[0][:2] == "20" and cell else cell
                    for index, cell in enumerate(row)
                ]
            )
        for line in (2, 3):
            book.active[f"{column}{line}"].number_format = number_format.replace("{}", name)
        path = tmp_path / "bank.xlsx"
        book.save(path)
        sheet = read_sheets(path, XLSX)[0]
        mapping, unclear = suggest_mapping(sheet, None)
        assert mapping is not None
        assert unclear == []
        result = import_rows(sheet, mapping)
        if is_wrong((result.rows, bool(result.issues)), expected):
            wrong.append((name, column, [row.currency for row in result.rows], result.issues))
    assert wrong == []
