"""Invoices and receipts: the model copies values, and everything it says is then checked."""

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any

from app.models.enums import DocType
from app.pipelines import labels
from app.pipelines.classify import is_credit_note
from app.pipelines.confidence import (
    CRITICAL_FIELDS,
    PARTLY_READ_LIMIT,
    REVIEW_THRESHOLD,
    score_fields,
)
from app.pipelines.currencies import labelled_currencies, said_of_all_amounts
from app.pipelines.grounding import AmountSpot, DateSpot, SearchableText, Spot, best_spot
from app.pipelines.model_calls import Answer, ChatModel, ask
from app.pipelines.normalise import (
    ABBREVIATED_SUFFIXES,
    AMBIGUOUS_CURRENCIES,
    AMBIGUOUS_DATE,
    CURRENCIES,
    YEAR_FIRST,
    amount_to_minor,
    currency_names,
    find_dates,
    identifier,
    implausible,
    may_start_with_year,
    minor_to_text,
    resolve_currency,
)
from app.pipelines.resources import load_prompt, load_schema
from app.pipelines.tidy import tidy_document, tidy_rows
from app.pipelines.totals import PrintedTotals, is_explained
from app.pipelines.types import (
    DateOrder,
    ExtractedField,
    ExtractionAttempt,
    ExtractionFailedError,
    ExtractionResult,
    LineItem,
    PageText,
    TextSource,
)

INVOICE_FIELDS = (
    "invoice_number",
    "supplier_name",
    "supplier_tax_id",
    "supplier_address",
    "invoice_date",
    "due_date",
    "currency",
    "subtotal",
    "tax",
    "total",
    "po_number",
)
RECEIPT_FIELDS = (
    "receipt_number",
    "payee_name",
    "payment_date",
    "amount",
    "currency",
    "payment_method",
    "reference_text",
    "referenced_invoice_number",
)
_FIELDS = {DocType.INVOICE: INVOICE_FIELDS, DocType.RECEIPT: RECEIPT_FIELDS}
_FILES = {
    DocType.INVOICE: ("invoice_v3", "invoice_1_2"),
    DocType.RECEIPT: ("receipt_v2", "receipt_1_1"),
}
_DATE_FIELDS = frozenset({"invoice_date", "due_date", "payment_date"})
_AMOUNT_FIELDS = frozenset({"subtotal", "tax", "total", "amount"})
_NUMBER_FIELDS = frozenset({"invoice_number", "receipt_number", "po_number"})
_PARTY_FIELDS = frozenset({"supplier_name", "payee_name"})

_DECIMAL_COMMA_AMOUNT = re.compile(r"\d[\d. ]*,\d{2}(?!\d)")
_THREE_DECIMALS = re.compile(r"(?<![\d.,])\d[\d,]*\.\d{3}(?![\d.,]\d|\d)")
_MONEY_HEADING = re.compile(r"(?i)\b(?:amount|price|value)\b")
_WRITTEN_AS = "Written as "
_FROM_LABEL = "The AI gave no usable value, so this was read from the label in the document."
_NOT_FOUND = "The AI gave this value, but it was not found in the document."
_MAX_QUANTITY = 1_000_000_000


