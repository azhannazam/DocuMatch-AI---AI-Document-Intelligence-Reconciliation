"""Transactions from workbooks and CSV files, without the model (specification 9.5.1)."""

import codecs
import csv
import hashlib
import logging
import re
import zipfile
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from itertools import islice
from pathlib import Path
from typing import Any

import openpyxl

from app.pipelines import columns
from app.pipelines.balances import (
    Flow,
    SummaryRow,
    balance_issues,
    decide_directions,
    direction_issues,
    direction_of,
    is_card_account,
    sign_problem,
    summary_issues,
)
from app.pipelines.currencies import RowCurrencies, marks_in, marks_of_amount
from app.pipelines.normalise import (
    CURRENCIES,
    amount_to_minor,
    implausible,
    known_currency,
    may_start_with_year,
    split_marker,
    stated_currency,
    uses_decimal_comma,
)
from app.pipelines.types import (
    AmountStyle,
    ColumnMapping,
    DateOrder,
    PipelineError,
    Sheet,
    SkippedRow,
    StatementResult,
    TransactionRow,
)

logger = logging.getLogger(__name__)

CSV_MIME = "text/csv"
MAX_ROWS = 100_000
MAX_COLUMNS = 100
_MAX_CELL_CHARACTERS = 2000
_MAX_SHEETS = 50
_HEADER_SEARCH_ROWS = 50
_MIN_HEADINGS = 3
# Merged cells are only known when the whole sheet is held in memory.
_MAX_IN_MEMORY_BYTES = 15 * 1024 * 1024
_EXCEL_DIGITS = 15

DATE_FORMATS = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%m/%d/%Y",
    "%d-%m-%Y",
    "%d %b %Y",
    "%d.%m.%Y",
    "%d/%m/%y",
    "%m/%d/%y",
    "%y/%m/%d",
)
# [$EUR-407], "EUR" or a sign on its own.
_FORMAT_CURRENCY = re.compile(r"\[\$([^\]-]+)")
_FORMAT_TEXT = re.compile(r'"([^"]*)"|\\?([$\u00a3-\u00a5\u20a0-\u20bf])')
_DAY_FIRST = frozenset({"%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y"})
_MONTH_FIRST = frozenset({"%m/%d/%Y", "%m/%d/%y"})

# Never assumed, only chosen by a person.
_YEAR_FIRST = "%y/%m/%d"

UNCLEAR_DATE_ORDER = "The dates could be day first or month first. Choose the date format."

Row = tuple[int, list[str]]


@dataclass(frozen=True, slots=True)
class TitledSheet(Sheet):
    """A sheet with what ``import_rows`` needs to know of the rows above its headings."""

    currencies: frozenset[str] = frozenset()
    titles: tuple[str, ...] = ()


# --- Reading files ---


def read_sheets(path: Path, mime_type: str) -> tuple[Sheet, ...]:
    """Every sheet with a table, those with recognised headings first.

    ``header_row`` is 0 for a file that starts with data. Its columns are named "Column 1" etc.
    """
    try:
        tables = _read_csv(path) if mime_type == CSV_MIME else _read_workbook(path)
    except PipelineError:
        raise
    except Exception as error:  # openpyxl and zipfile raise many kinds on damaged files.
        raise PipelineError("CORRUPT_FILE", "This file is damaged and cannot be opened.") from error
    if not any(rows for _, rows in tables):
        raise PipelineError("EMPTY_FILE", "This file has no data.")
    found = [_sheet(name, rows) for name, rows in tables]
    sheets = sorted(
        (sheet for sheet in found if sheet is not None),
        key=lambda sheet: _heading_count(sheet.headers) < _MIN_HEADINGS,
    )
    if not sheets:
        raise PipelineError(
            "NO_TABLE_FOUND",
            "No table was found in this file. It needs a row of headings, such as Date, "
            "Description and Amount, with the transactions below it.",
        )
    return tuple(sheets)


