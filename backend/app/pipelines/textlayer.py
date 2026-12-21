"""The text stored inside a PDF, and whether it can be trusted.

pdfplumber is pure Python for everything used here. Only its ``to_image`` calls PDFium.
"""

import logging
import re
import unicodedata
from collections.abc import Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
import pdfplumber
from PIL import Image

from app.pipelines.types import Token

logger = logging.getLogger(__name__)

# Specification 9.3 step 3.
MIN_CHARACTERS = 50
_MIN_PRINTABLE_SHARE = 0.9

MAX_HIDDEN_SHARE = 0.5
# Shares of a letter's width.
_DIGIT_OVERLAP = 0.05
_LETTER_OVERLAP = 0.5
_MIN_CONTRAST = 25
# In points. Smaller print cannot be read by a person, but could mislead software.
_MIN_HEIGHT = 2.0
_MIN_VOWEL_SHARE = 0.2
_VOWEL_CHECK_LETTERS = 60
_UNMAPPED_GLYPH = re.compile(r"\(cid:\d+\)")
_COMMON_WORDS = re.compile(
    r"(?i)\b(the|of|and|to|for|date|total|invoice|receipt|amount|balance|number|description|page"
    r"|payment|account|tax|price|quantity|qty|unit|bank|no)\b"
)


class TextLayer:
    """Words of a PDF by page. Failures only mean that a page has to be read with OCR."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._pdf: Any = None

    def __enter__(self) -> "TextLayer":
        try:
            self._pdf = pdfplumber.open(self._path)
        except Exception as error:  # pdfminer raises many kinds on odd files.
            logger.warning("pdf_text_layer_unreadable", extra={"error_type": type(error).__name__})
        return self

    def __exit__(self, *_: object) -> None:
        if self._pdf is not None:
            self._pdf.close()

    def tokens(self, index: int) -> list[Token] | None:
        """None when the page has no text layer that can be read."""
        if self._pdf is None:
            return None
        try:
            page = self._pdf.pages[index]
            try:
                return _page_tokens(page)
            finally:
                page.close()  # Frees the parsed objects, which add up over 50 pages.
        except Exception as error:
            logger.warning("pdf_text_layer_unreadable", extra={"error_type": type(error).__name__})
            return None


def _page_tokens(page: Any) -> list[Token]:
    # What is visible is the crop box; pdfplumber measures from the media box.
    left, top, right, bottom = page.cropbox
    width, height = right - left, bottom - top
    # Bold type is often faked by printing the same letters twice.
    words = page.dedupe_chars(tolerance=1).extract_words(
        x_tolerance_ratio=0.2, y_tolerance=2, extra_attrs=["upright"], return_chars=True
    )
    words = [part for word in words for part in _split_overlap(word)]
    tokens = []
    for word in words:
        x0, x1 = (word["x0"] - left) / width, (word["x1"] - left) / width
        y0, y1 = (word["top"] - top) / height, (word["bottom"] - top) / height
        # Watermarks and notes in the margin would end up in the middle of lines.
        if word["bottom"] - word["top"] < _MIN_HEIGHT:
            continue
        if not _reads_left_to_right(word) or x1 <= 0 or x0 >= 1 or y1 <= 0 or y0 >= 1:
            continue
        box = tuple(round(min(1.0, max(0.0, value)), 5) for value in (x0, y0, x1, y1))
        text = unicodedata.normalize("NFKC", word["text"]).strip()
        if text:
            # Normalisation may introduce spaces, which tokens do not contain.
            tokens.append(Token(text.replace(" ", ""), 1.0, (box[0], box[1], box[2], box[3])))
    return tokens


def _reads_left_to_right(word: dict[str, Any]) -> bool:
    """False for text that runs up or down the page, or stands on its head."""
    return bool(word["upright"]) and word["chars"][0]["matrix"][0] > 0


def _split_overlap(word: dict[str, Any]) -> list[dict[str, Any]]:
    """Two texts that run into each other, such as a long reference and the amount beside it.

    Letters of one text follow each other exactly. A new text starts elsewhere, slightly over the
    end of the previous one.
    """
    chars = word["chars"]
    if not word["upright"] or len(chars) < 2:  # noqa: PLR2004
        return [word]
    parts = [[chars[0]]]
    for previous, char in pairwise(chars):
        overlap = previous["x1"] - char["x0"]
        width = min(previous["x1"] - previous["x0"], char["x1"] - char["x0"])
        # Kerning also overlaps letters a little, but not digits.
        digits = previous["text"].isdigit() and char["text"].isdigit()
        if (digits and overlap > _DIGIT_OVERLAP * width) or overlap > _LETTER_OVERLAP * width:
            parts.append([])
        parts[-1].append(char)
    if len(parts) == 1:
        return [word]
    return [
        {
            "text": "".join(char["text"] for char in part),
            "x0": min(char["x0"] for char in part),
            "x1": max(char["x1"] for char in part),
            "top": min(char["top"] for char in part),
            "bottom": max(char["bottom"] for char in part),
            "upright": True,
            "chars": part,
        }
        for part in parts
    ]


def visible(tokens: Sequence[Token], picture: Image.Image) -> list[Token]:
    """Drop words that cannot be seen on the rendered page, such as white text on white."""
    pixels = np.asarray(picture.convert("L"))
    height, width = pixels.shape
    seen = []
    for token in tokens:
        x0, y0, x1, y1 = token.box
        area = pixels[
            int(y0 * height) : max(int(y1 * height) + 1, int(y0 * height) + 1),
            int(x0 * width) : max(int(x1 * width) + 1, int(x0 * width) + 1),
        ]
        if area.size and int(area.max()) - int(area.min()) >= _MIN_CONTRAST:
            seen.append(token)
    return seen


def is_readable(text: str) -> bool:
    """Whether the characters are what the page shows. Broken fonts give other letters."""
    cleaned = _UNMAPPED_GLYPH.sub("\ufffd", text)
    characters = [char for char in cleaned if not char.isspace()]
    if not characters:
        return False
    if sum(map(_printable, characters)) / len(characters) <= _MIN_PRINTABLE_SHARE:
        return False
    letters = [char for char in cleaned.casefold() if "a" <= char <= "z"]
    if len(letters) < _VOWEL_CHECK_LETTERS or _COMMON_WORDS.search(cleaned):
        return True
    return sum(char in "aeiou" for char in letters) / len(letters) >= _MIN_VOWEL_SHARE


def is_usable(text: str) -> bool:
    return len(text.strip()) >= MIN_CHARACTERS and is_readable(text)


def _printable(char: str) -> bool:
    # Private use characters come from fonts without a mapping to Unicode.
    return char != "\ufffd" and unicodedata.category(char)[0] != "C"
