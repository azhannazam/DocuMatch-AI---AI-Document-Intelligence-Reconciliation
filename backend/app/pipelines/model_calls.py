"""Asking the model for JSON, checking the answer, and asking again (specification 9.4.3)."""

import json
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, NoReturn, Protocol

from app.pipelines.resources import Prompt, Schema
from app.pipelines.types import (
    ExtractionAttempt,
    ExtractionFailedError,
    PageText,
    PipelineError,
    RunStatus,
)

MAX_ATTEMPTS = 3
_PAGES_AFTER_TIMEOUT = 2
# Every change of size makes Ollama load the model again, so there are only two.
_CONTEXT_SIZES = (8192, 16384)
_ANSWER_TOKENS = 1500
_MAX_ANSWER_TOKENS = 4500
_REPAIR_TOKENS = 1000
_MAX_QUOTED_ANSWER = 1500
_MAX_ERRORS = 5
_MAX_ERROR_LENGTH = 200

TRUNCATED = (
    "The document is too long for the AI model. It only read the first and last pages, so check "
    "that nothing is missing."
)
SHORTENED_AFTER_TIMEOUT = (
    "The AI model needed too long, so it only read the first two pages. Check the rest yourself."
)


class ChatModel(Protocol):
    """What is needed of ``OllamaClient``."""

    model: str

    def chat(self, system: str, user: str, schema: dict[str, Any], *, num_ctx: int) -> str: ...


@dataclass(frozen=True, slots=True)
class Answer:
    data: dict[str, Any]
    attempts: tuple[ExtractionAttempt, ...]
    # What the model did not get to see, in words for a reviewer.
    issues: tuple[str, ...]


