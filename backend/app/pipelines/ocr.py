"""From a stored PDF or picture to text with positions."""

import importlib.metadata
import importlib.util
import logging
import os
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from PIL import Image

from app.pipelines import textlayer
from app.pipelines.layout import lines_of
from app.pipelines.pdfpages import PdfPages
from app.pipelines.preprocess import Prepared, load_image, prepare, save_display
from app.pipelines.types import Box, OcrEngine, PageText, PipelineError, TextSource, Token

logger = logging.getLogger(__name__)

PDF_MIME = "application/pdf"
DETECTION_MODEL = "PP-OCRv5_mobile_det"
RECOGNITION_MODEL = "en_PP-OCRv5_mobile_rec"
_MODEL_FILES = ("inference.json", "inference.pdiparams", "inference.yml")

_OCR_DPI = 300
_DISPLAY_DPI = 150

# Specification 9.3 step 4 and scenario E4.
_GOOD_CONFIDENCE = 0.5
_MIN_CONFIDENCE = 0.3
_MIN_CHARACTERS = 20
# Below this, a page may be upside down.
_DOUBTFUL_CONFIDENCE = 0.75
# A scan with a stamped line of text is still a scan.
_SCAN_PICTURE_SHARE = 0.6
_STAMP_CHARACTERS = 200

_TESSERACT_LANGUAGES = {"en": "eng"}
_TESSERACT_TIMEOUT_SECONDS = 90
_TESSERACT_MIN_SIDE = 1800


class Engine(Protocol):
    """Reads a prepared grey picture. Boxes are in its pixels. May raise anything on failure."""

    @property
    def name(self) -> OcrEngine: ...

    def available(self) -> bool: ...

    def read(self, image: Image.Image) -> list[Token]: ...


# --- PaddleOCR ---


def paddle_model_dir(name: str) -> Path:
    """Where PaddleOCR keeps the models that scripts/download_models.py fetched."""
    cache = os.environ.get("PADDLE_PDX_CACHE_HOME")
    return (Path(cache) if cache else Path.home() / ".paddlex") / "official_models" / name


def paddle_models_present() -> bool:
    files = [
        paddle_model_dir(name) / file
        for name in (DETECTION_MODEL, RECOGNITION_MODEL)
        for file in _MODEL_FILES
    ]
    return all(file.is_file() and file.stat().st_size > 0 for file in files)


def _onednn_works() -> bool:
    """oneDNN makes reading about four times faster. PaddlePaddle 3.3 raises
    NotImplementedError with it, so only the versions known to work use it.
    """
    try:
        major, minor = importlib.metadata.version("paddlepaddle").split(".")[:2]
    except (importlib.metadata.PackageNotFoundError, ValueError):
        return False
    return (major, minor) == ("3", "2")