def hidden_tables(path: Path, mime_type: str) -> tuple[str, ...]:
    """Names of hidden sheets that hold a table. ``read_sheets`` leaves them out."""
    if mime_type == CSV_MIME:
        return ()
    try:
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            sheets = workbook.worksheets
            hidden = [sheet for sheet in sheets if sheet.sheet_state != "visible"]
            if len(hidden) == len(sheets):
                return ()  # Then they are read after all.
            return tuple(
                sheet.title
                for sheet in hidden[:_MAX_SHEETS]
                if _sheet(sheet.title, _limited(islice(_sheet_rows(sheet), _HEADER_SEARCH_ROWS)))
            )
        finally:
            workbook.close()
    except Exception as error:  # As in ``read_sheets``, which reports damaged files.
        logger.warning("hidden_sheets_unreadable", extra={"error_type": type(error).__name__})
        return ()


def _limited(rows: Iterable[Sequence[str]]) -> list[Row]:
    """Rows that are not blank, with their numbers."""
    result = []
    for number, cells in enumerate(rows, 1):
        if number > MAX_ROWS:
            raise PipelineError(
                "NO_TABLE_FOUND",
                f"This file has more than {MAX_ROWS:,} rows. Split it into smaller files.",
            )
        texts = [_cell_text(cell) for cell in cells[:MAX_COLUMNS]]
        if any(texts):
            result.append((number, texts))
    return result


def _cell_text(text: str) -> str:
    return " ".join(text[:_MAX_CELL_CHARACTERS].replace("\x00", "").split())


def _read_csv(path: Path) -> list[tuple[str, list[Row]]]:
    encoding = _encoding(path)
    csv.field_size_limit(10 * 1024 * 1024)

    def read(delimiter: str, skip: int) -> Iterator[list[str]]:
        with path.open(encoding=encoding, newline="") as file:
            reader = csv.reader(file, delimiter=delimiter, skipinitialspace=True)
            for index, cells in enumerate(reader):
                # Excel's own hint about the delimiter stays an empty row, so numbers still fit.
                yield [] if index < skip else cells

    with path.open(encoding=encoding, newline="") as file:
        hint = re.fullmatch(r"\"?sep=(.)\"?\s*", file.readline(20), re.IGNORECASE)
    if hint:
        return [(path.stem, _limited(read(hint[1], 1)))]
    delimiter = max(",;\t|", key=lambda each: _table_likeness(islice(read(each, 0), 100)))
    return [("CSV", _limited(read(delimiter, 0)))]


def _encoding(path: Path) -> str:
    with path.open("rb") as file:
        start = file.read(4)
        if start.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            return "utf-16"
        decoder = codecs.getincrementaldecoder("utf-8-sig")()
        try:
            decoder.decode(start)
            while chunk := file.read(1024 * 1024):
                decoder.decode(chunk)
            decoder.decode(b"", final=True)
        except UnicodeDecodeError:
            return "cp1252"  # What Excel writes for plain "CSV".
    return "utf-8-sig"


def _table_likeness(rows: Iterable[list[str]]) -> tuple[int, int]:
    """Known headings first, then how many rows share the most common number of columns."""
    listed = [row for row in rows if any(cell.strip() for cell in row)]
    headings = max((_heading_count(row) for row in listed), default=0)
    widths = [len(row) for row in listed if len(row) > 1]
    common = max((widths.count(width) for width in set(widths)), default=0)
    return headings, common


def _read_workbook(path: Path) -> list[tuple[str, list[Row]]]:
    with zipfile.ZipFile(path) as archive:
        largest = max(
            (e.file_size for e in archive.infolist() if e.filename.startswith("xl/worksheets/")),
            default=0,
        )
    in_memory = largest <= _MAX_IN_MEMORY_BYTES
    # data_only gives the results that Excel stored for formulas.
    workbook = openpyxl.load_workbook(path, read_only=not in_memory, data_only=True)
    try:
        sheets = workbook.worksheets
        visible = [sheet for sheet in sheets if sheet.sheet_state == "visible"] or sheets
        return [(sheet.title, _limited(_sheet_rows(sheet))) for sheet in visible[:_MAX_SHEETS]]
    finally:
        workbook.close()


