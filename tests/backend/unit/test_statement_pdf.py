from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from app.pipelines.extraction import Extractor
from app.pipelines.ocr import PageReader
from app.pipelines.statement_pdf import USED_LLM, read_statement
from app.pipelines.types import (
    DateOrder,
    ExtractionAttempt,
    ExtractionFailedError,
    OcrEngine,
    StatementResult,
    TextSource,
)
from pipeline_support import PDF_MIME, FakeLlm, page, text_pdf

HEADINGS = "Date         Description             Reference       Debit      Credit     Balance"
STATEMENT = f"""\
Meridian Bank          Statement period 01/01/2026 to 31/01/2026
{HEADINGS}
01/01/2026   Opening balance                                                  500.00
13/01/2026   Card fee                TX1              5.00                    495.00
14/01/2026   Transfer from           TX2                       1,080.00     1,575.00
             Greenfield Trading
31/01/2026   Closing balance                                                1,575.00
"""
EXPECTED = [("2026-01-13", "DEBIT", 500, 49500), ("2026-01-14", "CREDIT", 108000, 157500)]


def read(
    *texts: str, order: DateOrder | None = None, llm: FakeLlm | None = None
) -> tuple[StatementResult, tuple[ExtractionAttempt, ...]]:
    """As from a scan, so that only the positions of the words count."""
    pages = [page(text, number, TextSource.OCR) for number, text in enumerate(texts, 1)]
    return read_statement(Path("unused.pdf"), pages, order, Extractor(llm or FakeLlm()))


def brief(result: StatementResult) -> list[tuple[str, str, int, int | None]]:
    return [
        (row.txn_date, row.direction, row.amount_minor, row.balance_minor) for row in result.rows
    ]


def test_positions() -> None:
    result, attempts = read(STATEMENT)
    assert brief(result) == EXPECTED
    assert result.rows[1].description == "Transfer from Greenfield Trading"
    assert result.rows[1].reference == "TX2"
    assert (result.skipped, result.issues, result.used_llm, attempts) == ((), (), False, ())


def test_table_goes_on_without_headings_on_the_next_page() -> None:
    second = "15/01/2026   Card fee                TX3              5.00                  1,570.00"
    first = "\n".join(STATEMENT.splitlines()[:-1])
    result, _ = read(first, second)
    assert [row.txn_date for row in result.rows] == ["2026-01-13", "2026-01-14", "2026-01-15"]
    assert result.issues == ()


def test_signed_amounts() -> None:
    text = """\
Date         Description               Amount     Balance
13/01/2026   Card fee                   -5.00      495.00
14/01/2026   Deposit                 1,080.00    1,575.00
"""
    assert brief(read(text)[0]) == EXPECTED


def test_directions_from_balances() -> None:
    """Amounts without a sign: the balance tells."""
    text = """\
Date         Description               Amount     Balance
12/01/2026   Opening balance                       500.00
13/01/2026   Card fee                    5.00      495.00
14/01/2026   Deposit                 1,080.00    1,575.00
"""
    assert brief(read(text)[0]) == EXPECTED


def test_missing_row_is_noticed() -> None:
    text = "\n".join(line for line in STATEMENT.splitlines() if "Card fee" not in line)
    assert read(text)[0].issues


@pytest.mark.parametrize("balance", ["1.575.00", "1,576.00"])
def test_misread_balance_is_noticed(balance: str) -> None:
    assert read(STATEMENT.replace("1,080.00     1,575.00", f"1,080.00     {balance}"))[0].issues


def test_unreadable_amount_is_reported() -> None:
    result, _ = read(STATEMENT.replace("          5.00    ", "        5.00.00 "))
    assert result.issues


def test_ambiguous_dates_are_not_guessed() -> None:
    text = STATEMENT
    for old, new in {"01/01": "01/02", "31/01": "05/02", "13/": "03/", "14/": "04/"}.items():
        text = text.replace(old, new)
    text = text.replace("03/01", "03/02").replace("04/01", "04/02")
    result, _ = read(text)
    assert result.issues
    assert not any(row.txn_date.startswith("2026-03") for row in result.rows)
    assert [row.txn_date for row in read(text, order=DateOrder.DMY)[0].rows] == [
        "2026-02-03",
        "2026-02-04",
    ]


