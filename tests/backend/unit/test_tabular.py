from datetime import date, datetime
from pathlib import Path

import openpyxl
import pytest

from app.pipelines import tabular
from app.pipelines.tabular import (
    CSV_MIME,
    hidden_tables,
    import_rows,
    read_sheets,
    suggest_mapping,
)
from app.pipelines.types import (
    AmountStyle,
    ColumnMapping,
    DateOrder,
    PipelineError,
    Sheet,
    StatementResult,
)

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DMY = DateOrder.DMY

DEBIT_CREDIT = """\
Date,Description,Reference,Debit,Credit,Balance
02/01/2026,Card fee,TX1,5.00,,495.00
13/01/2026,"Deposit, Greenfield",TX2,,"1,080.00","1,575.00"
"""


def csv(tmp_path: Path, content: str | bytes) -> Sheet:
    path = tmp_path / "bank.csv"
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return read_sheets(path, CSV_MIME)[0]


def workbook(tmp_path: Path, *rows: tuple[object, ...]) -> Path:
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    path = tmp_path / "bank.xlsx"
    book.save(path)
    return path


def load(sheet: Sheet, order: DateOrder | None = None) -> tuple[StatementResult, ColumnMapping]:
    mapping, unclear = suggest_mapping(sheet, order)
    assert unclear == []
    assert mapping is not None
    return import_rows(sheet, mapping), mapping


def brief(result: StatementResult) -> list[tuple[str, str, int]]:
    return [(row.txn_date, row.direction, row.amount_minor) for row in result.rows]


EXPECTED = [("2026-01-02", "DEBIT", 500), ("2026-01-13", "CREDIT", 108000)]


# --- Styles of files ---


def test_debit_and_credit_columns(tmp_path: Path) -> None:
    result, mapping = load(csv(tmp_path, DEBIT_CREDIT))
    assert mapping.amount_style is AmountStyle.DEBIT_CREDIT_COLUMNS
    assert mapping.date_format == "%d/%m/%Y"
    assert brief(result) == EXPECTED
    assert result.rows[1].description == "Deposit, Greenfield"
    assert result.rows[1].reference == "TX2"
    assert result.rows[1].balance_minor == 157500
    assert (result.skipped, result.issues, result.used_llm) == ((), (), False)


@pytest.mark.parametrize(
    "text",
    [
        "Date;Description;Debit;Credit\n2026-01-02;Card fee;5.00;\n2026-01-13;Deposit;;1080.00\n",
        "Date\tDescription\tAmount\tBalance\n2 Jan 2026\tCard fee\t(5.00)\t95\n"
        "13 Jan 2026\tDeposit\t1,080.00\t1,175.00",
        "sep=|\nDate|Description|Amount|Balance\n02.01.2026|Card fee|5.00-|95\n"
        "13.01.2026|Deposit|1,080.00|1175\n",
        "Date,Description,Amount\n02/01/26,Card fee,5.00 DR\n13/01/26,Deposit,1080.00 CR\n",
        "Date,Description,Amount,Type\n02/01/2026,Fee,5.00,Debit\n13/01/2026,Dep,1080.00,Credit\n",
        "Date,Description,Amount,Balance\n02/01/2026,Fee,-5,95\n13/01/2026,Dep,1080,1175\n",
        # A card statement: positive amounts are spent, as the balance shows.
        "Date,Description,Amount,Balance\n02/01/2026,Fee,5,95\n13/01/2026,Dep,-1080,1175\n",
    ],
)
def test_other_styles(tmp_path: Path, text: str) -> None:
    result, _ = load(csv(tmp_path, text))
    assert brief(result) == EXPECTED
    assert result.issues == ()


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "cp1252"])
def test_encodings(tmp_path: Path, encoding: str) -> None:
    text = DEBIT_CREDIT.replace("Card fee", "Caf\u00e9")
    result, _ = load(csv(tmp_path, text.encode(encoding)))
    assert result.rows[0].description == "Caf\u00e9"


def test_title_block_above_the_headings(tmp_path: Path) -> None:
    title = "Meridian Bank,,,,,\nAccount,001-2233,,,,\n\nPeriod,January 2026,,,,\n"
    sheet = csv(tmp_path, title + DEBIT_CREDIT)
    assert sheet.header_row == 5
    assert sheet.rows[0][0] == 6
    assert brief(load(sheet)[0]) == EXPECTED