def _sheet_rows(sheet: Any) -> Iterator[list[str]]:
    # A date merged over several rows belongs to each of them.
    filled: dict[tuple[int, int], str] = {}
    for area in getattr(getattr(sheet, "merged_cells", None), "ranges", ()):
        if area.max_row - area.min_row >= MAX_ROWS:
            continue
        value = _excel_text(sheet.cell(area.min_row, area.min_col))
        for row in range(area.min_row + 1, area.max_row + 1):
            filled[row, area.min_col] = value
    # Formatted but empty cells can reach down to the last row of the sheet.
    empty = 0
    for number, cells in enumerate(sheet.iter_rows(max_col=MAX_COLUMNS), 1):
        texts = [
            filled.get((number, column)) or _excel_text(cell)
            for column, cell in enumerate(cells, 1)
        ]
        if any(texts):
            yield from ([] for _ in range(empty))
            empty = 0
            yield texts
        else:
            empty += 1


def _excel_text(cell: Any) -> str:
    """The value as text, without traces of how computers store numbers."""
    value = cell.value
    if value is None:
        return ""
    if isinstance(value, datetime | date):
        # Dates without a time come with midnight.
        return value.isoformat().removesuffix("T00:00:00").replace("T", " ")
    number_format = str(cell.number_format or "")
    currency = _format_currency(number_format) if type(value) in (int, float) else None
    if isinstance(value, float):
        # Excel shows 15 digits, which hides 1234.5600000000001.
        text = f"{Decimal(f'{value:.{_EXCEL_DIGITS}g}'):f}"
        return f"{currency} {text}" if currency else text
    if type(value) is int and set(number_format) == {"0"}:
        # The format 000000 shows leading zeros, as in cheque numbers.
        return str(value).zfill(len(number_format))
    return f"{currency} {value}" if currency else str(value)


def _format_currency(number_format: str) -> str | None:
    """A currency that is only shown by the cell's format, as in ``#,##0.00 [$EUR]``."""
    # Different sections may format positive and negative numbers, always in the same currency.
    for text in _FORMAT_CURRENCY.findall(number_format):
        mark = stated_currency(text)
        if mark:
            return mark.removeprefix("?")
    rest = _FORMAT_CURRENCY.sub("", number_format)
    texts = ("".join(parts) for parts in _FORMAT_TEXT.findall(rest))
    return next((mark for text in texts if (mark := known_currency(text))), None)


# --- Finding the table ---


def _heading_count(cells: Sequence[str]) -> int:
    return len({target for cell in cells if (target := columns.heading_target(cell))})


def _sheet(name: str, rows: Sequence[Row]) -> Sheet | None:
    """None when the sheet holds no table."""
    searched = rows[:_HEADER_SEARCH_ROWS]
    index = next(
        (i for i, (_, cells) in enumerate(searched) if _heading_count(cells) >= _MIN_HEADINGS), None
    )
    header_row = 0
    headings: list[str] = []
    if index is not None:
        header_row, headings = rows[index]
        below = rows[index + 1] if index + 1 < len(rows) else None
        # "Amount" may be split into "Debit" and "Credit" in a second row of headings.
        if below and _is_second_heading(below[1]):
            width = max(len(headings), len(below[1]))
            pairs = zip(_padded(headings, width), _padded(below[1], width), strict=True)
            headings = [lower or upper for upper, lower in pairs]
            header_row, index = below[0], index + 1
    else:
        index = _guess_heading(searched)
        if index is None:
            return None
        if index >= 0:
            header_row, headings = rows[index]
    body = rows[index + 1 :]
    width = max((_used_width(cells) for _, cells in [(0, headings), *body]), default=0)
    names = _unique_names(_padded(headings, width))
    signature = "\n".join(sorted(columns.normalise_heading(each) or each for each in names))
    titles = [" ".join(filter(None, cells)) for _, cells in rows[: max(index, 0)]]
    return TitledSheet(
        name=name,
        header_row=header_row,
        headers=names,
        rows=tuple((number, tuple(_padded(cells, width))) for number, cells in body),
        header_signature=hashlib.sha256(signature.encode()).hexdigest(),
        currencies=frozenset[str]().union(*map(marks_in, titles)) if header_row else frozenset(),
        titles=tuple(titles) if header_row else (),
    )


def _is_second_heading(cells: Sequence[str]) -> bool:
    texts = [cell for cell in cells if cell]
    return _heading_count(cells) > 0 and not any(char.isdigit() for char in "".join(texts))