def test_account_without_transactions() -> None:
    text = f"""\
{HEADINGS}
01/01/2026   Opening balance                                                  500.00
31/01/2026   Closing balance                                                  500.00
"""
    result, attempts = read(text)
    assert (result.rows, attempts) == ((), ())


# --- PDF files ---


def pdf_pages(path: Path) -> Any:
    reader = PageReader(OcrEngine.PADDLEOCR, "en", engines=[])
    return reader.read(path, PDF_MIME, path.parent / "pages", lambda *_: None)


def ruled_pdf(path: Path, rows: Sequence[Sequence[str]]) -> Path:
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle

    table = Table([list(row) for row in rows])
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, "black")]))
    SimpleDocTemplate(str(path), pagesize=A4).build([table])
    return path


def test_ruled_table(tmp_path: Path) -> None:
    path = ruled_pdf(
        tmp_path / "a.pdf",
        [
            ("Date", "Description", "Debit", "Credit", "Balance"),
            ("01/01/2026", "Opening balance", "", "", "500.00"),
            ("13/01/2026", "Card fee", "5.00", "", "495.00"),
            ("14/01/2026", "Transfer from\nGreenfield Trading", "", "1,080.00", "1,575.00"),
        ],
    )
    result, _ = read_statement(path, pdf_pages(path), None, Extractor(FakeLlm()))
    assert brief(result) == EXPECTED
    assert result.rows[1].description == "Transfer from Greenfield Trading"


def test_reference_that_touches_the_amount(tmp_path: Path) -> None:
    """The row used to disappear, because "INV-2026/00861,401.90" is no amount."""
    lines = [
        (40, "Date", 120, "Description", 300, "Reference", 370, "Debit", 430, "Credit"),
        (40, "13/01/2026", 120, "Card fee", 300, "TX1", 370, "5.00", 0, ""),
        (40, "14/01/2026", 120, "Northwind", 300, "INV-2026/0086", 366.2, "1,401.90", 0, ""),
        (40, "15/01/2026", 120, "Paper", 300, "TX3", 366.2, "2,000.00", 0, ""),
        (40, "16/01/2026", 120, "Deposit", 300, "TX4", 0, "", 430, "9.00"),
    ]
    content = [
        (line[at], 700 - 20 * index, line[at + 1])
        for index, line in enumerate(lines)
        for at in range(0, len(line), 2)
        if line[at + 1]
    ]
    path = text_pdf(tmp_path / "a.pdf", content)  # type: ignore[arg-type]
    result, _ = read_statement(path, pdf_pages(path), None, Extractor(FakeLlm()))
    assert [row.amount_minor for row in result.rows] == [500, 140190, 200000, 900]
    assert result.rows[1].reference == "INV-2026/0086"


# --- The model as the last resort ---

PROSE = """\
05/01/2026 Transfer Northwind Supplies 1,080.00 out, leaves 8,920.00
15/01/2026 Deposit Greenfield Trading 2,500.00 in, leaves 11,420.00
"""


def transaction(**values: Any) -> dict[str, Any]:
    empty = {"debit": None, "credit": None, "amount": None, "balance": None}
    return empty | values


def test_model_rows_are_checked() -> None:
    answer = {
        "transactions": [
            transaction(
                date="05/01/2026",
                description="Transfer Northwind Supplies",
                debit=1080,
                balance=8920,
            ),
            transaction(
                date="15/01/2026",
                description="Deposit Greenfield Trading",
                credit=2500,
                balance=11420,
            ),
            transaction(date="16/01/2026", description="Invented", debit=77.77),
        ]
    }
    result, attempts = read(PROSE, llm=FakeLlm(answer), order=DateOrder.DMY)
    assert brief(result) == [
        ("2026-01-05", "DEBIT", 108000, 892000),
        ("2026-01-15", "CREDIT", 250000, 1142000),
    ]
    assert result.used_llm
    assert USED_LLM in result.issues
    assert any(
        issue.startswith("1 row(s) given by the AI were left out") for issue in result.issues
    )
    assert len(attempts) == 1


def test_model_fails() -> None:
    with pytest.raises(ExtractionFailedError) as caught:
        read(PROSE, llm=FakeLlm("x", "x", "x"))
    assert caught.value.code == "SCHEMA_ERROR"
    assert len(caught.value.attempts) == 3