def test_signature_ignores_order_and_case(tmp_path: Path) -> None:
    first = csv(tmp_path, "Date,Description,Amount\n2026-01-02,x,1\n").header_signature
    second = csv(tmp_path, "AMOUNT,date,description\n1,2026-01-02,x\n").header_signature
    third = csv(tmp_path, "Amount,Date,Details\n1,2026-01-02,x\n").header_signature
    assert first == second != third
    assert len(first) == 64


def test_workbook(tmp_path: Path) -> None:
    path = workbook(
        tmp_path,
        ("Meridian Bank",),
        ("Date", "Description", "Debit", "Credit", "Balance"),
        (datetime(2026, 1, 2), "Card fee", 5, None, 495.00000000001),
        (date(2026, 1, 13), "Deposit", None, 1080.0, 1575),
    )
    (sheet,) = read_sheets(path, XLSX)
    assert sheet.header_row == 2
    result, mapping = load(sheet)
    assert mapping.date_format == "%Y-%m-%d"
    assert brief(result) == EXPECTED
    assert result.issues == ()


def test_sheets_with_transactions_come_first(tmp_path: Path) -> None:
    book = openpyxl.Workbook()
    book.active.title = "Notes"
    book.active.append(("Prepared by", "Accounts"))
    book.active.append(("Checked by", "Nobody"))
    sheet = book.create_sheet("January")
    sheet.append(("Date", "Description", "Amount"))
    sheet.append(("2026-01-02", "Fee", -5))
    hidden = book.create_sheet("Hidden")
    hidden.append(("Date", "Description", "Amount"))
    hidden.sheet_state = "hidden"
    book.save(tmp_path / "bank.xlsx")
    assert hidden_tables(tmp_path / "bank.xlsx", XLSX) == ("Hidden",)
    names = [each.name for each in read_sheets(tmp_path / "bank.xlsx", XLSX)]
    assert names == ["January", "Notes"]


def test_merged_dates_and_two_rows_of_headings(tmp_path: Path) -> None:
    path = workbook(
        tmp_path,
        ("Date", "Description", "Amount", None),
        (None, None, "Debit", "Credit"),
        ("13/01/2026", "One", 5, None),
        (None, "Two", None, 7),
    )
    book = openpyxl.load_workbook(path)
    book.active.merge_cells("A3:A4")
    book.save(path)
    result, _ = load(read_sheets(path, XLSX)[0])
    assert brief(result) == [("2026-01-13", "DEBIT", 500), ("2026-01-13", "CREDIT", 700)]


# --- What a person has to decide ---


def unclear(sheet: Sheet, order: DateOrder | None = None) -> list[str]:
    return suggest_mapping(sheet, order)[1]


def test_ambiguous_dates(tmp_path: Path) -> None:
    sheet = csv(tmp_path, "Date,Description,Amount\n03/04/2026,Fee,-5.00\n")
    mapping, problems = suggest_mapping(sheet, None)
    assert mapping is not None
    assert mapping.date_format == ""
    assert problems == [tabular.UNCLEAR_DATE_ORDER]
    assert load(sheet, DMY)[0].rows[0].txn_date == "2026-04-03"
    assert load(sheet, DateOrder.MDY)[0].rows[0].txn_date == "2026-03-04"


def test_dates_that_excel_may_have_swapped(tmp_path: Path) -> None:
    path = workbook(
        tmp_path,
        ("Date", "Description", "Amount"),
        (datetime(2026, 4, 3), "Fee", -5),
        ("13/04/2026", "Fee", -5),
    )
    (problem,) = unclear(read_sheets(path, XLSX)[0], DMY)
    assert "swapped day and month" in problem


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("Date,Description,Amount\n13/01/2026,x,5.00\n", "All amounts are positive"),
        ('Date,Description,Amount\n13/01/2026,x,"-1.234,50"\n', "decimal comma"),
        ("Date,Description,Debit\n13/01/2026,x,5.00\n", "No credit column"),
        ("Date,Description,Balance\n13/01/2026,x,5.00\n", "No column with amounts"),
        ("Description,Debit,Credit\nx,5.00,\n", "No column with a date"),
        ("Date,Debit,Credit\n13/01/2026,5.00,\n", "No column with a description"),
        ("Date,Description,Amount\nsoon,x,-5.00\n", "No dates were recognised"),
        ("Date,Description,Amount\n13/01/2026,x,-5\n01-13-2026,x,-5\n", "same way"),
    ],
)
def test_reasons_to_ask(tmp_path: Path, text: str, words: str) -> None:
    problems = unclear(csv(tmp_path, text))
    assert any(words in problem for problem in problems)
    # They are shown to people.
    assert all(problem[0].isupper() and problem.endswith(".") for problem in problems)