class _InvalidAnswerError(Exception):
    def __init__(self, status: RunStatus, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def ask(
    llm: ChatModel,
    prompt: Prompt,
    schema: Schema,
    pages: Sequence[PageText],
    *,
    tidy: Callable[[dict[str, Any]], None] | None = None,
    first_attempt: int = 1,
) -> Answer:
    """``tidy`` may bring values as printed into the form of the schema before they are checked.

    Raises ``ExtractionFailedError`` when there is no valid answer after three attempts.
    """
    attempts: list[ExtractionAttempt] = []
    issues: list[str] = []
    document, truncated = fit(pages)
    if truncated:
        issues.append(TRUNCATED)
    timed_out = False
    note = ""

    def fail(error: PipelineError) -> NoReturn:
        raise ExtractionFailedError(
            error.code, error.message, tuple(attempts), retryable=error.retryable
        ) from error

    while len(attempts) < MAX_ATTEMPTS:
        user = prompt.user(document) + note
        started = time.perf_counter()

        def record(
            status: RunStatus,
            raw: str | None,
            data: dict[str, Any] | None = None,
            error: str | None = None,
            started: float = started,
        ) -> None:
            attempts.append(
                ExtractionAttempt(
                    model_name=llm.model,
                    prompt_version=prompt.version,
                    schema_version=schema.version,
                    attempt=first_attempt + len(attempts),
                    status=status,
                    raw_response=raw,
                    parsed=data,
                    error=error,
                    duration_ms=round((time.perf_counter() - started) * 1000),
                )
            )

        try:
            raw = llm.chat(prompt.system, user, schema.guide, num_ctx=_context_size(user))
        except PipelineError as error:
            is_timeout = error.code == "LLM_TIMEOUT"
            record(
                RunStatus.TIMEOUT if is_timeout else RunStatus.LLM_ERROR, None, error=error.message
            )
            if not is_timeout or timed_out:
                fail(error)
            timed_out = True
            if len(pages) > _PAGES_AFTER_TIMEOUT:
                document, _ = fit(pages[:_PAGES_AFTER_TIMEOUT])
                issues = [SHORTENED_AFTER_TIMEOUT]
            note = ""
            continue
        try:
            data = _parse(raw, schema, tidy)
        except _InvalidAnswerError as error:
            record(error.status, raw, error=error.detail)
            note = _repair_note(raw, error.detail)
            continue
        record(RunStatus.SUCCESS, raw, data)
        return Answer(data, tuple(attempts), tuple(issues))
    fail(
        PipelineError(
            "SCHEMA_ERROR",
            "The AI model gave no usable answer for this document, even when asked "
            "again. Process it again, or enter the data yourself.",
        )
    )


def _parse(
    raw: str, schema: Schema, tidy: Callable[[dict[str, Any]], None] | None
) -> dict[str, Any]:
    try:
        data = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as error:
        raise _InvalidAnswerError(
            RunStatus.INVALID_JSON, f"Not valid JSON: {error}"[:_MAX_ERROR_LENGTH]
        ) from error
    if tidy is not None and isinstance(data, dict):
        tidy(data)
    errors = sorted(schema.validator.iter_errors(data), key=lambda item: list(map(str, item.path)))
    if errors:
        detail = "\n".join(
            f"{'.'.join(map(str, error.path)) or 'answer'}: {error.message[:_MAX_ERROR_LENGTH]}"
            for error in errors[:_MAX_ERRORS]
        )
        raise _InvalidAnswerError(RunStatus.SCHEMA_ERROR, detail)
    result: dict[str, Any] = data
    return result


def _reject_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not allowed")


def _repair_note(raw: str, detail: str) -> str:
    return (
        "\n\nYour previous output was invalid:\n"
        f"{neutralise(detail)}\n\nPrevious output:\n{neutralise(raw[:_MAX_QUOTED_ANSWER])}\n\n"
        "Return the whole JSON object again with these problems corrected."
    )


# --- The document text ---


def neutralise(text: str) -> str:
    """Keep document text from ending its own delimiters, or from using the model's control
    tokens such as <|im_end|>, which would let it pose as the system.
    """
    text = re.sub(r"<(\s*/?\s*document_text\b[^>]*)>?", r"[\1]", text, flags=re.IGNORECASE)
    return text.replace("<|", "< |").replace("|>", "| >")


def fit(pages: Sequence[PageText]) -> tuple[str, bool]:
    """The text to send, and whether some of it had to be left out (scenario E11).

    The first and last pages matter most: they hold the heading and the totals.
    """
    budget = _CONTEXT_SIZES[-1] - _MAX_ANSWER_TOKENS - 2 * _REPAIR_TOKENS
    texts = {index: neutralise(page.text) for index, page in enumerate(pages)}
    order = sorted(texts, key=lambda index: min(2 * index, 2 * (len(pages) - 1 - index) + 1))
    chosen: list[int] = []
    used = 0
    truncated = False
    for index in order:
        size = estimate_tokens(texts[index])
        if used + size > budget:
            truncated = True
            if chosen:
                break
            texts[index] = _shorten(texts[index], budget)
            size = budget
        chosen.append(index)
        used += size
    parts = []
    for index in sorted(chosen):
        # Page markers only help when there is more than one page.
        marker = f"--- page {pages[index].number} ---\n" if len(pages) > 1 else ""
        parts.append(marker + texts[index])
    return "\n".join(parts), truncated


def _shorten(text: str, budget: int) -> str:
    """Leave out the middle of a single very long page."""
    keep = int(len(text) * budget / max(estimate_tokens(text), 1)) // 2
    return f"{text[:keep]}\n[...]\n{text[-keep:]}"


def estimate_tokens(text: str) -> int:
    """On the high side. Qwen spends one token on every digit."""
    digits = sum(char.isdigit() for char in text)
    others = sum(not char.isalnum() and not char.isspace() for char in text)
    foreign = sum(ord(char) > 0x2FF for char in text)  # noqa: PLR2004 - beyond Latin letters
    letters = len(text) - digits - others - foreign
    return digits + others + 2 * foreign + letters // 3 + 1


def _context_size(user: str) -> int:
    # The answer repeats parts of the document, such as line items.
    question = estimate_tokens(user) + _REPAIR_TOKENS
    needed = question + min(_ANSWER_TOKENS + question // 2, _MAX_ANSWER_TOKENS)
    return next((size for size in _CONTEXT_SIZES if size >= needed), _CONTEXT_SIZES[-1])
