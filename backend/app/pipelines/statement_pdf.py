"""Bank statements in PDF files and pictures: tables first, positions next, the model last."""

import logging
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from itertools import combinations, pairwise
from pathlib import Path
from statistics import mean, median

import pdfplumber

from app.pipelines import columns
from app.pipelines.balances import (
    Direction,
    Flow,
    SummaryRow,
    balance_issues,
    decide_directions,
    direction_issues,
    direction_of,
    is_card_account,
    summary_issues,
)
from app.pipelines.currencies import (
    RowCurrencies,
    marks_in,
    marks_of_amount,
    said_of_all_amounts,
)
from app.pipelines.extraction import Extractor
from app.pipelines.grounding import SearchableText
from app.pipelines.layout import Line, character_width, page_lines
from app.pipelines.normalise import (
    AMBIGUOUS_DATE,
    YEAR_FIRST,
    DateText,
    amount_to_minor,
    find_dates,
    implausible,
    known_currency,
    may_start_with_year,
    minor_to_text,
    split_marker,
)
from app.pipelines.types import (
    DateOrder,
    ExtractionAttempt,
    ExtractionFailedError,
    PageText,
    SkippedRow,
    StatementResult,
    TextSource,
    Token,
    TransactionRow,
)

logger = logging.getLogger(__name__)

_MIN_HEADINGS = 3
_MAX_HEADING_WORDS = 3
_HEADING_SHARE = 0.6
# Amounts of one column share an edge, give or take this share of the page width.
_SAME_EDGE = 0.012
_MAX_CLUSTERS = 8
_FAR = 0.1
_CHUNK_LINES = 50
_SHOWN_CHARACTERS = 60
_ROW_REACH = 3
_YEAR_SLACK = timedelta(days=7)
_MAX_PERIOD = timedelta(days=370)

USED_LLM = (
    "No table was recognised, so the AI model put the rows together. Compare them with the "
    "document."
)


@dataclass(slots=True)
class _Row:
    """A row as printed. ``cells`` holds the amounts by column."""

    dates: list[DateText]
    description: list[str] = field(default_factory=list)
    reference: list[str] = field(default_factory=list)
    cells: dict[str, str] = field(default_factory=dict)
    value_date: DateText | None = None


@dataclass(slots=True)
class _Table:
    rows: list[_Row] = field(default_factory=list)
    opening: int | None = None
    closing: int | None = None
    # False while the closing balance is only the one carried forward to the next page.
    closing_is_final: bool = True
    found_heading: bool = False
    has_balances: bool = False
    # Below the totals, where notes and summaries stand.
    ended: bool = False
    summaries: list[SummaryRow] = field(default_factory=list)
    # What the heading of each column says about its currency.
    currencies: dict[str, set[str]] = field(default_factory=dict)
    # The same in the lines with balances and totals.
    summary_currencies: set[str] = field(default_factory=set)


def read_statement(
    path: Path,
    pages: Sequence[PageText],
    date_order: DateOrder | None,
    extractor: Extractor,
) -> tuple[StatementResult, tuple[ExtractionAttempt, ...]]:
    """The transactions, and the model calls that were needed, usually none."""
    text = SearchableText(pages)
    tables = [table for table in (_from_ruled_tables(path, pages), _from_positions(pages)) if table]
    results = []
    for table in tables:
        if table.found_heading:
            _add_balances(table, text)
            results.append(_finish(table, text, date_order))
    best = max(results, key=_quality, default=None)
    if best is not None and (best.rows or best.skipped or _is_dormant(tables)):
        return best, ()
    return _from_model(pages, text, date_order, extractor)


def _quality(result: StatementResult) -> int:
    return len(result.rows) - len(result.skipped) - 2 * len(result.issues)


def _is_dormant(tables: Iterable[_Table]) -> bool:
    """An account without transactions in this period."""
    return any(table.opening is not None and table.opening == table.closing for table in tables)


# --- Ruled tables ---


def _from_ruled_tables(path: Path, pages: Sequence[PageText]) -> _Table | None:
    """None when the file has no usable tables, or has scanned pages, which would be missed."""
    if any(page.source is not TextSource.TEXT_LAYER for page in pages):
        return None
    table = _Table()
    targets: list[str | None] = []
    try:
        with pdfplumber.open(path) as document:
            for page in document.pages:
                table.ended = False
                for grid in page.extract_tables():
                    for cells in grid:
                        targets = _read_cells(table, targets, [cell or "" for cell in cells])
                page.close()
    except Exception as error:  # pdfminer raises many kinds on odd files.
        logger.warning("pdf_tables_unreadable", extra={"error_type": type(error).__name__})
        return None
    # Without lines between the rows, a cell holds a whole column.
    if any(len(row.dates) > 1 for row in table.rows):
        return None
    return table