class Extractor:
    def __init__(self, llm: ChatModel) -> None:
        self._llm = llm

    def extract(
        self,
        doc_type: DocType,
        pages: Sequence[PageText],
        batch_currency: str,
        date_order: DateOrder | None,
    ) -> tuple[ExtractionResult, tuple[ExtractionAttempt, ...]]:
        """Raises ``ExtractionFailedError``, or ``ValueError`` for other kinds of documents."""
        if doc_type not in _FILES:
            raise ValueError(f"{doc_type} is not extracted by the model")
        prompt, schema = _FILES[doc_type]
        answer = ask(self._llm, load_prompt(prompt), load_schema(schema), pages, tidy=tidy_document)
        checker = _Checker(doc_type, answer.data, pages, batch_currency, date_order)
        result = checker.result()
        if answer.issues:
            # The model saw only part of the document, so what is missing may contradict it.
            capped = tuple(_at_most(field, PARTLY_READ_LIMIT) for field in result.fields)
            result = replace(result, fields=capped)
        return replace(result, issues=answer.issues + result.issues), answer.attempts

    def needs_review(
        self, doc_type: DocType, result: ExtractionResult, threshold: float = REVIEW_THRESHOLD
    ) -> bool:
        """``threshold`` is the setting ``review_confidence_threshold``."""
        critical = CRITICAL_FIELDS.get(doc_type, frozenset())
        unsure = {
            field.name
            for field in result.fields
            if field.confidence is not None and field.confidence < threshold
        }
        sure = {field.name for field in result.fields if field.value and field.is_grounded}
        # The model read something else than what was put in its place (scenario E10).
        replaced = {
            field.name for field in result.fields if field.model_value is not None and field.issue
        }
        return (
            bool(result.issues)
            or not critical <= sure
            or bool(critical & replaced)
            or bool(critical & unsure)
        )

    def ask_label(self, text: str, options: list[str]) -> str | None:
        """For ``classify``. None when the model has no valid answer."""
        page = PageText(1, TextSource.TEXT_LAYER, None, text, (), 1.0)
        schema = load_schema("classify_1_0")
        try:
            answer = ask(self._llm, load_prompt("classify_v1"), schema, [page])
        except ExtractionFailedError as error:
            if error.code == "SCHEMA_ERROR":
                return None
            raise
        label = str(answer.data["doc_type"])
        return label if label in options else None

    def ask_rows(self, pages: Sequence[PageText], first_attempt: int) -> Answer:
        """For ``read_statement``: rows as the model sees them, still unchecked."""
        return ask(
            self._llm,
            load_prompt("statement_v1"),
            load_schema("statement_1_0"),
            pages,
            tidy=tidy_rows,
            first_attempt=first_attempt,
        )


# --- Checking ---


@dataclass(frozen=True, slots=True)
class _Reading:
    """A field with the amount behind it, if it is one."""

    field: ExtractedField
    minor: int | None = None
    spots: tuple[AmountSpot, ...] = ()