def _guess_heading(rows: Sequence[Row]) -> int | None:
    """The first row with several cells. -1 when that row already is data."""
    widest = max((_filled(cells) for _, cells in rows), default=0)
    if widest < 2:  # noqa: PLR2004 - one column is not a table
        return None
    for index, (_, cells) in enumerate(rows):
        if _filled(cells) >= max(2, widest - 1):
            has_data = any(_looks_like_date(c) or amount_to_minor(c) is not None for c in cells)
            return index - 1 if has_data and index == 0 else index
    return None


def _filled(cells: Sequence[str]) -> int:
    return sum(bool(cell) for cell in cells)


def _used_width(cells: Sequence[str]) -> int:
    return max((index for index, cell in enumerate(cells, 1) if cell), default=0)


def _padded(cells: Sequence[str], width: int) -> list[str]:
    return [*cells[:width], *[""] * (width - len(cells))]


def _unique_names(headings: Sequence[str]) -> tuple[str, ...]:
    names: list[str] = []
    for index, heading in enumerate(headings, 1):
        base = heading or f"Column {index}"
        name, copy = base, 2
        while name in names:
            name, copy = f"{base} ({copy})", copy + 1
        names.append(name)
    return tuple(names)


# --- Dates ---

_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}.*)?")
_TIME = re.compile(r"[ T,]+\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*(?:[AaPp][Mm])?Z?$")
_DATE_LIKE = re.compile(r"\d{1,4}[-/. ](?:\d{1,2}|[A-Za-z]{3,9})[-/., ]+\d{2,4}|\d{8}")


def _looks_like_date(text: str) -> bool:
    return _DATE_LIKE.fullmatch(_TIME.sub("", text)) is not None


def _read_date(text: str, date_format: str) -> date | None:
    """Also accepts real dates from Excel, a time after the date, and other separators."""
    if _ISO_DATE.fullmatch(text):
        text, date_format = text[:10], "%Y-%m-%d"
    text = _TIME.sub("", text).strip()
    if date_format == "%Y-%m-%d" and re.fullmatch(r"\d{8}", text):
        text = f"{text[:4]}-{text[4:6]}-{text[6:]}"
    parts = re.split(r"[-/., ]+", text)
    fields = re.findall(r"%\w", date_format)
    if len(parts) != len(fields):
        return None
    if "%b" in fields:
        parts = [part[:3] if part.isalpha() else part for part in parts]
        if len(parts[-1]) == 2:  # noqa: PLR2004 - 05-Jan-26
            fields[-1] = "%y"
    # strptime would read the year 26 as the year 0026.
    elif len(parts[fields.index("%Y")] if "%Y" in fields else "0000") != 4:  # noqa: PLR2004
        return None
    try:
        return datetime.strptime(" ".join(parts), " ".join(fields)).date()
    except ValueError:
        return None


def _date_format(  # noqa: PLR0911 - one return for each thing that is unclear
    texts: Sequence[str], order: DateOrder | None
) -> tuple[str, str | None]:
    """The format of a column, or "" and what is unclear. Uses all of its dates."""
    dates = [text for text in texts if _looks_like_date(text) or _ISO_DATE.fullmatch(text)]
    if not dates:
        return "", "No dates were recognised in the date column."
    printed = [text for text in dates if not _ISO_DATE.fullmatch(text)]
    if not printed:
        return "%Y-%m-%d", None
    if any(may_start_with_year(_TIME.sub("", text)) for text in printed):
        return "", (
            "The dates could start or end with the year. Write the years with four digits, or "
            "choose the date format."
        )
    usual = [each for each in DATE_FORMATS if each != _YEAR_FIRST]
    fitting = [each for each in usual if all(_read_date(text, each) for text in printed)]
    if not fitting:
        return "", "The dates are not all written in the same way. Choose the date format."
    if len(printed) < len(dates):
        # Excel converts 03/04 to a date its own way, and leaves 13/04 as text.
        return "", (
            "Some dates are real dates and others are text, so Excel may have swapped day and "
            "month. Check the file and choose the date format."
        )
    day_first = [each for each in fitting if each in _DAY_FIRST]
    month_first = [each for each in fitting if each in _MONTH_FIRST]
    if day_first and month_first and not all(_same_either_way(text) for text in printed):
        if order is None:
            return "", UNCLEAR_DATE_ORDER
        fitting = day_first if order is DateOrder.DMY else month_first
    # Of formats that differ only in their separator, the one that is written.
    separator = next((char for char in printed[0] if char in "/-."), " ")
    return next((each for each in fitting if separator in each), fitting[0]), None