def _read_cells(table: _Table, targets: list[str | None], cells: Sequence[str]) -> list[str | None]:
    """Add one row of a table. Returns the columns that apply from here on."""
    found = [columns.heading_target(cell) for cell in cells]
    if _is_heading([target for target in found if target]):
        table.found_heading = True
        table.has_balances = "balance" in found
        table.ended = False
        for target, cell in zip(found, cells, strict=True):
            _note_currency(table, target, cell)
        return found
    if not targets or len(targets) != len(cells):
        return targets
    row = _Row([])
    for target, cell in zip(targets, cells, strict=True):
        text = " ".join(cell.split())
        if text:
            _put(row, target, text)
    _add_row(table, row)
    return targets


def _note_currency(table: _Table, target: str | None, heading: str) -> None:
    found = marks_in(heading)
    if target in columns.MONEY_TARGETS and found:
        table.currencies.setdefault(str(target), set()).update(found)


def _put(row: _Row, target: str | None, text: str) -> None:
    dates = list(find_dates(text, yearless=True)) if target in columns.DATE_TARGETS else []
    if target == "txn_date" and dates:
        row.dates = dates
    elif target == "value_date":
        row.value_date = dates[0] if dates else None
    elif target == "reference":
        row.reference.append(text)
    elif target in columns.MONEY_TARGETS or target == "type":
        row.cells[str(target)] = text
    else:
        row.description.append(text)


def _is_heading(targets: Sequence[str]) -> bool:
    found = set(targets)
    return (
        len(found) >= _MIN_HEADINGS
        and bool(found & columns.DATE_TARGETS)
        and bool(found & columns.MONEY_TARGETS)
    )


def _add_row(table: _Table, row: _Row) -> None:
    """Merge continuation lines, and set balances and totals apart from transactions."""
    description = " ".join(row.description)
    amounts = row.cells.keys() & columns.MONEY_TARGETS
    has_flow = any(_is_flow(row.cells[key]) for key in amounts & columns.FLOW_TARGETS)
    kind = columns.summary_kind(description)
    if kind is None and "balance" in amounts and not has_flow:
        kind = columns.mentioned_summary(description)
    if kind and amounts:
        _add_summary(table, row, kind, has_flow)
        return
    if row.dates:
        table.ended = False
    elif table.ended or columns.TOTAL.search(description):
        # A note below the table, or a payment to a company such as Total. Without a date it is
        # reported, so that somebody looks at it.
        if has_flow:
            table.rows.append(row)
        return
    elif table.rows:
        previous = table.rows[-1]
        waits = not previous.cells.keys() & columns.FLOW_TARGETS
        if not amounts or waits:
            # The same transaction goes on. Its amount may stand on the last line.
            previous.description += row.description
            previous.reference += row.reference
            previous.cells = row.cells | previous.cells
            return
        # The date is printed only for the first transaction of a day.
        row.dates = previous.dates
    # Without a date it is kept too, so that it is reported and not lost.
    if row.dates or has_flow:
        table.rows.append(row)
        if not table.closing_is_final:
            table.closing, table.closing_is_final = None, True


def _is_flow(text: str) -> bool:
    """Whether money moved. Amounts that cannot be read count too."""
    return amount_to_minor(split_marker(text)[0]) != 0


def _add_summary(table: _Table, row: _Row, kind: str, has_flow: bool) -> None:
    description = " ".join(row.description)
    table.summary_currencies |= marks_in(description).union(
        *(marks_of_amount(row.cells[key]) for key in row.cells.keys() & columns.MONEY_TARGETS)
    )
    value = _only_amount(row)
    if kind == "opening":
        # "Balance brought forward" is repeated on every page; the first one counts.
        if table.opening is None and not table.rows:
            table.opening = value
    else:
        table.ended = True
        if kind == "closing" and value is not None:
            table.closing = value
            table.closing_is_final = not columns.FORWARD.search(description)
    if row.dates and has_flow:
        flows = [row.cells[key] for key in ("debit", "credit", "amount") if key in row.cells]
        amount = next((minor for text in flows if (minor := _signed_balance(text))), 0)
        balance = _signed_balance(row.cells.get("balance"))
        label = description[:_SHOWN_CHARACTERS]
        table.summaries.append(SummaryRow(label, len(table.rows), kind, amount, balance))