class _Checker:
    """Compares one answer of the model with the text of the document.

    A value of an essential field that is not in the document is kept and marked, so that a
    reviewer sees it. For other fields it is dropped, because nobody might look at it.
    """

    def __init__(
        self,
        doc_type: DocType,
        data: dict[str, Any],
        pages: Sequence[PageText],
        batch_currency: str,
        date_order: DateOrder | None,
    ) -> None:
        self._doc_type = doc_type
        self._data = data
        self._pages = pages
        self._text = SearchableText(pages)
        self._batch_currency = batch_currency
        self._date_order = date_order
        self._critical = CRITICAL_FIELDS[doc_type]
        self._issues: list[str] = []
        # Whether amounts agree with each other: 1 or 0, by field. Missing means not checkable.
        self._consistency: dict[str, float] = {}

    def result(self) -> ExtractionResult:
        readings = {name: self._read(name) for name in _FIELDS[self._doc_type]}
        items: tuple[LineItem, ...] = ()
        self._check_kind(readings)
        if self._doc_type is DocType.INVOICE:
            items = self._line_items()
            self._check_several_invoices()
        printed = PrintedTotals(self._text, self._item_lines(items))
        if self._doc_type is DocType.INVOICE:
            self._check_arithmetic(readings, items, printed)
        self._check_printed_totals(readings, printed)
        fields = tuple(reading.field for reading in readings.values())
        scored = score_fields(fields, self._pages, self._consistency)
        return ExtractionResult(scored, items, tuple(self._issues))

    def _agree(self, names: Sequence[str], agrees: bool) -> None:
        for name in names:
            self._consistency[name] = min(self._consistency.get(name, 1.0), float(agrees))

    def _read(self, name: str) -> _Reading:
        if name in _DATE_FIELDS:
            return _Reading(self._date(name))
        if name in _AMOUNT_FIELDS:
            return self._amount(name)
        if name == "currency":
            return _Reading(self._currency())
        return _Reading(self._words(name))

    def _string(self, name: str) -> str | None:
        return _clean(self._data.get(name))

    def _evidence(self, name: str) -> str:
        return _clean(self._data["evidence"].get(name)) or ""

    def _unconfirmed(self, name: str, value: str) -> ExtractedField:
        """A value that is not in the document."""
        if name in self._critical:
            return ExtractedField(name, value, is_grounded=False, issue=_NOT_FOUND)
        issue = f'The AI gave "{value}", which was not found in the document, so it was left out.'
        return replace(_empty(name, issue), model_value=value)

    def _score(self, name: str) -> Callable[[Spot], float]:
        """How well a place in the document fits the field."""
        own, other = labels.OWN.get(name), labels.OTHER.get(name)
        evidence = self._text.find(self._evidence(name))

        def score(spot: Spot) -> float:
            label = self._text.labels(spot)
            points = 0.0
            if other and other.search(label.nearest):
                points -= 2
            elif own and own.search(label.nearest):
                points += 3
            if any(e.line == spot.line and e.start <= spot.start < e.end for e in evidence):
                points += 1
            return points

        return score

    # --- Names and numbers ---

    def _words(self, name: str) -> ExtractedField:
        value = self._string(name)
        if name in _NUMBER_FIELDS:
            value = _only_number(value)
        spots = self._text.find(value) if value else []
        if not spots and name in _NUMBER_FIELDS:
            labelled = self._labelled_number(name)
            if labelled:
                return _instead(labelled, value)
        if value is None:
            return _empty(name)
        spot = best_spot(spots, self._score(name))
        if name in _PARTY_FIELDS:
            spot = self._party(name, spots) or spot
        if spot is None:
            loose = self._text.find_loosely(value)
            if loose is None or name in _NUMBER_FIELDS:
                return self._unconfirmed(name, value)
            return ExtractedField(name, value, True, loose.page, loose.box)
        # What is printed counts, not the model's copy of it.
        printed = self._printed_name(spot) if name in _PARTY_FIELDS else spot.text
        printed = " ".join(printed.split())
        if name in _NUMBER_FIELDS and not any(self._has_label(name, each) for each in spots):
            # Another number stands at the label of this field, for example in the next column.
            labelled = self._labelled_number(name)
            if labelled and identifier(labelled.value) != identifier(printed):
                return _instead(labelled, printed)
        if name == "invoice_number":
            self._check_number_label(spot)
        return ExtractedField(name, printed, True, spot.page, spot.box)

    def _labelled_number(self, name: str) -> ExtractedField | None:
        """The only number that is printed right after or below a label for this field."""
        found: dict[str, Spot] = {}
        for spot in self._text.numbers:
            if self._has_label(name, spot):
                found.setdefault(identifier(spot.text) or spot.text, spot)
        if len(found) != 1:
            return None
        spot = next(iter(found.values()))
        return ExtractedField(name, spot.text, True, spot.page, spot.box, _FROM_LABEL)

    def _has_label(self, name: str, spot: Spot) -> bool:
        """Whether the label of the field stands directly before or above this place."""
        label = self._text.labels(spot)
        other = labels.OTHER.get(name)
        if other and (other.search(label.left) or other.search(label.above)):
            return False
        # What stands to the left may be another column.
        return any(
            not re.search(r"\w", text[match.end() :])
            for text in (label.left, label.above)
            for match in labels.OWN[name].finditer(text)
        )

    def _printed_name(self, spot: Spot) -> str:
        """With the full stop of "Ltd." and a closing bracket, which searching ignores."""
        text = self._text.lines[spot.line].text
        if text[spot.start : spot.end] != spot.text:
            return spot.text  # It continues on the next line.
        end = spot.end
        if text[end : end + 1] == ")" and spot.text.count("(") > spot.text.count(")"):
            end += 1
        last_word = spot.text.split()[-1].casefold()
        if text[end : end + 1] == "." and last_word in ABBREVIATED_SUFFIXES:
            end += 1
        return text[spot.start : end]

    def _party(self, name: str, spots: Sequence[Spot]) -> Spot | None:
        """Where the supplier is named other than as the customer."""
        if not spots:
            return None
        for spot in spots:
            label = self._text.labels(spot)
            if not (labels.CUSTOMER.search(label.left) or labels.CUSTOMER.search(label.above)):
                return spot
        role = "supplier" if name == "supplier_name" else "payee"
        self._issues.append(
            f"The name read as the {role} only appears as the customer. Check who issued this."
        )
        return spots[0]

    def _labelled_invoice_numbers(self) -> dict[str, str]:
        """Numbers printed right after "Invoice no.", by their normalised form."""
        numbers = {}
        for line in self._text.lines:
            for match in labels.INVOICE_NUMBER_VALUE.finditer(line.text):
                value = match["value"]
                is_date = any(value in date.text for date in find_dates(line.text))
                if not is_date and not labels.OTHER_INVOICE.search(line.text[: match.start()]):
                    numbers[identifier(value) or value] = value
        return numbers

    def _check_number_label(self, spot: Spot) -> None:
        numbers = self._labelled_invoice_numbers()
        if len(numbers) == 1 and identifier(spot.text) not in numbers:
            other = next(iter(numbers.values()))
            self._issues.append(
                f'"{other}" is labelled as the invoice number, but "{spot.text}" was read.'
            )
        label = self._text.labels(spot).nearest
        own, other_label = labels.OWN["invoice_number"], labels.OTHER["invoice_number"]
        if not numbers and other_label.search(label) and not own.search(label):
            self._issues.append(
                f'"{spot.text}" was read as the invoice number, but it stands at "{label[:40]}".'
            )

    def _check_several_invoices(self) -> None:
        numbers = self._labelled_invoice_numbers()
        if len(numbers) > 1:
            listed = ", ".join(list(numbers.values())[:5])
            self._issues.append(
                f"This file seems to contain several invoices ({listed}). Only one was read. "
                "Split the file and upload each invoice separately."
            )

    # --- Dates ---

    def _date(self, name: str) -> ExtractedField:
        """The date is read again from the printed text: the model's conversion is only a hint."""
        converted = self._string(name)
        printed = self._string(f"{name}_raw") or ""
        spots = self._date_spots(printed) or self._date_spots(self._evidence(name))
        if converted and len(spots) != 1:
            # The text quoted several dates or none, so the conversion has to choose.
            spots = [
                spot for spot in (spots or self._text.dates) if converted in _iso_readings(spot)
            ]
        if not spots:
            raw = printed or converted
            labelled = self._labelled_date(name)
            if labelled:
                return _instead(labelled, converted or raw)
            if raw is None or (not converted and not any(find_dates(raw))):
                return _empty(name)
            return self._unconfirmed(name, converted or self._resolved(raw) or raw)
        score = self._score(name)
        chosen = max(spots, key=lambda spot: score(spot.spot))
        self._check_date_label(name, chosen, score)
        read = self._read_date(name, chosen)
        # A wrong conversion of the right date needs no attention: the printed date counts.
        return read if converted in {None, read.value} else replace(read, model_value=converted)

    def _read_date(self, name: str, chosen: DateSpot) -> ExtractedField:
        spot, date = chosen.spot, chosen.date
        day = date.resolve(self._date_order)
        reason = None
        if may_start_with_year(spot.text):
            reason = YEAR_FIRST
        elif day is None:
            reason = AMBIGUOUS_DATE if date.readings(date.year) else "This date does not exist"
        else:
            reason = implausible(day)
        if reason or day is None:
            issue = f'Written as "{spot.text}". {reason}.'
            return ExtractedField(name, None, False, spot.page, spot.box, issue)
        return ExtractedField(name, day.isoformat(), True, spot.page, spot.box)

    def _labelled_date(self, name: str) -> ExtractedField | None:
        spots = [spot for spot in self._text.dates if self._has_label(name, spot.spot)]
        if not spots or any(spot.date.day_month != spots[0].date.day_month for spot in spots):
            return None
        read = self._read_date(name, spots[0])
        return read if read.issue else replace(read, issue=_FROM_LABEL)

    def _date_spots(self, text: str) -> list[DateSpot]:
        """Places in the document with the dates that are in this text."""
        wanted = [(date.year, date.day_month) for date in find_dates(text)]
        return [
            spot for spot in self._text.dates if (spot.date.year, spot.date.day_month) in wanted
        ]

    def _resolved(self, raw: str) -> str | None:
        for date in find_dates(raw):
            day = date.resolve(self._date_order)
            return day.isoformat() if day else None
        return None

    def _check_date_label(
        self, name: str, chosen: DateSpot, score: Callable[[Spot], float]
    ) -> None:
        """The due date is sometimes read as the invoice date, or the other way round."""
        if name not in self._critical or self._has_label(name, chosen.spot):
            return
        for spot in self._text.dates:
            own = self._has_label(name, spot.spot) and score(spot.spot) >= score(chosen.spot)
            if own and spot.date.day_month != chosen.date.day_month:
                title = name.replace("_", " ")
                self._issues.append(
                    f'"{spot.spot.text}" is labelled as the {title}, but "{chosen.spot.text}" '
                    "was read."
                )
                return

    # --- Money ---

    def _amount(self, name: str) -> _Reading:
        value = self._string(name)
        minor = amount_to_minor(value)
        spots = [spot for spot in self._text.amounts if abs(spot.minor) == minor]
        if minor is None or not spots:
            missing = self._missing_amount(name, value, minor)
            labelled = self._labelled_amount(name)
            # Something that is printed but cannot be read safely is not replaced.
            if labelled is None or (missing.field.issue or "").startswith(_WRITTEN_AS):
                return missing
            if value is None or (minor == 0 and labelled.minor == 0):
                return labelled
            return replace(labelled, field=_instead(labelled.field, value))
        kinds = _WANTED_KINDS[name]

        def score(amount: AmountSpot) -> tuple[float, bool, int]:
            label = self._text.labels(amount.spot)
            kind = labels.amount_kind(label.nearest)
            points = 0.0 if kind is None else kinds.get(kind, -2.0)
            # Of equals the last one: totals stand below the items.
            return points, amount.has_decimals, amount.spot.line

        best = max(spots, key=score)
        field = ExtractedField(name, minor_to_text(minor), True, best.spot.page, best.spot.box)
        return _Reading(field, minor, tuple(spots))

    def _missing_amount(self, name: str, value: str | None, minor: int | None) -> _Reading:
        """Why there is no amount, or the amount marked as not found."""
        comma = self._decimal_comma(name, value)
        if comma:
            issue = f'{_WRITTEN_AS}"{comma}". Amounts with a decimal comma are not read.'
            return _Reading(replace(_empty(name, issue), model_value=value))
        decimals = self._three_decimals(name, value)
        if decimals:
            issue = f'{_WRITTEN_AS}"{decimals}". Amounts with three decimals are not read.'
            return _Reading(replace(_empty(name, issue), model_value=value))
        if minor is None or value is None:
            return _Reading(_empty(name, f'"{value}" is not an amount.' if value else None))
        if minor == 0 and name not in self._critical:
            return _Reading(_empty(name))  # "No tax" in other words.
        field = self._unconfirmed(name, minor_to_text(minor))
        return _Reading(field, minor if field.value else None)

    def _labelled_amount(self, name: str) -> _Reading | None:
        """The amount on the line with the label of this field, if the document is clear."""
        for kind in _LABELS_IN_ORDER[name]:
            spots = [
                amount
                for amount in self._text.amounts
                if amount.has_decimals
                and labels.amount_kind(self._text.labels(amount.spot).left) is kind
            ]
            if not spots:
                continue
            minors = sorted({abs(amount.minor) for amount in spots})
            if len(minors) > 1:
                listed = ", ".join(map(minor_to_text, minors[:4]))
                issue = f"The AI gave no usable amount. The document shows {listed} for this."
                return _Reading(_empty(name, issue))
            spot = spots[-1].spot
            text = minor_to_text(minors[0])
            field = ExtractedField(name, text, True, spot.page, spot.box, _FROM_LABEL)
            return _Reading(field, minors[0], tuple(spots))
        return None

    def _decimal_comma(self, name: str, value: str | None) -> str | None:
        """The amount as printed with a decimal comma, such as 1.080,00."""
        quoted = _DECIMAL_COMMA_AMOUNT.search(self._evidence(name))
        if quoted:
            return quoted.group()
        digits = re.sub(r"\D", "", value or "")
        for line in self._text.lines:
            for match in _DECIMAL_COMMA_AMOUNT.finditer(line.text):
                if digits and re.sub(r"\D", "", match.group()) == digits:
                    return match.group()
        return None

    def _three_decimals(self, name: str, value: str | None) -> str | None:
        """The amount as printed with three decimals, as in Kuwait. 1.234 may also be a thousand."""
        given = _plain_number(value) or _plain_number(self._evidence(name).split(" ")[-1])
        if given is None:
            return None
        for line in self._text.lines:
            for match in _THREE_DECIMALS.finditer(line.text):
                if _plain_number(match.group()) == given:
                    return match.group()
        return None

    def _currency(self) -> ExtractedField:
        field = self._printed_currency()
        given = self._string("currency")
        return field if given in {None, field.value} else replace(field, model_value=given)

    def _printed_currency(self) -> ExtractedField:
        value = self._string("currency")
        found = self._text.currencies
        at_amounts = self._currencies_of_amounts()
        marks = {mark for mark, _ in found} | at_amounts
        codes = {mark for mark in marks if mark in CURRENCIES or re.fullmatch("[A-Z]{3}", mark)}
        signs = {mark for mark in marks if mark in AMBIGUOUS_CURRENCIES}
        if signs & at_amounts and not codes & at_amounts:
            # "$" stands at the total, so EUR in the bank details is not its currency.
            possible = set().union(*(AMBIGUOUS_CURRENCIES[sign] for sign in signs & at_amounts))
            codes &= possible
        code: str | None = None
        issue = None
        if value in codes:
            code = value
        elif len(codes) == 1:
            code = next(iter(codes))
        elif not codes and signs:
            sign = "$" if "$" in signs else min(signs)
            possible = set(AMBIGUOUS_CURRENCIES[sign])
            # Which dollar it is depends on where the documents come from.
            likely = {"$": "USD", "\u00a5": "JPY"}.get(sign, min(possible))
            code = self._batch_currency if self._batch_currency in possible else likely
            issue = f'Only "{sign}" is printed. {code} was assumed.'
            if sign != "$":
                self._issues += filter(None, [resolve_currency({sign})[1]])
        if len(codes) > 1 and codes & at_amounts != {code}:
            self._issues.append(resolve_currency(codes)[1] or "Several currencies are printed.")
        unknown = {mark for mark in marks if mark.startswith("?")}
        if unknown and code is None:
            self._issues.append(resolve_currency(unknown)[1] or "")
        if code is None:
            reason = "Several currencies are" if codes else "No currency is"
            issue = f"{reason} printed. The currency of the batch was used."
            return ExtractedField("currency", self._batch_currency, False, issue=issue)
        spots = [spot for mark, spot in found if mark == code or mark in signs]
        spot = best_spot(spots, self._score("currency"))
        return ExtractedField(
            "currency", code, True, spot.page if spot else None, spot.box if spot else None, issue
        )

    def _currencies_of_amounts(self) -> set[str]:
        """Currencies in the lines of totals, after "Currency:" and in headings of amounts."""
        marks: set[str] = set()
        for index, line in enumerate(self._text.lines):
            marks |= labelled_currencies(line.text) | said_of_all_amounts(line.text)
            if labels.amount_kind(line.text) in _SUMMARY_KINDS or _MONEY_HEADING.search(line.text):
                marks |= {mark for mark, spot in self._text.currencies if spot.line == index}
                marks |= currency_names(line.text)
        return marks

    # --- Line items ---

    def _line_items(self) -> tuple[LineItem, ...]:
        items = []
        unknown = 0
        used: set[int] = set()
        for entry in self._data.get("line_items") or []:
            description = _clean(entry.get("description"))
            quantity = self._quantity(entry.get("quantity"))
            row = self._row_of(description, used)
            if row is not None:
                used.add(row.line)
            amount = self._line_amount(entry.get("amount"), row)
            unit_price = self._line_amount(entry.get("unit_price"), row)
            if row is not None and self._is_summary(row, description):
                continue  # The model sometimes adds the subtotal or total as an item.
            if row is not None and (amount is None or unit_price is None):
                unit_price, amount = _complete(quantity, unit_price, amount, self._printed(row))
            if description and row is None and not self._text.find_loosely(description):
                description = None
            if description is None and amount is None:
                continue
            unknown += amount is None and _clean(entry.get("amount")) is not None
            items.append(LineItem(description, quantity, unit_price, amount))
        if unknown:
            self._issues.append(
                f"The amount of {unknown} line item(s) could not be found in the document."
            )
        return tuple(items)

    def _row_of(self, description: str | None, used: set[int]) -> Spot | None:
        """Where the item is printed. Equal descriptions belong to different rows."""
        spots = self._text.find(description) if description else []
        with_amounts = [spot for spot in spots if self._printed(spot)]
        unused = [spot for spot in with_amounts if spot.line not in used]
        return next(iter(unused or with_amounts or spots), None)

    def _printed(self, row: Spot) -> list[int]:
        """Prices to the right of a description, with two decimals."""
        return [
            amount.minor
            for amount in self._text.amounts
            if amount.spot.line == row.line and amount.spot.start >= row.end and amount.has_decimals
        ]

    def _is_summary(self, row: Spot, description: str | None) -> bool:
        kind = labels.amount_kind(description or "")
        text = self._text.lines[row.line].text
        # "Tax advice" is a service. A summary row holds a single amount and starts with its name.
        return (
            kind in _SUMMARY_KINDS
            and row.start == 0
            and len(self._printed(row)) == 1
            and (not re.search(r"\d", text[row.end :].split(".")[0].split(",")[0][:-3]))
        )

    def _line_amount(self, value: Any, row: Spot | None) -> int | None:
        """The amount, if it is printed, preferably in the row of the item. May be negative."""
        minor = amount_to_minor(_clean(value))
        if minor is None:
            return None
        printed = self._printed(row) if row else []
        nearby = [each for each in printed if abs(each) == abs(minor)]
        if nearby:
            return nearby[-1]
        # Without a row to look at, a bare 7 could be a day or a quantity.
        known = {spot.minor for spot in self._text.amounts if row or spot.has_decimals}
        return minor if minor in known else -minor if -minor in known else None

    def _quantity(self, value: Any) -> float | None:
        if not isinstance(value, int | float) or not math.isfinite(value):
            return None
        if abs(value) > _MAX_QUANTITY:
            return None
        return float(value) if self._text.find(f"{value:g}") else None

    # --- The document as a whole ---

    def _check_kind(self, readings: dict[str, _Reading]) -> None:
        total = readings["total" if self._doc_type is DocType.INVOICE else "amount"]
        negative = bool(total.spots) and all(spot.minor < 0 for spot in total.spots)
        if negative or is_credit_note(self._pages):
            self._issues.append(
                "This looks like a credit note or refund, which has to be handled by hand."
            )

    def _check_arithmetic(
        self, readings: dict[str, _Reading], items: Sequence[LineItem], printed: PrintedTotals
    ) -> None:
        subtotal, tax, total = (readings[name].minor for name in ("subtotal", "tax", "total"))
        adjustments = printed.minors(labels.AmountKind.ADJUSTMENT)
        if total is None:
            return
        if subtotal is not None:
            difference = total - subtotal - (tax or 0)
            # Prices may already include the tax, but only if the document says so.
            included = tax is not None and total == subtotal and printed.includes_tax(total, tax)
            adds_up = included or is_explained(difference, adjustments)
            self._agree(["subtotal", "total"] + (["tax"] if tax is not None else []), adds_up)
            if not adds_up:
                self._issues.append(
                    f"The amounts do not add up: subtotal {minor_to_text(subtotal)} and tax "
                    f"{minor_to_text(tax or 0)} do not give the total {minor_to_text(total)}."
                )
        amounts = [item.amount_minor for item in items if item.amount_minor is not None]
        if not amounts or len(amounts) < len(items):
            return
        targets = [subtotal] if subtotal is not None else [total, total - (tax or 0)]
        targets.append(total)
        items_add_up = any(is_explained(target - sum(amounts), adjustments) for target in targets)
        self._agree(["subtotal" if subtotal is not None else "total"], items_add_up)
        if not items_add_up:
            self._issues.append(
                f"The line items add up to {minor_to_text(sum(amounts))}, which does not match "
                f"the {'subtotal' if subtotal is not None else 'total'} "
                f"{minor_to_text(targets[0])}."
            )

    def _item_lines(self, items: Sequence[LineItem]) -> frozenset[int]:
        return frozenset(
            spot.line
            for item in items
            if item.description
            for spot in self._text.find(item.description)
            if self._printed(spot)
        )

    def _check_printed_totals(self, readings: dict[str, _Reading], printed: PrintedTotals) -> None:
        """Whether the document calls the amount its total, and shows no other total or currency."""
        is_receipt = self._doc_type is DocType.RECEIPT
        reading = readings["amount" if is_receipt else "total"]
        read = reading.minor
        if read is None:
            return
        paid = set(printed.minors(labels.AmountKind.PAID))
        others = []
        if not is_receipt or paid != {read}:
            subtotal = None if is_receipt else readings["subtotal"].minor
            last_line = max((spot.spot.line for spot in reading.spots), default=-1)
            others = printed.contradicting(read, last_line, subtotal, is_receipt=is_receipt)
        name = "amount" if is_receipt else "total"
        if others:
            self._agree([name], agrees=False)
            listed = ", ".join(map(minor_to_text, others[:3]))
            self._issues.append(
                f"{minor_to_text(read)} was read as the total, but the document shows "
                f"{listed} next to the word total or amount due."
            )
        elif reading.spots and not printed.confirms(read, is_receipt=is_receipt):
            self._agree([name], agrees=False)
            self._issues.append(
                f"{minor_to_text(read)} was read as the total, but the document does not call "
                "it that."
            )
        elif not is_receipt and (earlier := printed.earlier_balance_in(read)):
            self._agree([name], agrees=False)
            self._issues.append(
                f"{minor_to_text(read)} may contain an unpaid balance of an earlier invoice "
                f"({minor_to_text(earlier)}). Enter only what this invoice adds."
            )
        self._check_total_currency(readings["currency"].field.value, reading)

    def _check_total_currency(self, currency: str | None, reading: _Reading) -> None:
        """Invoices may show the total in two currencies."""
        lines = {spot.spot.line for spot in reading.spots}
        totals = [
            {code for code, spot in self._text.currencies if spot.line == line} & CURRENCIES
            for line in lines
            if labels.amount_kind(self._text.lines[line].text) in _SUMMARY_KINDS
        ]
        marked = [codes for codes in totals if codes]
        if marked and not any(currency in codes for codes in marked):
            listed = ", ".join(sorted(set().union(*marked)))
            self._issues.append(
                f"The currency was read as {currency}, but the total is printed in {listed}."
            )