# --- Other ways to print a statement ---


def test_dates_without_a_year_across_new_year() -> None:
    text = """\
Statement period 15 December 2025 to 14 January 2026
Date     Description                 Debit      Credit     Balance
30 Dec   Card fee                     5.00                  495.00
02 Jan   Deposit                                 5.00       500.00
"""
    assert [row.txn_date for row in read(text)[0].rows] == ["2025-12-30", "2026-01-02"]


def test_dates_without_any_year() -> None:
    text = """\
Date     Description                 Debit      Credit     Balance
30 Dec   Card fee                     5.00                  495.00
"""
    result, _ = read(text)
    assert result.rows == ()
    assert "has no year" in result.issues[0]


def test_overdrawn_balances_and_marked_amounts() -> None:
    text = """\
Date         Description               Amount      Balance
13/01/2026   Card fee                 5.00 DR    100.00 DR
14/01/2026   Deposit                150.00 CR     50.00 CR
"""
    result, _ = read(text)
    assert brief(result) == [
        ("2026-01-13", "DEBIT", 500, -10000),
        ("2026-01-14", "CREDIT", 15000, 5000),
    ]
    assert result.issues == ()


def test_headings_over_two_lines_and_dates_printed_once_a_day() -> None:
    text = """\
Transaction  Description               Money       Money      Account
Date                                   Out         In         Balance
13/01/2026   Card fee                    5.00                  495.00
             Deposit                                 5.00      500.00
"""
    assert [(day, kind) for day, kind, *_ in brief(read(text)[0])] == [
        ("2026-01-13", "DEBIT"),
        ("2026-01-13", "CREDIT"),
    ]


def test_order_of_the_batch_that_does_not_fit() -> None:
    result, _ = read(STATEMENT, order=DateOrder.MDY)
    assert brief(result) == EXPECTED
    assert "They were read as day/month." in result.issues[0]


def test_unclear_direction_is_not_guessed() -> None:
    text = """\
Date         Description               Amount     Reference
13/01/2026   Card fee                    5.00     TX1
"""
    result, _ = read(text)
    assert result.rows == ()
    assert "money in or money out" in result.issues[0]


# --- Findings of the independent test ---

COLUMNS = "Date         Description                      Debit      Credit     Balance"


def table(*lines: str, above: str = "Meridian Bank") -> str:
    return "\n".join([above, COLUMNS, *lines])


def test_payments_that_mention_a_balance_or_total() -> None:
    result, _ = read(
        table(
            "05/01/2026   Card fee                         60.00                 940.00",
            "13/01/2026   FINAL BALANCE INV-0042          500.00                 440.00",
            "14/01/2026   Previous balance Acme            40.00                 400.00",
            "15/01/2026   Total Energies                   10.00                 390.00",
        )
    )
    assert [row.amount_minor for row in result.rows] == [6000, 50000, 4000, 1000]
    assert (result.issues, result.opening_minor, result.closing_minor) == ((), None, None)


def test_amounts_without_a_date_are_reported() -> None:
    result, _ = read(
        table(
            "13/01/2026   Card fee                         60.00",
            "             Total Fitness                    30.00",
            "14/01/2026   Deposit                                      20.00",
            "             Total                            60.00       20.00",
            "             Late payment                      7.00",
        )
    )
    assert len(result.rows) == 2
    assert len(result.skipped) == 2
    assert "Total Fitness" in result.skipped[0].reason
    assert "Late payment" in result.skipped[1].reason
    assert result.issues


def test_dated_closing_line_with_an_amount() -> None:
    lines = [
        "13/01/2026   Card fee                         60.00                 940.00",
        "14/01/2026   Final balance                    30.00",
    ]
    result, _ = read(table(*lines))
    assert len(result.rows) == 1
    assert any("left out as a balance" in issue for issue in result.issues)


def test_negative_debit_is_a_reversal() -> None:
    result, _ = read(
        table(
            "13/01/2026   Card fee                         60.00                 940.00",
            "14/01/2026   Reversal                        -60.00               1,000.00",
            "15/01/2026   Card fee                         10.00                 990.00",
        )
    )
    assert [row.direction for row in result.rows] == ["DEBIT", "CREDIT", "DEBIT"]
    assert result.issues == ()