def _only_amount(row: _Row) -> int | None:
    keys = ("balance", "amount", "credit", "debit")
    return _signed_balance(next((row.cells[key] for key in keys if key in row.cells), None))


# --- Positions ---


@dataclass(frozen=True, slots=True)
class _Column:
    target: str
    x0: float
    x1: float
    text: str


_Edges = dict[str, tuple[float, float]]


def _from_positions(pages: Sequence[PageText]) -> _Table:
    """Words are sorted into rows by height, and into columns by the headings above them."""
    table = _Table()
    headings: list[_Column] = []
    edges: _Edges = {}
    for page in pages:
        if not page.tokens:
            continue
        lines = page_lines(page)
        table.ended = False
        start = 0
        for index in range(len(lines)):
            found, used = _find_headings(lines, index)
            if found:
                headings, start = found, index + used
                table.found_heading = True
                table.has_balances = "balance" in {column.target for column in found}
                for column in found:
                    _note_currency(table, column.target, column.text)
                break
        if headings:
            body = lines[start:]
            whole = _without_cents(headings, body)
            edges = _money_columns(headings, body, whole) or edges
            _read_lines(table, headings, edges, body, whole)
    return table


def _find_headings(lines: Sequence[Line], index: int) -> tuple[list[_Column], int]:
    """The columns that start at this line, and how many lines their headings take."""
    single = _match_headings([[token] for token in lines[index].tokens])
    if single:
        return single, 1
    if index + 1 < len(lines):
        double = _match_headings(_stack(lines[index].tokens, lines[index + 1].tokens))
        lower = _match_headings([[token] for token in lines[index + 1].tokens])
        # The line above a complete heading is a title, such as "EUR account 12345".
        if len(double) > len(lower):
            return double, 2
    return [], 0


def _stack(upper: Sequence[Token], lower: Sequence[Token]) -> list[list[Token]]:
    """Words above each other, as in a heading over two lines."""
    groups: list[list[Token]] = [[token] for token in upper]
    for token in lower:
        middle = (token.box[0] + token.box[2]) / 2
        above = [
            group
            for group in groups
            if min(item.box[0] for item in group) - 0.01
            <= middle
            <= max(item.box[2] for item in group) + 0.01
        ]
        if above:
            above[0].append(token)
        else:
            groups.append([token])
    return sorted(groups, key=lambda group: min(token.box[0] for token in group))


def _match_headings(groups: Sequence[Sequence[Token]]) -> list[_Column]:
    found: dict[str, _Column] = {}
    words = sum(len(group) for group in groups)
    # "Debit" and "Credit" far apart are two headings; "Debit/Credit" close together is one.
    reach = 2 * character_width([token for group in groups for token in group])
    used = 0
    position = 0
    while position < len(groups):
        for size in range(min(_MAX_HEADING_WORDS, len(groups) - position), 0, -1):
            joined = groups[position : position + size]
            if any(_gap(left, right) > reach for left, right in pairwise(joined)):
                continue
            tokens = [token for group in joined for token in group]
            text = " ".join(token.text for token in tokens)
            target = columns.heading_target(text)
            if target:
                x0 = min(token.box[0] for token in tokens)
                x1 = max(token.box[2] for token in tokens)
                found.setdefault(target, _Column(target, x0, x1, text))
                used += len(tokens)
                position += size
                break
        else:
            position += 1
    # Sentences may contain such words too; a heading has little else.
    if used < _HEADING_SHARE * words or not _is_heading(list(found)):
        return []
    return list(found.values())


def _gap(left: Sequence[Token], right: Sequence[Token]) -> float:
    return min(token.box[0] for token in right) - max(token.box[2] for token in left)


@dataclass(frozen=True, slots=True)
class _Money:
    text: str
    first: int
    last: int
    x0: float
    x1: float


_AMOUNT_TEXT = re.compile(
    # Also amounts that cannot be read, such as 9.341.56, so that they are noticed.
    r"[-+(]?(?:[A-Z]{1,3}|[A-Z]{0,2}\$|[\u00a2-\u00a5\u20a0-\u20bf])?[-+]?(?:\d[\d,.]*)?[.,]\d{2}"
    r"(?:[\u00a2-\u00a5\u20a0-\u20bf]|z\u0142|[A-Z]{3})?\)?[-+]?(?:CR|DR|OD|C|D)?\)?",
    re.IGNORECASE,
)
_AFTER_AMOUNT = re.compile(r"CR|DR|OD|C|D|-|\+", re.IGNORECASE)
_BEFORE_AMOUNT = re.compile(r"-|\+|[A-Z]{2,3}")