def _same_either_way(text: str) -> bool:
    parts = re.split(r"[-/. ]", text)
    return parts[0] == parts[1]


# --- Suggesting a mapping ---


def suggest_mapping(
    sheet: Sheet, date_order: DateOrder | None
) -> tuple[ColumnMapping | None, list[str]]:
    """What the columns seem to be, and what a person has to decide.

    The mapping may only be used without asking when nothing is unclear. When the date format is
    unclear, it is "". None when no heading was recognised.
    """
    chosen: dict[str, str] = {}
    unclear: list[str] = []
    for target in columns.SYNONYMS:
        candidates = [head for head in sheet.headers if columns.heading_target(head) == target]
        if not candidates:
            continue
        candidates.sort(key=lambda head: columns.heading_rank(target, head))
        chosen[target] = candidates[0]
        # A second description only adds detail, but a second amount may be the right one.
        if len(candidates) > 1 and target in columns.MONEY_TARGETS:
            unclear.append(f"Several columns could hold the {target}: {', '.join(candidates)}.")
    if not chosen:
        return None, ["The headings were not recognised. Choose what each column holds."]
    if "txn_date" not in chosen and "value_date" in chosen:
        chosen["txn_date"] = chosen.pop("value_date")
    if "description" not in chosen:
        unclear.append("No column with a description was recognised.")

    style, negative_is_debit, about_amounts = _amount_style(sheet, chosen)
    unclear += about_amounts
    date_format = ""
    if "txn_date" in chosen:
        date_format, problem = _date_format(_values(sheet, chosen["txn_date"]), date_order)
        if problem:
            unclear.append(problem)
    else:
        unclear.append("No column with a date was recognised.")
    return ColumnMapping(chosen, date_format, style, negative_is_debit), unclear


def _values(sheet: Sheet, header: str) -> list[str]:
    column = sheet.headers.index(header)
    return [cells[column] for _, cells in sheet.rows if cells[column]]


def _amount_style(sheet: Sheet, chosen: dict[str, str]) -> tuple[AmountStyle, bool, list[str]]:
    """Also removes from ``chosen`` the amount columns that the style does not use."""
    money = [chosen[key] for key in ("debit", "credit", "amount") if key in chosen]
    problems = []
    if any(uses_decimal_comma(text) for head in money for text in _values(sheet, head)):
        problems.append(
            "Some amounts use a decimal comma, such as 1.234,50. Change them to a decimal point."
        )
    if "debit" in chosen and "credit" in chosen:
        chosen.pop("amount", None)
        chosen.pop("type", None)
        return AmountStyle.DEBIT_CREDIT_COLUMNS, True, problems
    if "debit" in chosen or "credit" in chosen:
        missing = "credit" if "debit" in chosen else "debit"
        problems.append(f"No {missing} column was recognised.")
        return AmountStyle.DEBIT_CREDIT_COLUMNS, True, problems
    if "amount" not in chosen:
        problems.append("No column with amounts was recognised.")
        return AmountStyle.SIGNED, True, problems
    if "type" in chosen:
        kinds = set(_values(sheet, chosen["type"]))
        if kinds and all(direction_of(kind) for kind in kinds):
            return AmountStyle.AMOUNT_PLUS_TYPE, True, problems
        # "Transfer" and "Card" do not say in which direction the money went.
        del chosen["type"]
    negative_is_debit, problem = _sign_meaning(sheet, chosen)
    return AmountStyle.SIGNED, negative_is_debit, [*problems, *([problem] if problem else [])]