def _complete(
    quantity: float | None, unit_price: int | None, amount: int | None, printed: Sequence[int]
) -> tuple[int | None, int | None]:
    """Prices the model garbled, read from the row itself: unit price first, amount last.

    They are only used when quantity times unit price gives the amount.
    """
    if quantity is None:
        return unit_price, amount
    for index, price in enumerate(printed):
        for total in printed[index + 1 :]:
            fits = abs(round(quantity * price) - total) <= 1
            if fits and unit_price in {None, price} and amount in {None, total}:
                return price, total
    return unit_price, amount


_WANTED_KINDS = {
    "total": {labels.AmountKind.TOTAL: 3.0, labels.AmountKind.DUE: 2.0},
    "amount": {
        labels.AmountKind.TOTAL: 3.0,
        labels.AmountKind.PAID: 3.0,
        labels.AmountKind.DUE: 1.0,
    },
    "subtotal": {labels.AmountKind.SUBTOTAL: 3.0},
    "tax": {labels.AmountKind.TAX: 3.0},
}
_LABELS_IN_ORDER = {
    "subtotal": (labels.AmountKind.SUBTOTAL,),
    "tax": (labels.AmountKind.TAX,),
    "total": (labels.AmountKind.TOTAL, labels.AmountKind.DUE),
    "amount": (labels.AmountKind.PAID, labels.AmountKind.TOTAL),
}
_SUMMARY_KINDS = frozenset(
    {
        labels.AmountKind.SUBTOTAL,
        labels.AmountKind.TAX,
        labels.AmountKind.TOTAL,
        labels.AmountKind.DUE,
    }
)