# Amounts of currencies without cents, which look like any other number.
_WHOLE_AMOUNT = re.compile(
    r"[-+(]?(?:[A-Z]{1,3}|[\u00a2-\u00a5\u20a0-\u20bf])?[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)\)?[-+]?(?:CR|DR|OD)?\)?",
    re.IGNORECASE,
)
# How far such an amount may stand from the edge of its heading.
_WHOLE_REACH = 0.03


def _money_in(line: Line, wanted: Sequence[_Column] | None = None) -> list[_Money]:
    """Amounts with two decimals, together with a sign or CR/DR printed next to them.

    With ``wanted``, amounts without decimals that stand under one of these headings.
    """
    found = []
    tokens = line.tokens
    limit = 2 * character_width(tokens)
    for index, token in enumerate(tokens):
        if wanted is None:
            if not _AMOUNT_TEXT.fullmatch(token.text):
                continue
        elif not _WHOLE_AMOUNT.fullmatch(token.text) or not any(
            min(abs(token.box[0] - column.x0), abs(token.box[2] - column.x1)) <= _WHOLE_REACH
            for column in wanted
        ):
            continue
        text, first, last = token.text, index, index
        after = tokens[index + 1] if index + 1 < len(tokens) else None
        while (
            after
            and last < index + 2
            and after.box[0] - tokens[last].box[2] <= limit
            and (_AFTER_AMOUNT.fullmatch(after.text) or known_currency(after.text))
        ):
            text, last = f"{text} {after.text}", last + 1
            after = tokens[last + 1] if last + 1 < len(tokens) else None
        before = tokens[index - 1] if index else None
        if (
            before
            and token.box[0] - before.box[2] <= limit
            and (_BEFORE_AMOUNT.fullmatch(before.text) or known_currency(before.text))
            and amount_to_minor(f"{before.text}{token.text}") is not None
        ):
            text, first = f"{before.text}{text}", index - 1
        found.append(_Money(text, first, last, token.box[0], token.box[2]))
    return found


def _money_headings(headings: Sequence[_Column]) -> list[_Column]:
    return sorted(
        (column for column in headings if column.target in columns.MONEY_TARGETS),
        key=lambda column: column.x0,
    )


def _without_cents(headings: Sequence[_Column], body: Sequence[Line]) -> list[_Column] | None:
    """The headings of amounts when none of them has decimals, as in yen."""
    return None if any(_money_in(line) for line in body) else _money_headings(headings)


def _money_columns(
    headings: Sequence[_Column], body: Sequence[Line], whole: Sequence[_Column] | None
) -> _Edges:
    """Where the amounts of each column really stand.

    Headings are often aligned differently from the amounts below them, so the amounts are
    grouped by their common edge first, and the groups are then given to the headings in order.
    """
    wanted = _money_headings(headings)
    amounts = [money for line in body for money in _money_in(line, whole)]
    by_right = _clusters(amounts, lambda money: money.x1)
    by_left = _clusters(amounts, lambda money: money.x0)
    groups = by_left if len(by_left) < len(by_right) else by_right
    # Amounts inside descriptions stand anywhere, so their groups are the smallest.
    groups = sorted(sorted(groups, key=len, reverse=True)[:_MAX_CLUSTERS], key=_middle)
    if not groups or not wanted:
        return {}
    size = min(len(groups), len(wanted))
    spans = [(mean(m.x0 for m in group), mean(m.x1 for m in group)) for group in groups]

    def cost(choice: tuple[tuple[int, ...], tuple[int, ...]]) -> float:
        distance = sum(
            _distance(spans[group], wanted[column]) for group, column in zip(*choice, strict=True)
        )
        left_out = sum(len(group) for i, group in enumerate(groups) if i not in choice[0])
        # An amount far from every heading, as in "Fee GBP 4.00", takes no column.
        return distance + 0.02 * left_out + _FAR * (size - len(choice[0]))

    chosen = min(
        (
            (some_groups, some_columns)
            for used in range(1, size + 1)
            for some_groups in combinations(range(len(groups)), used)
            for some_columns in combinations(range(len(wanted)), used)
        ),
        key=cost,
    )
    return {wanted[column].target: spans[group] for group, column in zip(*chosen, strict=True)}