def _sign_meaning(sheet: Sheet, chosen: dict[str, str]) -> tuple[bool, str | None]:
    """Whether negative amounts are money going out. Balances prove it where there are any."""
    places = {target: sheet.headers.index(header) for target, header in chosen.items()}
    flows = []
    descriptions = []
    for _, cells in sheet.rows:
        row = _Cells(cells, places)
        text, marker = split_marker(row.get("amount"))
        minor = amount_to_minor(text)
        if minor and _summary(row, cells, 0) is None:
            balance = _balance(row.get("balance"))
            flows.append(Flow(minor, None, direction_of(marker or ""), balance))
            descriptions.append(row.get("description"))
    titles = (*(sheet.titles if isinstance(sheet, TitledSheet) else ()), *sheet.headers, sheet.name)
    is_card = is_card_account(titles, zip(descriptions, flows, strict=True))
    minus, problem = sign_problem(flows, is_card=is_card)
    return minus == "DEBIT", problem


# --- Importing rows ---


@dataclass(frozen=True, slots=True)
class _Cells:
    """Access to one row by target."""

    row: tuple[str, ...]
    places: dict[str, int]

    def get(self, target: str) -> str:
        return self.row[self.places[target]] if target in self.places else ""


_SUMMARY_ROW = "A total or balance, not a transaction."
_HEADING_ROW = "A repeated heading."
_OTHER_COLUMNS = "The columns change here, so this part of the sheet was not read."
_SHOWN_CHARACTERS = 60
# Added by ``_unique_names``.
_COPY_NUMBER = re.compile(r" \(\d+\)$")


class _RowError(Exception):
    pass


def import_rows(sheet: Sheet, mapping: ColumnMapping) -> StatementResult:
    """Rows that cannot be read are reported and do not stop the others."""
    places = {
        target: sheet.headers.index(header)
        for target, header in mapping.columns.items()
        if header in sheet.headers
    }
    entries: list[_Entry] = []
    summary_marks: set[str] = set()
    skipped = []
    summaries: list[SummaryRow] = []
    opening = closing = None
    closing_is_final = True
    same_columns = True
    for number, cells in sheet.rows:
        row = _Cells(cells, places)
        if _is_heading(row, cells):
            same_columns = _is_same_heading(sheet, places, cells)
            skipped.append(SkippedRow(number, _HEADING_ROW if same_columns else _OTHER_COLUMNS))
            continue
        if not same_columns:
            skipped.append(SkippedRow(number, _OTHER_COLUMNS))
            continue
        summary = _summary(row, cells, len(entries))
        if summary:
            text, found = summary
            summary_marks |= marks_in(text)
            value = _summary_balance(row)
            if found.kind == "opening" and opening is None and not entries:
                opening = value
            elif found.kind == "closing" and value is not None:
                closing, closing_is_final = value, not columns.FORWARD.search(text)
            if _has_date(row) and found.amount:
                summaries.append(found)
            skipped.append(SkippedRow(number, _SUMMARY_ROW))
            continue
        try:
            entries.append(_entry(row, number, mapping))
        except _RowError as error:
            skipped.append(SkippedRow(number, str(error)))
            continue
        if not closing_is_final:
            # "Carried forward" stood at the end of a page, and the list goes on.
            closing, closing_is_final = None, True
    minus = "DEBIT" if mapping.negative_is_debit else "CREDIT"
    directions = decide_directions([entry.flow for entry in entries], opening, minus)
    currencies = _Currencies(sheet, places, summary_marks)
    rows = [
        _transaction(entry, line_no, direction.value or "DEBIT", currencies.of_row(entry.row))
        for line_no, (entry, direction) in enumerate(zip(entries, directions, strict=True), 1)
    ]
    issues = _unread_issues(rows, skipped)
    issues += direction_issues(
        [
            f"row {entry.number}, {entry.row.get('description')}"[:_SHOWN_CHARACTERS]
            for entry, direction in zip(entries, directions, strict=True)
            if not direction.is_certain
        ]
    )
    issues += currencies.issues
    issues += _status_issues(sheet)
    issues += summary_issues(summaries, rows, opening, closing)
    issues += balance_issues(rows, opening, closing)
    return StatementResult(
        tuple(rows),
        tuple(skipped),
        tuple(issues),
        opening_minor=opening,
        closing_minor=closing,
    )


