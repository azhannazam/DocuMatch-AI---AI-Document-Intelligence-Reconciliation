import unicodedata
from typing import Annotated, Any, Generic, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

ItemT = TypeVar("ItemT")


# Zero-width joiners are part of normal spelling in several scripts and of many emoji.
_JOINERS = "\u200c\u200d"
# Control, invisible formatting (including direction overrides, which can disguise a name),
# lone surrogates, and line or paragraph separators.
_FORBIDDEN_CATEGORIES = {"Cc", "Cf", "Cs", "Zl", "Zp"}


def has_unprintable_characters(value: str) -> bool:
    return any(
        unicodedata.category(char) in _FORBIDDEN_CATEGORIES and char not in _JOINERS
        for char in value
    )


def _no_control_characters(value: str) -> str:
    if has_unprintable_characters(value):
        raise ValueError("must not contain control characters or line breaks")
    if value and not value.strip(_JOINERS):
        raise ValueError("must contain visible text")
    return value


def reject_null(value: Any) -> Any:
    """For PATCH fields that may be left out but not cleared."""
    if value is None:
        raise ValueError("must not be null")
    return value


PrintableText = Annotated[
    str, StringConstraints(strip_whitespace=True), AfterValidator(_no_control_characters)
]


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UserRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    display_name: str


class Page(BaseModel, Generic[ItemT]):
    items: list[ItemT]
    page: int
    page_size: int
    total: int