_LABEL_WORDS = re.compile(
    r"^(?:(?:tax|sales|invoice|receipt|bill|number|num|no|ref|id|purchase|order)\b[\s.:#]*|[#:]\s*)+",
    re.IGNORECASE,
)


def _only_number(value: str | None) -> str | None:
    """Without words around the number: "Invoice no. INV-7 (Copy" -> "INV-7"."""
    if value is None:
        return None
    text = _LABEL_WORDS.sub("", re.sub(r"\s*[(\[][^)\]]*[)\]]?\s*$", "", value) or value)
    words = text.split()
    while words and not any(char.isdigit() for char in words[-1]):
        words.pop()
    return " ".join(words) or None


def _instead(labelled: ExtractedField, given: str | None) -> ExtractedField:
    """A value read from its label in place of what the model gave, if it gave anything."""
    if given is None or labelled.value is None:
        return replace(labelled, model_value=given)
    issue = f'The AI gave "{given}", but this is what stands at the label in the document.'
    return replace(labelled, issue=issue, model_value=given)


def _at_most(field: ExtractedField, limit: float) -> ExtractedField:
    if field.confidence is None or field.confidence <= limit:
        return field
    return replace(field, confidence=limit)


def _plain_number(text: str | None) -> Decimal | None:
    found = re.fullmatch(r"\d[\d,]*(?:\.\d+)?", text or "")
    return Decimal(found.group().replace(",", "")) if found else None


def _empty(name: str, issue: str | None = None) -> ExtractedField:
    return ExtractedField(name, None, is_grounded=False, issue=issue)


def _iso_readings(spot: DateSpot) -> set[str]:
    return {day.isoformat() for day in spot.date.readings(spot.date.year).values()}


def _clean(value: Any) -> str | None:
    """Without control characters, which JSON can smuggle in and databases dislike."""
    if not isinstance(value, str):
        return None
    text = re.sub(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]", " ", value)
    return " ".join(text.split()) or None
