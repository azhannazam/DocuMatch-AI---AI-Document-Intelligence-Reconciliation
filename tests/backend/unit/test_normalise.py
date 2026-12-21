import random
from datetime import date

import pytest

from app.pipelines.normalise import (
    amount_to_minor,
    currency_marks,
    find_dates,
    identifier,
    minor_to_text,
    parse_date,
    party_name,
    split_marker,
    uses_decimal_comma,
)
from app.pipelines.types import DateOrder

TODAY = date(2026, 6, 1)
DMY, MDY = DateOrder.DMY, DateOrder.MDY


@pytest.mark.parametrize("text", ["INV-2026/0042", "inv 2026 0042", "INV20260042", "Inv.2026-0042"])
def test_identifier(text: str) -> None:
    assert identifier(text) == "INV20260042"


def test_nothing_gives_none() -> None:
    for function in (identifier, party_name, amount_to_minor):
        assert function(None) is None
        assert function(" - ") is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Northwind Supplies Ltd.", "northwind supplies"),
        ("NORTHWIND SUPPLIES LIMITED", "northwind supplies"),
        ("Bluebird  Office-Furniture Sdn. Bhd.", "bluebird office furniture"),
        ("Tanager Pte Ltd", "tanager"),
        ("Halcyon L.L.C.", "halcyon"),
        ("Company House Foods", "company house foods"),
        ("Limited", "limited"),
    ],
)
def test_party_name(text: str, expected: str) -> None:
    assert party_name(text) == expected


@pytest.mark.parametrize(
    ("text", "minor"),
    [
        ("1,234.50", 123450),
        ("1234.5", 123450),
        ("0.10", 10),
        (".50", 50),
        ("$7,045.00", 704500),
        ("RM 1,080.00", 108000),
        ("USD1080", 108000),
        ("1080.00 USD", 108000),
        ("12,34,567.00", 123456700),
        ("1 234.50", 123450),
        ("-5.00", -500),
        ("5.00-", -500),
        ("\u22125.00", -500),
        ("(1,234.50)", -123450),
        ("($5.00)", -500),
        ("12.5000", 1250),
        ("999999999999.99", 99999999999999),
    ],
)
def test_amounts(text: str, minor: int) -> None:
    assert amount_to_minor(text) == minor


@pytest.mark.parametrize(
    "text",
    [
        "1.234,50",
        "1234,5",
        "1,23",
        "1.234",  # A thousand, to half of the world.
        "10.005",
        "12.3456",
        "1,2345.00",
        "(5.00",
        "-(5.00)",
        "--5.00",
        "go.1080.00 USD",
        "5.00 6.00",
        "",
        "abc",
        "NaN",
        "1e5",
        "9" * 30,
    ],
)
def test_unclear_amounts_are_refused(text: str) -> None:
    assert amount_to_minor(text) is None


def test_money_survives_a_round_trip() -> None:
    numbers = random.Random(1)  # noqa: S311
    values = [0, 1, 9, 10, 99, 100, -1, *(numbers.randint(-(10**14), 10**14) for _ in range(5000))]
    for minor in values:
        assert amount_to_minor(minor_to_text(minor)) == minor
        assert (
            amount_to_minor(
                f"{'-' if minor < 0 else ''}{abs(minor) // 100:,}.{abs(minor) % 100:02d}"
            )
            == minor
        )


def test_decimal_comma() -> None:
    assert uses_decimal_comma("1.234,50")
    assert uses_decimal_comma("12,5")
    assert not uses_decimal_comma("1,234.50")
    assert not uses_decimal_comma("1,234")


def test_markers() -> None:
    assert split_marker("500.00 DR") == ("500.00", "DR")
    assert split_marker("500.00CR") == ("500.00", "CR")
    assert split_marker("500.00 D") == ("500.00", "DR")
    assert split_marker("500.00") == ("500.00", None)


@pytest.mark.parametrize(
    "text",
    [
        "2026-01-08",
        "2026/1/8",
        "08 Jan 2026",
        "8 January 2026",
        "8th January, 2026",
        "08-Jan-26",
        "08JAN2026",
        "January 8, 2026",
        "Jan. 8th 2026",
        "Invoice date: 08 Jan 2026",
    ],
)
def test_clear_dates(text: str) -> None:
    for order in (None, DMY, MDY):
        assert parse_date(text, order, today=TODAY) == ("2026-01-08", None)


def test_order_of_day_and_month() -> None:
    assert parse_date("03/04/2026", DMY, today=TODAY) == ("2026-04-03", None)
    assert parse_date("03/04/2026", MDY, today=TODAY) == ("2026-03-04", None)
    value, reason = parse_date("03/04/2026", None, today=TODAY)
    assert value is None
    assert reason is not None
    assert "either way" in reason
    # Only one reading exists, or both are the same.
    assert parse_date("25.04.2026", None, today=TODAY) == ("2026-04-25", None)
    assert parse_date("04/25/26", DMY, today=TODAY) == ("2026-04-25", None)
    assert parse_date("04/04/2026", None, today=TODAY) == ("2026-04-04", None)


@pytest.mark.parametrize(
    "text",
    ["", "soon", "31/02/2026", "45/45/2026", "08 Jan 1999", "08 Jan 2028", "1 Jan 2026 2 Jan 2026"],
)
def test_impossible_dates_give_a_reason(text: str) -> None:
    value, reason = parse_date(text, DMY, today=TODAY)
    assert value is None
    assert reason


def test_dates_inside_text() -> None:
    assert [d.text for d in find_dates("from 1 Mar 2026 to 31/03/2026")] == [
        "1 Mar 2026",
        "31/03/2026",
    ]
    assert not list(find_dates("INV-2026/01/08 10.00 1.2.3.4 tel 01-02-034455"))
    assert not list(find_dates("05 JAN"))
    assert [d.text for d in find_dates("05 JAN CHEQUE", yearless=True)] == ["05 JAN"]


def test_currencies() -> None:
    def codes(text: str) -> list[str]:
        return [code for code, _, _ in currency_marks(text)]

    assert codes("Total USD 5.00") == ["USD"]
    assert codes("S$5.00 RM5.00 \u20ac5") == ["SGD", "MYR", "EUR"]
    assert codes("$5.00") == ["$"]
    assert codes("THE ALL FORM PURCHASED") == []