def _clusters(amounts: Sequence[_Money], edge: Callable[[_Money], float]) -> list[list[_Money]]:
    groups: list[list[_Money]] = []
    for money in sorted(amounts, key=edge):
        if groups and edge(money) - edge(groups[-1][-1]) <= _SAME_EDGE:
            groups[-1].append(money)
        else:
            groups.append([money])
    return groups


def _middle(group: Sequence[_Money]) -> float:
    return mean((money.x0 + money.x1) / 2 for money in group)


def _distance(span: tuple[float, float], column: _Column) -> float:
    return min(
        abs(span[0] - column.x0),
        abs(span[1] - column.x1),
        abs(sum(span) - column.x0 - column.x1) / 2,
    )


def _read_lines(
    table: _Table,
    headings: Sequence[_Column],
    edges: _Edges,
    body: Sequence[Line],
    whole: Sequence[_Column] | None,
) -> None:
    texts = sorted(
        (column for column in headings if column.target not in columns.MONEY_TARGETS),
        key=lambda column: column.x0,
    )
    # Descriptions start here, or a little earlier when the heading is centred.
    indent = min(
        (column.x0 for column in texts if column.target not in columns.DATE_TARGETS),
        default=0.0,
    )
    usual_height = median(line.box[3] - line.box[1] for line in body) if body else 0.0
    bottom: float | None = None
    for line in body:
        if _match_headings([[token] for token in line.tokens]):
            continue
        row = _read_line(line, texts, edges, whole)
        if not row.dates and not row.cells:
            # A continuation follows directly and is indented like a description. Anything else
            # is a footer or a note.
            follows = bottom is not None and line.box[1] - bottom <= 1.5 * usual_height
            if not follows or line.box[0] < indent - 0.03:
                bottom = None
                continue
        _add_row(table, row)
        # Text below the totals does not belong to a transaction.
        bottom = None if table.ended else line.box[3]


def _read_line(
    line: Line, texts: Sequence[_Column], edges: _Edges, whole: Sequence[_Column] | None
) -> _Row:
    row = _Row([])
    taken: set[int] = set()
    for money in _money_in(line, whole):
        # Amounts that share no edge with a column belong to the description.
        target = min(edges, key=lambda key: _edge_distance(money, edges[key]), default=None)
        if (
            target is None
            or target in row.cells
            or _edge_distance(money, edges[target]) > 3 * _SAME_EDGE
        ):
            continue
        row.cells[target] = money.text
        taken |= set(range(money.first, money.last + 1))
    for found in find_dates(line.text, yearless=True):
        covered = line.token_range(found.start, found.end)
        indexes = {index for index, token in enumerate(line.tokens) if token in covered}
        if not covered or indexes & taken:
            continue
        x0, x1 = covered[0].box[0], covered[-1].box[2]
        column = _text_column(texts, x0, x1)
        if not row.dates and (found.start == 0 or column == "txn_date"):
            row.dates.append(found)
        elif column == "value_date" and row.value_date is None:
            row.value_date = found
        else:
            continue
        taken |= indexes
    for index, token in enumerate(line.tokens):
        if index in taken:
            continue
        column = _text_column(texts, token.box[0], token.box[2])
        if column == "reference":
            row.reference.append(token.text)
        elif column == "type" and "type" not in row.cells:
            row.cells["type"] = token.text
        else:
            row.description.append(token.text)
    return row


def _edge_distance(money: _Money, span: tuple[float, float]) -> float:
    return min(abs(money.x0 - span[0]), abs(money.x1 - span[1]))


def _text_column(texts: Sequence[_Column], x0: float, x1: float) -> str | None:
    """The last text column that starts before this word."""
    found = None
    for column in texts:
        if column.x0 - 0.01 <= x0 or column.x0 <= (x0 + x1) / 2 <= column.x1:
            found = column.target
    return found


# --- From printed rows to transactions ---


def _add_balances(table: _Table, text: SearchableText) -> None:
    """Opening and closing balances are often printed in a summary outside the table."""
    dates = [spot.spot for spot in text.dates]
    pages = {line.page for line in text.lines}
    has_cents = any(amount.has_decimals for amount in text.amounts)
    for amount in text.amounts:
        spot = amount.spot
        in_date = any(d.line == spot.line and d.start <= spot.start < d.end for d in dates)
        if in_date or (has_cents and not amount.has_decimals):
            continue
        label = text.labels(spot).nearest
        kind = columns.summary_kind(label)
        # A balance carried to the next page is neither the first nor the last one.
        if columns.FORWARD.search(label) and len(pages) > 1:
            continue
        value = amount.minor
        if re.match(r"(?i)\s?(?:DR|OD)\b", text.lines[spot.line].text[spot.end :]):
            value = -abs(value)
        if table.opening is None and kind == "opening":
            table.opening = value
        if table.closing is None and kind == "closing":
            table.closing = value


