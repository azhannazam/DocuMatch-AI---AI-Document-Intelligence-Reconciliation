"""Pages of a PDF as pictures. Everything that touches PDFium for the pipelines is here."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw
from PIL import Image

from app.pipelines.preprocess import MAX_OCR_SIDE
from app.pipelines.types import PipelineError

# PDFium is not thread-safe, and uploads use it as well.
from app.services.file_validation import _pdfium_lock as pdfium_lock

_POINTS_PER_INCH = 72
_PASSWORD_ERROR = 4
_FORM_DEPTH = 3


@dataclass(frozen=True, slots=True)
class Contents:
    """What is drawn on a page."""

    # The share of the text that nobody can see: invisible, or underneath a picture. Scanners add
    # such text, often badly read, and it can also be put there to mislead software.
    hidden_text: float
    # The share of the page covered by its largest picture.
    picture: float
    only_text: bool


class PdfPages:
    def __init__(self, path: Path) -> None:
        try:
            with pdfium_lock:
                self._document = pdfium.PdfDocument(path)
        except pdfium.PdfiumError as error:
            if error.err_code == _PASSWORD_ERROR:
                raise PipelineError(
                    "PDF_ENCRYPTED",
                    "This PDF is password-protected. Remove the password and upload it again.",
                ) from error
            raise PipelineError(
                "CORRUPT_FILE", "This PDF is damaged and cannot be opened."
            ) from error

    def __enter__(self) -> "PdfPages":
        return self

    def __exit__(self, *_: object) -> None:
        with pdfium_lock:
            self._document.close()

    def __len__(self) -> int:
        with pdfium_lock:
            return len(self._document)

    def render(self, index: int, dpi: int) -> Image.Image:
        try:
            with pdfium_lock:
                page = self._document[index]
                try:
                    # Posters and faulty page sizes must not exhaust the memory.
                    longest = max(*page.get_size(), 1.0)
                    scale = min(dpi / _POINTS_PER_INCH, MAX_OCR_SIDE / longest)
                    bitmap = page.render(scale=scale)
                    try:
                        # A copy, because the picture otherwise shares PDFium's memory.
                        picture: Image.Image = bitmap.to_pil().convert("RGB").copy()
                    finally:
                        bitmap.close()
                    return picture
                finally:
                    page.close()
        except pdfium.PdfiumError as error:
            raise PipelineError(
                "CORRUPT_FILE", f"Page {index + 1} of this PDF is damaged and cannot be shown."
            ) from error

    def contents(self, index: int) -> Contents:
        try:
            with pdfium_lock:
                page = self._document[index]
                try:
                    return _contents(page)
                finally:
                    page.close()
        except pdfium.PdfiumError:
            return Contents(hidden_text=0.0, picture=0.0, only_text=False)


def _contents(page: Any) -> Contents:
    width, height = page.get_size()
    texts: list[tuple[float, float, bool]] = []
    covered = 0
    largest = 0.0
    only_text = True
    # Objects are listed in drawing order, so later pictures cover earlier text.
    for item in page.get_objects(max_depth=_FORM_DEPTH):
        if item.type == pdfium_raw.FPDF_PAGEOBJ_TEXT:
            left, bottom, right, top = item.get_bounds()
            mode = pdfium_raw.FPDFTextObj_GetTextRenderMode(item.raw)
            invisible = mode == pdfium_raw.FPDF_TEXTRENDERMODE_INVISIBLE
            texts.append(((left + right) / 2, (bottom + top) / 2, invisible))
            continue
        if item.type != pdfium_raw.FPDF_PAGEOBJ_FORM:
            only_text = False
        # Positions inside forms are relative to the form, so they cannot be compared.
        if item.type == pdfium_raw.FPDF_PAGEOBJ_IMAGE and item.level == 0:
            left, bottom, right, top = item.get_bounds()
            largest = max(largest, (right - left) * (top - bottom) / max(width * height, 1.0))
            still_seen = [
                text
                for text in texts
                if not (left <= text[0] <= right and bottom <= text[1] <= top)
            ]
            covered += len(texts) - len(still_seen)
            texts = still_seen
    total = covered + len(texts)
    hidden = covered + sum(invisible for _, _, invisible in texts)
    return Contents(hidden / total if total else 0.0, min(largest, 1.0), only_text)