def _unread_issues(rows: Sequence[TransactionRow], skipped: Sequence[SkippedRow]) -> list[str]:
    issues = []
    unreadable = [each for each in skipped if each.reason not in {_SUMMARY_ROW, _HEADING_ROW}]
    if not rows:
        issues.append("No transactions could be read from this file.")
    if unreadable:
        first = unreadable[0]
        issues.append(
            f"{len(unreadable)} row(s) could not be read. First: row {first.row}. {first.reason}"
        )
    return issues


def _status_issues(sheet: Sheet) -> list[str]:
    places = [i for i, header in enumerate(sheet.headers) if columns.is_status_heading(header)]
    found = [
        cells[place]
        for place in places
        for _, cells in sheet.rows
        if columns.says_not_done(cells[place])
    ]
    if not found:
        return []
    return [
        f'{len(found)} row(s) have a status such as "{found[0][:20]}". They were imported. Delete '
        "them if no money moved."
    ]


def _is_heading(row: _Cells, cells: Sequence[str]) -> bool:
    return not _has_date(row) and (
        columns.heading_target(row.get("txn_date")) == "txn_date"
        or _heading_count(cells) >= _MIN_HEADINGS
    )


def _is_same_heading(sheet: Sheet, places: dict[str, int], cells: Sequence[str]) -> bool:
    """Whether the columns that are read still hold the same."""

    def names(texts: Sequence[str]) -> list[str | None]:
        # Two headings for the same target, such as "Credit" and "Deposits", mean the same.
        return [
            columns.heading_target(texts[place]) or columns.normalise_heading(texts[place])
            for place in places.values()
        ]

    return names(cells) == names([_COPY_NUMBER.sub("", header) for header in sheet.headers])


def _has_date(row: _Cells) -> bool:
    return any(char.isdigit() for char in row.get("txn_date"))


def _summary(row: _Cells, cells: Sequence[str], index: int) -> tuple[str, SummaryRow] | None:
    """The text and values of a row with a balance or total, which is not a transaction."""
    flows = [row.get(target) for target in columns.FLOW_TARGETS]
    amounts = [_balance(text) for text in flows if text]
    has_amount = any(minor is None or minor != 0 for minor in amounts)
    first = next((cell for cell in cells if cell), "")
    label = row.get("txn_date") if not _has_date(row) else ""
    texts = [text for text in (row.get("description"), label) if text] or [first]
    for text in texts:
        kind = columns.summary_kind(text)
        if kind is None and not has_amount and row.get("balance"):
            # Only a balance, whatever else the text says.
            kind = columns.mentioned_summary(text)
        if kind:
            amount = next((minor for minor in amounts if minor), 0)
            balance = _balance(row.get("balance"))
            return text, SummaryRow(text[:_SHOWN_CHARACTERS], index, kind, amount, balance)
    return None


def _summary_balance(row: _Cells) -> int | None:
    texts = [row.get(target) for target in ("balance", "amount", "credit", "debit")]
    return next((minor for text in texts if (minor := _balance(text)) is not None), None)


class _Currencies:
    """The currency of each row, wherever the file says it."""

    def __init__(self, sheet: Sheet, places: dict[str, int], summary_marks: set[str]) -> None:
        marks = [marks_in(header) for header in sheet.headers]
        self._headings = {
            target: marks[place]
            for target, place in places.items()
            if target in columns.MONEY_TARGETS
        }
        unused = [index for index in range(len(sheet.headers)) if index not in places.values()]
        self._columns = [
            index
            for index in unused
            if columns.is_currency_heading(sheet.headers[index]) or _holds_codes(sheet, index)
        ]
        # A column such as "Original amount (EUR)" that nobody has chosen.
        self._elsewhere = {
            mark for index in unused if index not in self._columns for mark in marks[index]
        }
        titles = sheet.currencies if isinstance(sheet, TitledSheet) else frozenset[str]()
        self._rows = RowCurrencies(titles | summary_marks | self._headings.get("balance", set()))
        self._is_unclear = False

    @property
    def issues(self) -> list[str]:
        found = self._rows.issues
        if self._is_unclear and not found:
            names = ", ".join(sorted(self._elsewhere))
            found = [
                f"Only a column that was not used names a currency ({names}). Check which "
                "currency the amounts are in."
            ]
        return found

    def of_row(self, row: _Cells) -> str | None:
        used = [target for target in ("debit", "credit", "amount") if _filled_amount(row, target)]
        headings = [self._headings.get(target, set()) for target in used]
        others = set().union(*self._headings.values()) if not any(headings) else set()
        stated = {stated_currency(row.row[index]) for index in self._columns} - {None}
        code = self._rows.of_row(
            [
                *(marks_of_amount(row.get(target)) for target in used),
                *headings,
                {mark for mark in stated if mark},
                marks_of_amount(row.get("balance")),
                others,
            ]
        )
        if code is None and self._elsewhere - {"$"}:
            self._is_unclear = True
        return code