def _general_currencies(table: _Table, text: SearchableText) -> set[str]:
    """What the document says about all amounts. Descriptions of transactions do not count."""
    above = _lines_above_table(text)
    found: set[str] = set(table.summary_currencies)
    for title in above:
        found |= marks_in(title)
    for line in text.lines[len(above) :]:
        if not any(date.start <= 1 for date in find_dates(line.text, yearless=True)):
            found |= said_of_all_amounts(line.text)
    return found | table.currencies.get("balance", set())


def _lines_above_table(text: SearchableText) -> list[str]:
    """The bank's heading, where a code such as USD stands beside the account number."""
    paid = {amount.spot.line for amount in text.amounts}
    above = []
    for index, line in enumerate(text.lines):
        is_dated = any(date.start <= 1 for date in find_dates(line.text, yearless=True))
        if _find_headings(text.lines, index)[0] or (is_dated and index in paid):
            break
        above.append(line.text)
    return above


def _signed_balance(text: str | None) -> int | None:
    if text is None:
        return None
    amount, marker = split_marker(re.sub(r"(?i)\s*OD$", " DR", text))
    minor = amount_to_minor(amount)
    return -abs(minor) if minor is not None and marker == "DR" else minor


def _finish(table: _Table, text: SearchableText, order: DateOrder | None) -> StatementResult:
    amounts = _directed_amounts(table, _lines_above_table(text))
    currencies = RowCurrencies(_general_currencies(table, text))
    uncertain: list[str] = []
    calendar = _Calendar([row.dates[0] for row in table.rows if row.dates], text, order)
    rows: list[TransactionRow] = []
    skipped = []
    for number, (row, amount) in enumerate(zip(table.rows, amounts, strict=True), 1):
        text_of_row = " ".join(row.description)[:_SHOWN_CHARACTERS]
        if amount is None:
            skipped.append(SkippedRow(number, f'No amount could be read for "{text_of_row}".'))
            continue
        if _is_filled(row, "debit") and _is_filled(row, "credit"):
            both = f'Both debit and credit are filled in for "{text_of_row}".'
            skipped.append(SkippedRow(number, both))
            continue
        if not row.dates:
            skipped.append(SkippedRow(number, f'The amount for "{text_of_row}" has no date.'))
            continue
        day, reason = calendar.resolve(row.dates[0])
        minor, direction = amount
        if direction.value is None:
            reason = "It is not clear whether this is money in or money out."
        if day is None or direction.value is None:
            skipped.append(SkippedRow(number, reason or "The date could not be read."))
            continue
        if not direction.is_certain:
            uncertain.append(text_of_row)
        value_day = calendar.resolve(row.value_date)[0] if row.value_date else None
        rows.append(
            TransactionRow(
                line_no=len(rows) + 1,
                txn_date=day.isoformat(),
                description=" ".join(" ".join(row.description).split()),
                direction=direction.value,
                amount_minor=minor,
                value_date=value_day.isoformat() if value_day else None,
                reference=" ".join(row.reference) or None,
                balance_minor=_signed_balance(row.cells.get("balance")),
                currency=currencies.of_row(_row_currencies(row, table)),
            )
        )
    issues = [*calendar.issues, *currencies.issues, *direction_issues(uncertain)]
    if skipped:
        issues.append(f"{len(skipped)} row(s) could not be read. First: {skipped[0].reason}")
    printed = [row.cells["balance"] for row in table.rows if "balance" in row.cells]
    unreadable = sum(_signed_balance(text) is None for text in printed)
    if unreadable:
        issues.append(f"The balance of {unreadable} row(s) could not be read.")
    if rows and table.has_balances and not printed:
        issues.append("There is a balance column, but no balances could be read from it.")
    if rows:
        issues += summary_issues(table.summaries, rows, table.opening, table.closing)
        issues += balance_issues(rows, table.opening, table.closing)
    elif not skipped:
        issues.append("No transactions were found in this statement.")
    return StatementResult(
        tuple(rows),
        tuple(skipped),
        tuple(issues),
        opening_minor=table.opening,
        closing_minor=table.closing,
    )


