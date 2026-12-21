import pytest
from pydantic import TypeAdapter, ValidationError

from app.schemas.common import PrintableText

TEXT = TypeAdapter(PrintableText)


@pytest.mark.parametrize(
    "value",
    [
        "January\u00a02026",
        "\u8acb\u6c42\u66f8\u3000\u4e00\u6708",
        "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645",
        "\U0001f468\u200d\U0001f4bb",
    ],
)
def test_ordinary_text_is_kept(value: str) -> None:
    assert TEXT.validate_python(value) == value


@pytest.mark.parametrize(
    "value",
    ["a\nb", "a\x00b", "a\u2028b", "invoice\u202efdp.exe", "a\u200bb", "a\ufeffb", "\u200d"],
)
def test_control_and_disguising_characters_are_rejected(value: str) -> None:
    with pytest.raises(ValidationError):
        TEXT.validate_python(value)