def test_unknown_headings(tmp_path: Path) -> None:
    sheet = csv(tmp_path, "alpha,beta,gamma\n13/01/2026,x,-5.00\n")
    mapping, problems = suggest_mapping(sheet, None)
    assert mapping is None
    assert problems
    chosen = ColumnMapping(
        {"txn_date": "alpha", "description": "beta", "amount": "gamma"},
        "%d/%m/%Y",
        AmountStyle.SIGNED,
    )
    assert brief(import_rows(sheet, chosen)) == [("2026-01-13", "DEBIT", 500)]


def test_file_without_headings(tmp_path: Path) -> None:
    sheet = csv(tmp_path, "13/01/2026,x,-5.00\n14/01/2026,y,6.00\n")
    assert sheet.header_row == 0
    assert sheet.headers == ("Column 1", "Column 2", "Column 3")
    assert len(sheet.rows) == 2


# --- Rows that are not transactions, or cannot be read ---


def test_summary_rows(tmp_path: Path) -> None:
    text = (
        "Date,Description,Debit,Credit,Balance\n"
        "01/01/2026,Opening balance,,,500.00\n"
        "02/01/2026,Card fee,5.00,,495.00\n"
        "Date,Description,Debit,Credit,Balance\n"
        "13/01/2026,Total Energies,95.00,,400.00\n"
        ",Total,100.00,,\n"
        "31/01/2026,Closing balance,,,400.00\n"
    )
    result, _ = load(csv(tmp_path, text))
    assert [row.description for row in result.rows] == ["Card fee", "Total Energies"]
    assert [skipped.row for skipped in result.skipped] == [2, 4, 6, 7]
    assert result.issues == ()


def test_unreadable_rows_are_reported(tmp_path: Path) -> None:
    text = (
        "Date,Description,Debit,Credit\n"
        "13/01/2026,Good,5.00,\n"
        "someday,Bad date,5.00,\n"
        "14/01/2026,Bad amount,5.0.0,\n"
        "15/01/2026,Both,5.00,6.00\n"
        "16/01/2026,Neither,,\n"
        "16/01/1026,Odd year,5.00,\n"
    )
    mapping = ColumnMapping(
        {"txn_date": "Date", "description": "Description", "debit": "Debit", "credit": "Credit"},
        "%d/%m/%Y",
        AmountStyle.DEBIT_CREDIT_COLUMNS,
    )
    result = import_rows(csv(tmp_path, text), mapping)
    assert len(result.rows) == 1
    assert [skipped.row for skipped in result.skipped] == [3, 4, 5, 6, 7]
    assert result.issues[0].startswith("5 row(s) could not be read. First: row 3.")


def test_missing_row_breaks_the_balance(tmp_path: Path) -> None:
    text = "Date,Description,Amount,Balance\n13/01/2026,a,-5,95\n14/01/2026,b,-5,90\n"
    result, _ = load(csv(tmp_path, text + "15/01/2026,c,-5,75\n"))
    assert any("balance does not follow" in issue for issue in result.issues)


def test_newest_first(tmp_path: Path) -> None:
    text = "Date,Description,Amount,Balance\n15/01/2026,b,-5,90\n14/01/2026,a,-5,95\n"
    assert load(csv(tmp_path, text))[0].issues == ()


def test_no_transactions(tmp_path: Path) -> None:
    sheet = csv(tmp_path, "Date,Description,Amount\n")
    mapping = ColumnMapping({"txn_date": "Date"}, "%d/%m/%Y", AmountStyle.SIGNED)
    assert "No transactions" in import_rows(sheet, mapping).issues[0]


# --- Bad files ---


@pytest.mark.parametrize(
    ("content", "code"),
    [
        (b"", "EMPTY_FILE"),
        (b"\n\n,,\n", "EMPTY_FILE"),
        (b"just some words\nand more\n", "NO_TABLE_FOUND"),
    ],
)
def test_no_table(tmp_path: Path, content: bytes, code: str) -> None:
    with pytest.raises(PipelineError) as caught:
        csv(tmp_path, content)
    assert caught.value.code == code


def test_damaged_workbook(tmp_path: Path) -> None:
    path = tmp_path / "bank.xlsx"
    path.write_bytes(b"PK\x03\x04 broken")
    with pytest.raises(PipelineError) as caught:
        read_sheets(path, XLSX)
    assert caught.value.code == "CORRUPT_FILE"