class PaddleEngine:
    """Loads the models from disk on first use, and never downloads them."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._model: Any = None

    @property
    def name(self) -> OcrEngine:
        return OcrEngine.PADDLEOCR

    def available(self) -> bool:
        return (
            all(importlib.util.find_spec(package) for package in ("paddle", "paddleocr"))
            and paddle_models_present()
        )

    def read(self, image: Image.Image) -> list[Token]:
        gray = np.asarray(image.convert("L"))
        pixels = np.repeat(gray[:, :, None], 3, axis=2)
        with self._lock:  # Prediction is not thread-safe.
            if self._model is None:
                self._model = self._load()
            results = self._model.predict(pixels)
        return [token for result in results for token in _paddle_tokens(result)]

    @staticmethod
    def _load() -> Any:
        started = time.perf_counter()
        # Otherwise PaddleOCR contacts several model hosts.
        os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
        from paddleocr import PaddleOCR  # noqa: PLC0415 - optional, and takes seconds

        onednn = _onednn_works()
        model = PaddleOCR(
            text_detection_model_name=DETECTION_MODEL,
            text_detection_model_dir=str(paddle_model_dir(DETECTION_MODEL)),
            text_recognition_model_name=RECOGNITION_MODEL,
            text_recognition_model_dir=str(paddle_model_dir(RECOGNITION_MODEL)),
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            # Text is located on a reduced page and then read at full resolution.
            text_det_limit_side_len=1280,
            text_det_limit_type="max",
            # Batches only pay off with oneDNN.
            text_recognition_batch_size=6 if onednn else 1,
            return_word_box=True,
            device="cpu",
            enable_mkldnn=onednn,
            cpu_threads=min(8, os.cpu_count() or 1),
        )
        logger.info(
            "ocr_model_loaded", extra={"duration_ms": round((time.perf_counter() - started) * 1000)}
        )
        return model


def _paddle_tokens(result: Any) -> list[Token]:
    """PaddleOCR reads whole lines and cuts them at punctuation. This cuts them at spaces."""
    texts = result["rec_texts"]
    no_parts: list[Any] = [[] for _ in texts]
    parts = result.get("text_word", no_parts)
    part_boxes = result.get("text_word_boxes", no_parts)
    tokens = []
    for index, text in enumerate(texts):
        confidence = float(result["rec_scores"][index])
        words = _words(text, parts[index], part_boxes[index], result["rec_boxes"][index])
        tokens += [Token(word, confidence, box) for word, box in words]
    return tokens


def _words(
    text: str, parts: Sequence[str], boxes: Sequence[Any], line: Sequence[float]
) -> list[tuple[str, Box]]:
    x0, y0, x1, y1 = (float(value) for value in line)
    pieces = [(part, float(box[0]), float(box[2])) for part, box in zip(parts, boxes, strict=False)]
    if "".join(parts) != text or len(parts) != len(boxes) or y1 - y0 > x1 - x0:
        pieces = [(text, x0, x1)]
    # The horizontal range of every character, spread evenly within its piece.
    edges: list[tuple[float, float]] = []
    for part, left, right in pieces:
        step = (right - left) / max(len(part), 1)
        edges += [(left + i * step, left + (i + 1) * step) for i in range(len(part))]
    words: list[tuple[str, Box]] = []
    end = 0
    for word in text.split():
        start = text.index(word, end)
        end = start + len(word)
        words.append((word, (edges[start][0], y0, edges[end - 1][1], y1)))
    if y1 - y0 > x1 - x0:  # Text running sideways: keep that shape, so that it is noticed.
        return [(word, (x0, y0, x1, y1)) for word, _ in words]
    return words


# --- Tesseract ---


class TesseractEngine:
    def __init__(self, language: str) -> None:
        self._language = _TESSERACT_LANGUAGES.get(language, language)

    @property
    def name(self) -> OcrEngine:
        return OcrEngine.TESSERACT

    @staticmethod
    def _executable() -> Path | None:
        # Imported late, so that the health service can import this module.
        from app.services.health import find_tesseract  # noqa: PLC0415

        return find_tesseract()

    def available(self) -> bool:
        return self._executable() is not None

    def read(self, image: Image.Image) -> list[Token]:
        import pytesseract  # noqa: PLC0415 - imports pandas

        pytesseract.pytesseract.tesseract_cmd = str(self._executable())
        # It needs letters about 30 pixels high.
        scale = 2 if max(image.size) < _TESSERACT_MIN_SIDE else 1
        if scale > 1:
            image = image.resize(
                (image.width * scale, image.height * scale), Image.Resampling.BICUBIC
            )
        data = pytesseract.image_to_data(
            image,
            lang=self._language,
            config="--psm 3",
            timeout=_TESSERACT_TIMEOUT_SECONDS,
            output_type=pytesseract.Output.DICT,
        )
        tokens = []
        for index, text in enumerate(data["text"]):
            confidence = float(data["conf"][index])
            if confidence < 0 or not text.strip():
                continue
            left, top, width, height = (
                data[key][index] / scale for key in ("left", "top", "width", "height")
            )
            box = (left, top, left + width, top + height)
            tokens.append(Token(text.strip(), confidence / 100, box))
        return tokens


# One set of models for the whole process: they take several hundred megabytes.
_paddle = PaddleEngine()


# --- Documents ---


@dataclass(frozen=True, slots=True)
class _Reading:
    tokens: list[Token]
    prepared: Prepared
    # Quarter turns to the left that made the text upright.
    turns: int


class PageReader:
    def __init__(
        self, primary: OcrEngine, language: str, *, engines: Sequence[Engine] | None = None
    ) -> None:
        known = engines if engines is not None else (_paddle, TesseractEngine(language))
        # The configured engine first, the other one as a fallback.
        self._engines = sorted(known, key=lambda engine: engine.name != primary)

    def read(
        self, path: Path, mime_type: str, image_dir: Path, on_page: Callable[[int, int], None]
    ) -> tuple[PageText, ...]:
        """The text of every page. Also writes ``image_dir/<n>.png`` for display."""
        image_dir.mkdir(parents=True, exist_ok=True)
        if mime_type == PDF_MIME:
            pages = self._read_pdf(path, image_dir, on_page)
        else:
            pages = (self._read_image(path, image_dir),)
            on_page(1, 1)
        _check_readable(pages)
        return pages

    def _read_image(self, path: Path, image_dir: Path) -> PageText:
        try:
            picture = load_image(path)
        except (OSError, SyntaxError, ValueError, EOFError, Image.DecompressionBombError) as error:
            raise PipelineError(
                "CORRUPT_FILE", "This image is damaged and cannot be opened."
            ) from error
        return self._ocr_page(1, picture, image_dir)

    def _read_pdf(
        self, path: Path, image_dir: Path, on_page: Callable[[int, int], None]
    ) -> tuple[PageText, ...]:
        with PdfPages(path) as document, textlayer.TextLayer(path) as layer:
            count = len(document)
            pages = []
            for index in range(count):
                pages.append(self._read_pdf_page(document, layer, index, image_dir))
                on_page(index + 1, count)
            return tuple(pages)

    def _read_pdf_page(
        self, document: PdfPages, layer: textlayer.TextLayer, index: int, image_dir: Path
    ) -> PageText:
        contents = document.contents(index)
        tokens = layer.tokens(index)
        stored: PageText | None = None
        if tokens and contents.hidden_text < textlayer.MAX_HIDDEN_SHARE:
            picture = document.render(index, _DISPLAY_DPI)
            seen = textlayer.visible(tokens, picture)
            text, seen = _in_reading_order(index + 1, seen)
            # Mostly unseen words mean that the text does not belong to what is shown.
            if len(seen) * 2 >= len(tokens) and textlayer.is_readable(text):
                stored = PageText(index + 1, TextSource.TEXT_LAYER, None, text, tuple(seen), 1.0)
                is_scan = contents.picture >= _SCAN_PICTURE_SHARE and len(text) < _STAMP_CHARACTERS
                if contents.only_text or (textlayer.is_usable(text) and not is_scan):
                    save_display(picture, image_dir / f"{index + 1}.png")
                    return stored
        picture = document.render(index, _OCR_DPI)
        try:
            return self._ocr_page(index + 1, picture, image_dir)
        except PipelineError:
            if stored is None:
                raise
            # A page with only a few words, on a computer without OCR.
            save_display(picture, image_dir / f"{index + 1}.png")
            return stored

    def _ocr_page(self, number: int, picture: Image.Image, image_dir: Path) -> PageText:
        engine, reading = self._best_reading(prepare(picture))
        tokens = reading.tokens
        if reading.turns:
            picture = picture.rotate(90 * reading.turns, expand=True)
        # The stored picture is upright and straight, and the boxes belong to it.
        save_display(reading.prepared.straighten(picture), image_dir / f"{number}.png")
        text, ordered = _in_reading_order(number, tokens)
        return PageText(
            number, TextSource.OCR, engine, text, tuple(ordered), _mean_confidence(tokens)
        )

    def _best_reading(self, prepared: Prepared) -> tuple[OcrEngine, _Reading]:
        engines = [engine for engine in self._engines if engine.available()]
        if not engines:
            raise PipelineError(
                "OCR_UNAVAILABLE",
                "This page is a picture, and there is no OCR program to read it. Install "
                "Tesseract, or PaddleOCR with its models (scripts/download_models.py).",
            )
        if engines[0] is not self._engines[0]:
            logger.warning("ocr_fallback", extra={"code": engines[0].name})
        best: tuple[OcrEngine, _Reading] | None = None
        best_confidence = -1.0
        for engine in engines:
            started = time.perf_counter()
            try:
                reading = _read_upright(engine, prepared)
            except Exception as error:  # Whatever it is, try the other engine.
                # Only the type: a message may quote the document.
                logger.warning(
                    "ocr_engine_failed",
                    extra={"code": engine.name, "error_type": type(error).__name__},
                )
                continue
            duration = round((time.perf_counter() - started) * 1000)
            logger.info("ocr_page_read", extra={"code": engine.name, "duration_ms": duration})
            confidence = _mean_confidence(reading.tokens)
            if confidence > best_confidence:
                best, best_confidence = (engine.name, reading), confidence
            if confidence >= _GOOD_CONFIDENCE:
                break
        if best is None:
            raise PipelineError("OCR_UNAVAILABLE", "The OCR programs on this computer failed.")
        return best


def _in_reading_order(number: int, tokens: Sequence[Token]) -> tuple[str, list[Token]]:
    lines = lines_of(number, tokens)
    text = "\n".join(line.text for line in lines)
    return text, [token for line in lines for token in line.tokens]


def _read_upright(engine: Engine, prepared: Prepared) -> _Reading:
    """Read the picture, turning it if the text runs sideways or is upside down."""
    tokens = engine.read(prepared.image)
    words = [token for token in tokens if len(token.text) >= 3]  # noqa: PLR2004
    sideways = [t for t in words if t.box[3] - t.box[1] > 1.5 * (t.box[2] - t.box[0])]
    lies_sideways = len(sideways) * 2 > len(words)
    if lies_sideways and words:
        candidates = [1, 3]
    elif words and _mean_confidence(tokens) < _DOUBTFUL_CONFIDENCE:
        candidates = [2]
    else:
        candidates = []
    best = _Reading(tokens, prepared, 0)
    # Sideways text gives no usable lines, however well its words are read.
    best_score = 0.0 if lies_sideways else _score(tokens)
    for turns in candidates:
        turned = prepare(prepared.turned(turns))
        tokens = engine.read(turned.image)
        if _score(tokens) > best_score * 1.1:
            best, best_score = _Reading(tokens, turned, turns), _score(tokens)
        if _mean_confidence(tokens) > _DOUBTFUL_CONFIDENCE + 0.1:
            break
    return replace(
        best,
        tokens=[
            Token(
                token.text, min(1.0, max(0.0, token.confidence)), best.prepared.to_page(token.box)
            )
            for token in best.tokens
        ],
    )


def _score(tokens: Sequence[Token]) -> float:
    return sum(len(token.text) * token.confidence**2 for token in tokens)


def _mean_confidence(tokens: Sequence[Token]) -> float:
    """Weighted by length, so that specks read as single letters matter little."""
    characters = sum(len(token.text) for token in tokens)
    if not characters:
        return 0.0
    return round(sum(len(token.text) * token.confidence for token in tokens) / characters, 4)


def _check_readable(pages: Sequence[PageText]) -> None:
    """Blank pages between good ones do not matter."""
    lengths = [len("".join(page.text.split())) for page in pages]
    total = sum(lengths)
    weighted = sum(
        length * page.mean_confidence for length, page in zip(lengths, pages, strict=True)
    )
    if total < _MIN_CHARACTERS or weighted / total < _MIN_CONFIDENCE:
        raise PipelineError(
            "OCR_NO_TEXT",
            "No readable text was found. Scan or photograph the document again: flat, well lit "
            "and in focus.",
        )