def test_all_debits_printed_with_a_minus() -> None:
    result, _ = read(
        table(
            "13/01/2026   Card fee                        -60.00                 940.00",
            "14/01/2026   Card fee                        -40.00                 900.00",
        )
    )
    assert [row.direction for row in result.rows] == ["DEBIT", "DEBIT"]
    assert result.issues == ()


def test_debit_and_credit_in_one_row() -> None:
    result, _ = read(
        table(
            "13/01/2026   Card fee                         60.00        5.00",
            "14/01/2026   Deposit                                      20.00",
        )
    )
    assert len(result.rows) == 1
    assert "Both debit and credit" in result.skipped[0].reason
    assert result.issues


@pytest.mark.parametrize(
    ("above", "heading", "amount", "expected"),
    [
        ("Account currency: EUR   IBAN 123", "Debit      ", "60.00", "EUR"),
        ("All amounts are in SGD", "Debit      ", "60.00", "SGD"),
        ("Currency: $", "Debit      ", "60.00", None),
        ("Account 001-2233 USD", "Debit      ", "60.00", "USD"),
        ("Meridian Bank", "Debit (EUR)", "60.00", "EUR"),
        ("Meridian Bank", "Debit      ", "60.00", None),
    ],
)
def test_currency_of_a_statement(
    above: str, heading: str, amount: str, expected: str | None
) -> None:
    text = f"""\
{above}
Date         Description                      {heading}      Credit
13/01/2026   Card fee                         {amount}
14/01/2026   Deposit                                         20.00
"""
    result, _ = read(text)
    assert result.rows[0].currency == expected
    assert result.issues == ()


def test_currency_in_a_description_is_not_the_currency_of_the_account() -> None:
    line = "13/01/2026   Card fee EUR purchase            60.00"
    assert read(table(line))[0].rows[0].currency is None


def test_statement_with_two_currencies() -> None:
    line = "13/01/2026   Card fee                         60.00"
    for above in ("Currency: EUR\nCurrency: USD", "Account 001 USD   Rates for EUR on request"):
        result, _ = read(table(line, above=above))
        assert any("several currencies" in issue for issue in result.issues)
    result, _ = read(table(line.replace(" 60", "RM60"), above="Currency: EUR"))
    assert result.rows[0].currency == "MYR"
    assert any("several currencies" in issue for issue in result.issues)


def test_balances_at_the_turn_of_a_page() -> None:
    first = table(
        "             Opening balance                                      1,000.00",
        "13/01/2026   Card fee                         60.00                 940.00",
        "             Balance carried forward                                940.00",
    )
    second = table(
        "             Balance brought forward                                940.00",
        "14/01/2026   Card fee                         40.00                 900.00",
        "             Closing balance                                        900.00",
    )
    result, _ = read(first, second)
    assert (len(result.rows), result.issues) == (2, ())
    assert (result.opening_minor, result.closing_minor) == (100000, 90000)
    # The same without any other balance.
    first = "\n".join(line for line in first.splitlines() if "Opening" not in line)
    second = "\n".join(line for line in second.splitlines() if "Closing" not in line)
    result, _ = read(first, second)
    assert (len(result.rows), result.issues) == (2, ())


def test_amounts_without_cents() -> None:
    result, _ = read(
        table(
            "13/01/2026   Transfer 5 of 7                  6,000                94,000",
            "14/01/2026   Deposit                                      4,000    98,000",
            above="Currency: JPY",
        )
    )
    assert brief(result) == [
        ("2026-01-13", "DEBIT", 600000, 9400000),
        ("2026-01-14", "CREDIT", 400000, 9800000),
    ]
    assert result.rows[0].description == "Transfer 5 of 7"
    assert result.rows[0].currency == "JPY"
    assert result.issues == ()


def test_three_decimals_are_reported() -> None:
    result, _ = read(
        table(
            "13/01/2026   Card fee                         60.500",
            "14/01/2026   Deposit                                      20.00",
        )
    )
    assert len(result.rows) == 1
    assert result.issues


def test_dates_that_may_start_with_the_year() -> None:
    line = "26/01/05     Card fee                         60.00"
    result, _ = read(table(line))
    assert result.rows == ()
    assert "start with the year" in result.issues[0]