def test_too_many_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tabular, "MAX_ROWS", 2)
    with pytest.raises(PipelineError, match="more than 2 rows"):
        csv(tmp_path, DEBIT_CREDIT)


# --- Findings of the independent test ---


def rows_of(tmp_path: Path, text: str) -> StatementResult:
    return load(csv(tmp_path, text))[0]


def test_payments_that_mention_a_balance_or_total(tmp_path: Path) -> None:
    result = rows_of(
        tmp_path,
        "Date,Description,Debit,Credit\n"
        "2026-01-05,FINAL BALANCE INV-0042 NORTHWIND,500.00,\n"
        "2026-01-06,Settle previous balance Acme,300.00,\n",
    )
    assert [row.amount_minor for row in result.rows] == [50000, 30000]
    assert result.issues == ()


def test_company_called_total_in_the_first_column(tmp_path: Path) -> None:
    result = rows_of(
        tmp_path,
        "Description,Date,Debit,Credit\nTotal Energies,2026-01-05,60.00,\nGrand total,,60.00,\n",
    )
    assert [row.description for row in result.rows] == ["Total Energies"]
    assert result.issues == ()


@pytest.mark.parametrize(
    ("row", "flagged"),
    [
        ("2026-01-07,Final balance,500.00,,", True),
        ("2026-01-07,Closing balance,,440.00,440.00", False),
        ("2026-01-07,Total,60.00,,", False),
        ("2026-01-07,Total,75.00,,", True),
        (",Total,75.00,,", False),
        ("2026-01-07,Closing balance,,,440.00", False),
    ],
)
def test_dated_summary_rows(tmp_path: Path, row: str, flagged: bool) -> None:
    head = "Date,Description,Debit,Credit,Balance\n2026-01-05,A,60.00,,440.00\n"
    result = rows_of(tmp_path, head + row + "\n")
    assert len(result.rows) == 1
    assert any("left out as a balance" in issue for issue in result.issues) is flagged


def test_opening_and_closing_balance(tmp_path: Path) -> None:
    result = rows_of(
        tmp_path,
        "Date,Description,Debit,Credit,Balance\n,Opening balance,,,500.00\n"
        "2026-01-05,A,60.00,,440.00\n,Carried forward,,,440.00\n,Brought forward,,,440.00\n"
        "2026-01-06,B,40.00,,400.00\n,Closing balance,,,400.00\n",
    )
    assert (result.opening_minor, result.closing_minor) == (50000, 40000)
    assert result.issues == ()


def test_carried_forward_is_not_the_closing_balance(tmp_path: Path) -> None:
    result = rows_of(
        tmp_path,
        "Date,Description,Debit,Credit,Balance\n,Opening balance,,,500.00\n"
        "2026-01-05,A,60.00,,440.00\n,Balance carried forward,,,440.00\n"
        "2026-01-06,B,40.00,,400.00\n",
    )
    assert (result.closing_minor, result.issues) == (None, ())


@pytest.mark.parametrize(
    ("text", "currencies"),
    [
        (
            "Date,Description,Debit,Credit,Currency\n2026-01-05,A,60.00,,EUR\n"
            "2026-01-06,B,20.00,,usd\n2026-01-06,C,,1.00,XAU\n2026-01-06,D,,1.00,$\n",
            ["EUR", "USD", "XAU", None],
        ),
        (
            "Date,Description,Debit (EUR),Credit (GBP)\n2026-01-05,A,60.00,\n2026-01-06,B,,20.00\n",
            ["EUR", "GBP"],
        ),
        (
            "Date,Description,Debit,Credit\n2026-01-05,A,EUR 60.00,\n2026-01-06,B,,RM20.00\n"
            "2026-01-06,C,,$20.00\n",
            ["EUR", "MYR", None],
        ),
    ],
)
def test_currencies(tmp_path: Path, text: str, currencies: list[str | None]) -> None:
    result = rows_of(tmp_path, text)
    assert [row.currency for row in result.rows] == currencies
    assert result.issues == ()


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Account 001-2233,USD", "USD"),
        ("Currency:,EUR", "EUR"),
        ("USD and EUR accounts,", None),
        ("Meridian Bank,", None),
    ],
)
def test_currency_above_the_headings(tmp_path: Path, title: str, expected: str | None) -> None:
    text = f"{title}\nDate,Description,Debit,Credit\n2026-01-05,Paid in GBP,60.00,\n"
    assert rows_of(tmp_path, text).rows[0].currency == expected