def _holds_codes(sheet: Sheet, index: int) -> bool:
    """Whether a column with another name holds nothing but codes of currencies."""
    texts = [cells[index] for _, cells in sheet.rows if cells[index]]
    return bool(texts) and all(text in CURRENCIES for text in texts)


def _filled_amount(row: _Cells, target: str) -> bool:
    return bool(row.get(target)) and _balance(row.get(target)) != 0


@dataclass(frozen=True, slots=True)
class _Entry:
    """A row that can be read, before it is clear where the money went."""

    row: _Cells
    number: int
    day: date
    value_day: date | None
    flow: Flow


def _entry(row: _Cells, number: int, mapping: ColumnMapping) -> _Entry:
    day = _required_date(row.get("txn_date"), mapping.date_format)
    value_day = _read_date(row.get("value_date"), mapping.date_format)
    return _Entry(row, number, day, value_day, _flow(row, mapping.amount_style))


def _transaction(
    entry: _Entry, line_no: int, direction: str, currency: str | None
) -> TransactionRow:
    return TransactionRow(
        line_no=line_no,
        txn_date=entry.day.isoformat(),
        description=entry.row.get("description"),
        direction=direction,
        amount_minor=abs(entry.flow.minor),
        value_date=entry.value_day.isoformat() if entry.value_day else None,
        reference=entry.row.get("reference") or None,
        balance_minor=entry.flow.balance,
        currency=currency,
    )


def _required_date(text: str, date_format: str) -> date:
    if not text:
        raise _RowError("There is no date.")
    day = _read_date(text, date_format)
    if day is None:
        raise _RowError(f'"{text[:40]}" is not a date in the chosen format.')
    problem = implausible(day)
    if problem:
        raise _RowError(f"{problem}.")
    return day


def _flow(row: _Cells, style: AmountStyle) -> Flow:
    """The amount of a row and what says where the money went."""
    balance = _balance(row.get("balance"))
    if style is AmountStyle.DEBIT_CREDIT_COLUMNS:
        debit, credit = _money(row.get("debit")), _money(row.get("credit"))
        if debit and credit:
            raise _RowError("Both debit and credit are filled in.")
        if not debit and not credit:
            raise _RowError("There is no amount.")
        _, marker = split_marker(row.get("debit" if debit else "credit"))
        side = "DEBIT" if debit else "CREDIT"
        return Flow(debit or credit, side, direction_of(marker or ""), balance)
    amount = _money(row.get("amount"))
    if not amount:
        raise _RowError("There is no amount.")
    _, marker = split_marker(row.get("amount"))
    marked = direction_of(marker or "")
    if style is AmountStyle.SIGNED:
        return Flow(amount, None, marked, balance)
    kind = direction_of(row.get("type"))
    if kind is None:
        raise _RowError(f'"{row.get("type")[:40]}" does not say debit or credit.')
    # The type counts like a column, which a marker beside the amount may contradict.
    is_conflict = marked is not None and marked != kind
    return Flow(amount, kind if is_conflict else None, marked if is_conflict else kind, balance)


def _money(text: str) -> int:
    """0 for an empty cell or a dash."""
    if text in {"", "-", "\u2013", "\u2014"}:
        return 0
    minor = amount_to_minor(split_marker(text)[0])
    if minor is None:
        hint = " Use a decimal point." if uses_decimal_comma(text) else ""
        raise _RowError(f'"{text[:40]}" is not an amount.{hint}')
    return minor


def _balance(text: str) -> int | None:
    amount, marker = split_marker(text)
    minor = amount_to_minor(amount)
    return -abs(minor) if minor is not None and marker == "DR" else minor