def _row_currencies(row: _Row, table: _Table) -> list[set[str]]:
    """What the amount says about its currency, then its column, then the balance beside it."""
    used = [target for target in ("debit", "credit", "amount") if _is_filled(row, target)]
    headings = [table.currencies.get(target, set()) for target in used]
    others = set().union(*table.currencies.values()) if not any(headings) else set()
    return [
        *(marks_of_amount(row.cells[target]) for target in used),
        *headings,
        marks_of_amount(row.cells.get("balance", "")),
        others,
    ]


def _is_filled(row: _Row, target: str) -> bool:
    return target in row.cells and _is_flow(row.cells[target])


def _directed_amounts(table: _Table, titles: Sequence[str]) -> list[tuple[int, Direction] | None]:
    """The amount of each row and where the money went. None when no amount could be read."""
    flows = [_flow(row) for row in table.rows]
    readable = [flow for flow in flows if flow]
    rows = zip(table.rows, flows, strict=True)
    is_card = is_card_account(
        titles, [(" ".join(row.description), flow) for row, flow in rows if flow]
    )
    decided = iter(decide_directions(readable, table.opening, is_card=is_card))
    return [(abs(flow.minor), next(decided)) if flow else None for flow in flows]


def _flow(row: _Row) -> Flow | None:
    balance = _signed_balance(row.cells.get("balance"))
    for target, column in (("debit", "DEBIT"), ("credit", "CREDIT")):
        text, marker = split_marker(row.cells.get(target, ""))
        minor = amount_to_minor(text)
        if minor:
            return Flow(minor, column, direction_of(marker or ""), balance)
    text, marker = split_marker(row.cells.get("amount", ""))
    minor = amount_to_minor(text)
    if not minor:
        return None
    said = {direction_of(each or "") for each in (marker, row.cells.get("type"))} - {None}
    if len(said) > 1:
        # The type is treated like a column that the marker contradicts.
        return Flow(minor, direction_of(row.cells["type"]), direction_of(marker or ""), balance)
    return Flow(minor, None, next(iter(said), None), balance)


class _Calendar:
    """Settles the order of day and month, and missing years, for the statement as a whole."""

    def __init__(
        self, dates: Sequence[DateText], text: SearchableText, order: DateOrder | None
    ) -> None:
        self.issues: list[str] = []
        # Then none of the short dates can be trusted, also those that look fine.
        self._year_first = any(may_start_with_year(date.text) for date in dates)
        self._start, self._end = _period(text)
        self._order = self._choose(dates, order)

    def _choose(self, dates: Sequence[DateText], order: DateOrder | None) -> DateOrder | None:
        possible = [each for each in DateOrder if all(self._read(date, each) for date in dates)]
        if order in possible:
            return order
        if len(possible) == 1:
            if order is not None:
                read_as = "day/month" if possible[0] is DateOrder.DMY else "month/day"
                self.issues.append(
                    "The dates do not follow the order of day and month chosen for this batch. "
                    f"They were read as {read_as}."
                )
            return possible[0]
        # The period in words tells which reading fits: 01/02 in "1 to 28 February 2026".
        fitting = [each for each in possible if all(self._fits(date, each) for date in dates)]
        return fitting[0] if len(fitting) == 1 else None

    def _fits(self, printed: DateText, order: DateOrder) -> bool:
        day = self._read(printed, order)
        if day is None or self._start is None or self._end is None or self._start == self._end:
            return False
        return self._start - _YEAR_SLACK <= day <= self._end + _YEAR_SLACK

    def _read(self, printed: DateText, order: DateOrder) -> date | None:
        if printed.year is not None:
            return printed.readings(printed.year).get(order)
        if self._end is None:
            return None
        # The latest such day that is not after the end of the statement.
        for year in (self._end.year + 1, self._end.year, self._end.year - 1):
            day = printed.readings(year).get(order)
            if day and day <= self._end + _YEAR_SLACK:
                return day
        return None

    def resolve(self, printed: DateText) -> tuple[date | None, str | None]:
        if printed.year is None and self._end is None:
            return None, f'"{printed.text}" has no year, and the statement does not show one.'
        if self._year_first and re.fullmatch(r"\d{2}\D+\d{2}\D+\d{2}", printed.text):
            return None, f'"{printed.text}": {YEAR_FIRST}.'
        readings = {order: self._read(printed, order) for order in DateOrder}
        distinct = {day for day in readings.values() if day}
        if not distinct:
            return None, f'"{printed.text}" does not exist.'
        day = distinct.pop() if len(distinct) == 1 else None
        if day is None and self._order:
            day = readings[self._order]
        if day is None:
            return None, f'"{printed.text}": {AMBIGUOUS_DATE}.'
        problem = implausible(day)
        return (None, f'"{printed.text}": {problem}.') if problem else (day, None)