def test_unknown_currency_is_reported(tmp_path: Path) -> None:
    text = "Date,Description,Debit,Credit,Currency\n2026-01-05,A,60.00,,Gold\n"
    assert any('"Gold" was not recognised' in issue for issue in rows_of(tmp_path, text).issues)


def test_signs_without_a_balance_are_not_guessed(tmp_path: Path) -> None:
    """Card companies print refunds with a minus, banks print payments with one."""
    text = "Date,Description,Amount\n2026-01-05,Shop,60.00\n2026-01-09,Refund,-20.00\n"
    (problem,) = unclear(csv(tmp_path, text))
    assert "money going out or coming in" in problem
    assert unclear(csv(tmp_path, text.replace(",60", ",-60"))) == []


def test_repeated_heading_with_other_columns(tmp_path: Path) -> None:
    text = (
        "Date,Description,Debit,Credit\n2026-01-05,A,60.00,\n\n"
        "Date,Description,Credit,Debit\n2026-01-06,B,20.00,\n"
        "Date,Description,Debit,Credit\n2026-01-07,C,5.00,\n"
    )
    result = rows_of(tmp_path, text)
    assert [row.description for row in result.rows] == ["A", "C"]
    assert [skipped.row for skipped in result.skipped] == [4, 5, 6]
    assert "columns change" in result.issues[0]


@pytest.mark.parametrize(
    ("dates", "asks"),
    [
        (("26/01/05", "26/01/06"), True),
        (("26/01/25", "26/01/05"), True),
        (("05/01/26", "13/01/26"), False),
    ],
)
def test_dates_that_may_start_with_the_year(
    tmp_path: Path, dates: tuple[str, str], asks: bool
) -> None:
    rows = "".join(f"{date},A,1.00,\n" for date in dates)
    problems = unclear(csv(tmp_path, "Date,Description,Debit,Credit\n" + rows))
    assert any("start or end with the year" in problem for problem in problems) is asks


def test_year_first_can_be_chosen(tmp_path: Path) -> None:
    sheet = csv(tmp_path, "Date,Description,Debit,Credit\n26/01/05,A,1.00,\n")
    mapping, _ = suggest_mapping(sheet, None)
    assert mapping is not None
    chosen = ColumnMapping(mapping.columns, "%y/%m/%d", mapping.amount_style)
    assert import_rows(sheet, chosen).rows[0].txn_date == "2026-01-05"


def test_declined_payments_are_mentioned(tmp_path: Path) -> None:
    text = "Date,Description,Debit,Credit,Status\n2026-01-05,A,60.00,,Declined\n"
    assert any("Declined" in issue for issue in rows_of(tmp_path, text).issues)


def test_negative_credit_is_unclear(tmp_path: Path) -> None:
    text = "Date,Description,Amount,Type\n2026-01-05,A,60.00,DR\n2026-01-07,C,-7.00,CR\n"
    result = rows_of(tmp_path, text)
    assert "money in or money out" in result.issues[0]


def test_hidden_sheets_of_other_files(tmp_path: Path) -> None:
    (tmp_path / "bad.xlsx").write_bytes(b"no")
    assert hidden_tables(tmp_path / "bad.xlsx", XLSX) == ()
    assert hidden_tables(tmp_path / "bad.xlsx", CSV_MIME) == ()


@pytest.mark.parametrize(
    ("number_format", "currency"),
    [
        ("#,##0.00 [$\u20ac-407]", "EUR"),
        ('"RM"#,##0.00', "MYR"),
        ("[$EUR] #,##0.00", "EUR"),
        ("\u00a3#,##0.00", "GBP"),
        ('"$"#,##0.00', None),
        ("#,##0.00", None),
        ("0.00;[Red]-0.00", None),
    ],
)
def test_currency_shown_only_by_the_cell_format(
    tmp_path: Path, number_format: str, currency: str | None
) -> None:
    path = workbook(
        tmp_path,
        ("Date", "Description", "Debit", "Credit"),
        ("2026-01-05", "Payment", 60.5, None),
        ("2026-01-06", "Payment", 60, None),
    )
    book = openpyxl.load_workbook(path)
    for cell in ("C2", "C3"):
        book.active[cell].number_format = number_format
    book.save(path)
    result, _ = load(read_sheets(path, XLSX)[0])
    assert [(row.amount_minor, row.currency) for row in result.rows] == [
        (6050, currency),
        (6000, currency),
    ]
