"""What the model may help with in matching: reading unclear bank descriptions and explaining
candidates that the rules cannot tell apart (docs/phase-3-contract.md section 4).

Nothing it says changes a status, a score's gates or an amount. Names and references it reads are
kept only if they are in the description.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.engines.similarity import contains_name
from app.engines.types import AiHint, InvoiceFact, TransactionFact
from app.pipelines.model_calls import ChatModel, ask
from app.pipelines.normalise import identifier, minor_to_text
from app.pipelines.resources import load_prompt, load_schema
from app.pipelines.types import ExtractionFailedError, PageText, TextSource

READ_FILES = ("descriptions_v1", "descriptions_1_0")
EXPLAIN_FILES = ("explanation_v1", "explanation_1_0")
LINES_PER_CALL = 25
MAX_DESCRIPTION = 300
MAX_EXPLANATION = 600
MAX_OPTIONS = 3
MAX_APPROVED = 5
_MIN_REFERENCE = 4
_LETTERS = "ABC"


@dataclass(frozen=True, slots=True)
class MatchOption:
    """One possible pairing. The invoice differs when several invoices fit the same payment."""

    invoice: InvoiceFact
    transaction: TransactionFact


@dataclass(frozen=True, slots=True)
class MatchQuestion:
    invoice: InvoiceFact
    # The best first; three are used.
    options: tuple[MatchOption, ...]
    # Matches of this supplier in the batch that a person approved; five are used.
    approved: tuple[MatchOption, ...] = ()


class MatchAssistant:
    """Both methods may raise ``PipelineError``; matching then goes on without them."""

    def __init__(self, llm: ChatModel) -> None:
        self._llm = llm

    @property
    def model(self) -> str:
        return self._llm.model

    def read_descriptions(self, lines: Sequence[tuple[int, str]]) -> dict[int, AiHint]:
        """Hints by transaction id. Lines the model could not answer for are left out."""
        texts = sorted({_clean(text)[:MAX_DESCRIPTION] for _, text in lines} - {""})
        read: dict[str, AiHint] = {}
        for start in range(0, len(texts), LINES_PER_CALL):
            chunk = texts[start : start + LINES_PER_CALL]
            try:
                read |= self._read_chunk(chunk)
            except ExtractionFailedError as error:
                if error.code != "SCHEMA_ERROR":
                    raise
        return {
            key: read[cleaned]
            for key, text in lines
            if (cleaned := _clean(text)[:MAX_DESCRIPTION]) in read
        }

    def _read_chunk(self, texts: Sequence[str]) -> dict[str, AiHint]:
        prompt, schema = READ_FILES
        numbered = "\n".join(f"{number}: {text}" for number, text in enumerate(texts, 1))
        answer = ask(self._llm, load_prompt(prompt), load_schema(schema), [_page(numbered)])
        found: dict[str, AiHint] = {text: AiHint() for text in texts}
        for entry in answer.data["lines"]:
            index = entry["line"] - 1
            if 0 <= index < len(texts):
                found[texts[index]] = checked_hint(texts[index], entry)
        return found

    def explain(self, question: MatchQuestion) -> str | None:
        """Plain text of at most 600 characters, or None when the model has nothing useful."""
        options = question.options[:MAX_OPTIONS]
        if not options:
            return None
        prompt, schema = EXPLAIN_FILES
        try:
            answer = ask(
                self._llm, load_prompt(prompt), load_schema(schema), [_page(facts(question))]
            )
        except ExtractionFailedError as error:
            if error.code == "SCHEMA_ERROR":
                return None
            raise
        return explanation(answer.data, options)


def checked_hint(description: str, entry: dict[str, Any]) -> AiHint:
    """Only what is written in the description is kept."""
    counterparty = _clean(entry.get("counterparty") or "")[:120] or None
    if counterparty and not contains_name(description, counterparty):
        counterparty = None
    text = identifier(description) or ""
    references = tuple(
        dict.fromkeys(
            reference
            for raw in entry.get("references") or []
            if (reference := _clean(raw)[:60])
            and len(norm := identifier(reference) or "") >= _MIN_REFERENCE
            and re.search(r"\d", norm)
            and norm in text
        )
    )
    return AiHint(counterparty, references)


def facts(question: MatchQuestion) -> str:
    """What the model is told, in plain lines."""
    invoice = question.invoice
    lines = [f"Invoice: {_invoice(invoice)}", "", "Candidates:"]
    for letter, option in zip(_LETTERS, question.options[:MAX_OPTIONS], strict=False):
        other = "" if option.invoice.id == invoice.id else f"invoice {_invoice(option.invoice)}; "
        lines.append(f"{letter}: {other}payment {_payment(option.transaction)}")
    if question.approved:
        lines += ["", "Earlier approved matches of this supplier:"]
        lines += [
            f"- invoice {option.invoice.number or 'without a number'} with payment "
            f"{_payment(option.transaction)}"
            for option in question.approved[:MAX_APPROVED]
        ]
    return "\n".join(lines)


def _invoice(invoice: InvoiceFact) -> str:
    total = minor_to_text(invoice.total_minor) if invoice.total_minor is not None else "unknown"
    return (
        f"number {invoice.number or 'unknown'}, supplier {invoice.supplier or 'unknown'}, "
        f"dated {invoice.invoice_date or 'unknown'}, total {total} {invoice.currency}"
    )


def _payment(line: TransactionFact) -> str:
    reference = f', reference "{_clean(line.reference or "")}"' if line.reference else ""
    return (
        f"{line.txn_date}, {minor_to_text(line.amount_minor)} {line.currency}, "
        f'description "{_clean(line.description)[:MAX_DESCRIPTION]}"{reference}'
    )


def explanation(data: dict[str, Any], options: Sequence[MatchOption]) -> str | None:
    text = _clean(str(data.get("explanation") or ""))
    letter = data.get("preferred")
    index = _LETTERS.find(letter) if isinstance(letter, str) and letter else -1
    prefix = ""
    if 0 <= index < len(options):
        line = options[index].transaction
        number = options[index].invoice.number or "without a number"
        prefix = (
            f"Prefers {letter}: invoice {number} with the payment of "
            f"{minor_to_text(line.amount_minor)} on {line.txn_date}. "
        )
    result = (prefix + text).strip()
    if not result:
        return None
    if len(result) > MAX_EXPLANATION:
        result = result[: MAX_EXPLANATION - 3].rsplit(" ", 1)[0] + "..."
    return result


def _page(text: str) -> PageText:
    return PageText(1, TextSource.TEXT_LAYER, None, text, (), 1.0)


def _clean(text: str) -> str:
    """One line without control characters, so that a description cannot pose as several."""
    return " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]", " ", text).split())