def _period(text: SearchableText) -> tuple[date | None, date | None]:
    """The first and last clear date in the document, close enough to be one period."""
    days = sorted(
        day for spot in text.dates if (day := spot.date.resolve(None)) and not implausible(day)
    )
    if days:
        end = days[-1]
        return next(day for day in days if end - day <= _MAX_PERIOD), end
    for line in text.lines:
        # "Statement for January 2026"
        found = re.search(r"(?i)\b[a-z]{3,9}\.? 20\d{2}\b", line.text)
        month = next(find_dates(f"1 {found.group()}"), None) if found else None
        first = month.resolve(None) if month else None
        if first:
            next_month = (first + timedelta(days=31)).replace(day=1)
            return first, next_month - timedelta(days=1)
    return None, None


# --- The model ---


def _from_model(
    pages: Sequence[PageText],
    text: SearchableText,
    order: DateOrder | None,
    extractor: Extractor,
) -> tuple[StatementResult, tuple[ExtractionAttempt, ...]]:
    """Rows as the model sees them. Only those whose date and amount are printed are kept."""
    attempts: list[ExtractionAttempt] = []
    issues = [USED_LLM]
    table = _Table(found_heading=True)
    rejected = 0
    for chunk in _chunks(pages):
        try:
            answer = extractor.ask_rows([chunk], len(attempts) + 1)
        except ExtractionFailedError as error:
            raise ExtractionFailedError(
                error.code,
                error.message,
                (*attempts, *error.attempts),
                retryable=error.retryable,
            ) from error
        attempts += answer.attempts
        issues += [issue for issue in answer.issues if issue not in issues]
        printed = SearchableText([chunk])
        used: set[tuple[int, int]] = set()
        for entry in answer.data["transactions"]:
            row = _verified(entry, printed, used)
            if row is None:
                rejected += 1
            else:
                table.rows.append(row)
    if not table.rows:
        raise ExtractionFailedError(
            "NO_TABLE_FOUND",
            "No transactions were found in this statement. Check that it is a bank statement, "
            "or upload it as a spreadsheet.",
            tuple(attempts),
        )
    _add_balances(table, text)
    result = _finish(table, text, order)
    if rejected:
        issues.append(
            f"{rejected} row(s) given by the AI were left out, because their date or amount is "
            "not in the document."
        )
    issues += result.issues
    return (
        replace(result, issues=tuple(issues), used_llm=True),
        tuple(attempts),
    )


def _chunks(pages: Sequence[PageText]) -> list[PageText]:
    """Pieces small enough for the model to answer in full."""
    chunks = []
    for page in pages:
        lines = page.text.splitlines()
        for start in range(0, len(lines), _CHUNK_LINES):
            piece = "\n".join(lines[start : start + _CHUNK_LINES])
            if any(char.isdigit() for char in piece):
                chunks.append(
                    PageText(page.number, page.source, page.engine, piece, (), page.mean_confidence)
                )
    return chunks


def _verified(
    entry: dict[str, object], text: SearchableText, used: set[tuple[int, int]]
) -> _Row | None:
    """The row, if its amount is printed on or just below a line with its date."""
    dates = list(find_dates(str(entry.get("date") or ""), yearless=True))
    given = {
        target: amount_to_minor(str(entry[target]))
        for target in ("debit", "credit", "amount", "balance")
        if entry.get(target)
    }
    target = next((key for key in ("debit", "credit", "amount") if given.get(key)), None)
    if len(dates) != 1 or target is None:
        return None
    wanted = abs(given[target] or 0)
    dated = [
        index
        for index, line in enumerate(text.lines)
        if any(
            found.day_month == dates[0].day_month for found in find_dates(line.text, yearless=True)
        )
    ]
    for amount in text.amounts:
        place = (amount.spot.line, amount.spot.start)
        near = any(0 <= amount.spot.line - line <= _ROW_REACH for line in dated)
        if abs(amount.minor) != wanted or place in used or not near:
            continue
        used.add(place)
        cells = {target: minor_to_text(wanted)}
        balance = given.get("balance")
        if balance is not None and any(
            abs(other.minor) == abs(balance) and 0 <= other.spot.line - amount.spot.line <= 1
            for other in text.amounts
        ):
            cells["balance"] = minor_to_text(balance)
        return _Row(dates, [str(entry.get("description") or "")], [], cells)
    return None
