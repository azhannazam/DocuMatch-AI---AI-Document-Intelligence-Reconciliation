"""Words on a page, put back into lines."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from statistics import median

from app.pipelines.types import Box, PageText, Token

# Words further apart than this many characters belong to different columns.
_COLUMN_GAP_CHARACTERS = 2.0
_SAME_LINE_OVERLAP = 0.5


@dataclass(frozen=True, slots=True)
class Line:
    page: int
    text: str
    tokens: tuple[Token, ...]
    # Where each token starts in ``text``.
    starts: tuple[int, ...]

    @property
    def box(self) -> Box:
        return union(token.box for token in self.tokens)

    def token_range(self, start: int, end: int) -> tuple[Token, ...]:
        """The tokens that a part of the text covers."""
        return tuple(
            token
            for token, first in zip(self.tokens, self.starts, strict=True)
            if first < end and start < first + len(token.text)
        )


def union(boxes: Iterable[Box]) -> Box:
    listed = list(boxes)
    return (
        min(box[0] for box in listed),
        min(box[1] for box in listed),
        max(box[2] for box in listed),
        max(box[3] for box in listed),
    )


def group_lines(tokens: Sequence[Token]) -> list[list[Token]]:
    """Tokens on the same height, each line from left to right, lines from top to bottom."""
    lines: list[list[Token]] = []
    spans: list[tuple[float, float]] = []
    for token in sorted(tokens, key=lambda item: item.box[1] + item.box[3]):
        top, bottom = token.box[1], token.box[3]
        best, best_overlap = None, _SAME_LINE_OVERLAP
        # Tokens arrive from top to bottom, so only the last few lines can still grow.
        for index in range(max(0, len(lines) - 4), len(lines)):
            line_top, line_bottom = spans[index]
            shared = min(bottom, line_bottom) - max(top, line_top)
            overlap = shared / max(min(bottom - top, line_bottom - line_top), 1e-6)
            if overlap > best_overlap:
                best, best_overlap = index, overlap
        if best is None:
            lines.append([token])
            spans.append((top, bottom))
        else:
            lines[best].append(token)
            # The median keeps one tall token from swallowing the next line.
            spans[best] = (
                median(item.box[1] for item in lines[best]),
                median(item.box[3] for item in lines[best]),
            )
    order = sorted(range(len(lines)), key=lambda index: spans[index][0] + spans[index][1])
    return [sorted(lines[index], key=lambda item: item.box[0]) for index in order]


def character_width(tokens: Sequence[Token]) -> float:
    widths = [(token.box[2] - token.box[0]) / len(token.text) for token in tokens if token.text]
    return median(widths) if widths else 0.01


def make_line(page: int, tokens: Sequence[Token]) -> Line:
    """Columns are kept apart by three spaces, which tells the model where one value ends."""
    width = character_width(tokens)
    text = ""
    starts = []
    previous: Token | None = None
    for token in tokens:
        if previous is not None:
            gap = token.box[0] - previous.box[2]
            text += "   " if gap > _COLUMN_GAP_CHARACTERS * width else " "
        starts.append(len(text))
        text += token.text
        previous = token
    return Line(page, text, tuple(tokens), tuple(starts))


def lines_of(number: int, tokens: Sequence[Token]) -> list[Line]:
    return [make_line(number, line) for line in group_lines(tokens)]


def page_lines(page: PageText) -> list[Line]:
    """The page's lines. Pages without tokens fall back to their text, without positions."""
    if page.tokens:
        return lines_of(page.number, page.tokens)
    return [
        Line(page.number, " ".join(line.split()), (), ())
        for line in page.text.splitlines()
        if line.strip()
    ]
