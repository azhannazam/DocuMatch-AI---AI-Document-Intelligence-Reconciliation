"""Prompts and JSON Schemas, which are kept as versioned files."""

import json
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

_APP = Path(__file__).resolve().parents[1]
_PLACEHOLDER = "{document}"


@dataclass(frozen=True, slots=True)
class Prompt:
    version: str
    system: str
    before: str
    after: str

    def user(self, document: str) -> str:
        """The document is put in as it is: braces in it mean nothing."""
        return f"{self.before}{document}{self.after}"


@dataclass(frozen=True, slots=True)
class Schema:
    version: str
    title: str
    # What answers must satisfy.
    content: dict[str, Any]
    # What the model is steered with. It has to give every field, and is free in how it writes
    # values. Forbidding a comma, or insisting on quotes around an amount, makes it garble amounts
    # or leave them out.
    guide: dict[str, Any]
    validator: Draft202012Validator


@lru_cache
def load_prompt(version: str) -> Prompt:
    text = (_APP / "prompts" / f"{version}.md").read_text(encoding="utf-8")
    system, separator, user = text.removeprefix("SYSTEM:\n").partition("\nUSER:\n")
    before, placeholder, after = user.partition(_PLACEHOLDER)
    if not separator or not placeholder:
        raise ValueError(f"The prompt {version} is incomplete")
    return Prompt(version, system.strip(), before, after.strip("\n"))


@lru_cache
def load_schema(version: str) -> Schema:
    content = json.loads((_APP / "json_schemas" / f"{version}.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(content)
    # "Invoice, schema version 1.2" -> "1.2"
    number = content["title"].rsplit(" ", 1)[-1]
    return Schema(number, version, content, _guide(content), Draft202012Validator(content))


def _guide(schema: dict[str, Any]) -> dict[str, Any]:
    guide = deepcopy(schema)
    for key in ("$schema", "title"):
        guide.pop(key, None)
    pending: list[Any] = [guide]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if isinstance(item.get("properties"), dict):
                item["required"] = list(item["properties"])
                item["additionalProperties"] = False
            if isinstance(item.get("type"), list | str):
                if item.get("format") == "amount":
                    item["type"] = ["number", "string", "null"]
                for key in ("pattern", "maxLength", "format"):
                    item.pop(key, None)
            pending += item.values()
    return guide
