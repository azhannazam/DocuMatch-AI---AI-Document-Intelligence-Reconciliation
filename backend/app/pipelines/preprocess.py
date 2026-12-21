"""Getting pictures of pages ready for OCR, with Pillow and numpy only."""

import math
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageFilter

from app.pipelines.types import Box

# A4 at 300 DPI is 3508 pixels high. Larger pictures are reduced before anything else happens.
MAX_OCR_SIDE = 3600
MAX_DISPLAY_SIDE = 1800

# Decoding a 100-megapixel picture takes several hundred megabytes, so it is done one at a time.
_decode_lock = threading.Lock()

_MAX_SKEW_DEGREES = 8.0
_MIN_SKEW_DEGREES = 0.15
_SKEW_SIDE = 1000
_LETTER_RADIUS = 8
_INK_CONTRAST = 40
_MAX_INK_POINTS = 60_000
_MIN_INK_POINTS = 200
_NOISE_SAMPLE_SIDE = 700
_NOISY_SHARE = 0.01
_WHITE = 255

Gray = NDArray[np.uint8]


@dataclass(frozen=True, slots=True)
class Prepared:
    """A picture ready for OCR, and how it was turned to get there."""

    image: Image.Image
    # Before the skew was removed.
    source: Image.Image
    angle: float

    def straighten(self, picture: Image.Image) -> Image.Image:
        """The same turn for the coloured picture that people see.

        Text positions are kept for the straight page. On a page leaning by two degrees, the end
        of a line is a whole line lower than its start, and columns are no longer upright.
        """
        if not self.angle:
            return picture
        return picture.rotate(
            self.angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor="white"
        )

    def to_page(self, box: Box) -> Box:
        """From pixels to fractions of the straight page."""
        width, height = self.image.size
        x0, y0, x1, y1 = box
        return _clamp(x0 / width), _clamp(y0 / height), _clamp(x1 / width), _clamp(y1 / height)

    def turned(self, quarter_turns: int) -> Image.Image:
        """The picture before removing the skew, with quarter turns to the left."""
        return self.source.rotate(90 * quarter_turns, expand=True)


def _clamp(value: float) -> float:
    return round(min(1.0, max(0.0, value)), 5)


def load_image(path: Path) -> Image.Image:
    """An upright RGB picture of limited size. Raises what Pillow raises on damaged files."""
    with _decode_lock, Image.open(path, formats=["PNG", "JPEG"]) as opened:
        # JPEG can be decoded at a fraction of its size.
        opened.draft("RGB", (MAX_OCR_SIDE, MAX_OCR_SIDE))
        orientation = opened.getexif().get(0x0112)
        picture = _to_rgb(opened)
    turn = _TRANSPOSITIONS.get(orientation or 1)
    # Phones store photos sideways and note which way is up.
    return picture if turn is None else picture.transpose(turn)


def _to_rgb(opened: Image.Image) -> Image.Image:
    image: Image.Image = opened
    if image.mode.startswith("I") or image.mode == "F":
        values = np.asarray(image, dtype=np.float32)
        top = float(np.max(values)) if values.size else 0.0
        # 16-bit scans use the range up to 65535.
        scale = _WHITE / 65535 if top > _WHITE else 1.0
        image = Image.fromarray(np.clip(values * scale, 0, _WHITE).astype(np.uint8))
    transparent = "transparency" in image.info or image.mode in {"RGBA", "LA", "PA"}
    if image.mode == "P" or (transparent and image.mode != "RGBA"):
        image = image.convert("RGBA" if transparent else "RGB")
    if max(image.size) > MAX_OCR_SIDE:
        # reducing_gap makes this much cheaper, with no visible loss.
        image.thumbnail((MAX_OCR_SIDE, MAX_OCR_SIDE), Image.Resampling.LANCZOS, reducing_gap=2.0)
    if image.mode == "RGBA":
        background = Image.new("RGB", image.size, "white")
        background.paste(image, mask=image.getchannel("A"))
        return background
    return image.convert("RGB")


_TRANSPOSITIONS = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}


def save_display(picture: Image.Image, path: Path) -> None:
    shown = picture
    if max(picture.size) > MAX_DISPLAY_SIDE:
        shown = picture.copy()
        shown.thumbnail((MAX_DISPLAY_SIDE, MAX_DISPLAY_SIDE), Image.Resampling.LANCZOS)
    shown.save(path, "PNG", compress_level=6)


def prepare(picture: Image.Image) -> Prepared:
    """Grey, evenly lit, free of speckles and level."""
    gray = picture.convert("L")
    gray = _even_out_light(gray)
    if _is_speckled(gray):
        gray = gray.filter(ImageFilter.MedianFilter(3))
    angle = skew_angle(gray)
    if not angle:
        return Prepared(gray, gray, 0.0)
    level = gray.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=_WHITE)
    return Prepared(level, gray, angle)


def _even_out_light(gray: Image.Image) -> Image.Image:
    """Remove shadows and tinted paper: divide by the brightness of the paper nearby."""
    small = gray.copy()
    small.thumbnail((400, 400), Image.Resampling.BILINEAR)
    # The brightest value nearby is paper, unless the area is one large dark block.
    paper = small.filter(ImageFilter.MaxFilter(15)).filter(ImageFilter.GaussianBlur(8))
    values = np.asarray(paper, dtype=np.float32)
    if float(np.min(values)) >= 235:  # noqa: PLR2004 - already white all over
        return gray
    floor = np.maximum(values, 60)
    background = Image.fromarray(floor.astype(np.uint8)).resize(
        gray.size, Image.Resampling.BILINEAR
    )
    pixels = np.asarray(gray, dtype=np.uint16)
    evened = pixels * _WHITE // np.maximum(np.asarray(background, dtype=np.uint16), 1)
    return Image.fromarray(np.minimum(evened, _WHITE).astype(np.uint8))


def _is_speckled(gray: Image.Image) -> bool:
    """Whether many single pixels differ strongly from all their neighbours."""
    left = max(0, (gray.width - _NOISE_SAMPLE_SIDE) // 2)
    top = max(0, (gray.height - _NOISE_SAMPLE_SIDE) // 2)
    sample = gray.crop(
        (
            left,
            top,
            min(gray.width, left + _NOISE_SAMPLE_SIDE),
            min(gray.height, top + _NOISE_SAMPLE_SIDE),
        )
    )
    pixels = np.asarray(sample, dtype=np.int16)
    if min(pixels.shape) < 3:  # noqa: PLR2004
        return False
    around = np.stack([pixels[:-2, 1:-1], pixels[2:, 1:-1], pixels[1:-1, :-2], pixels[1:-1, 2:]])
    middle = pixels[1:-1, 1:-1]
    alone = (middle < around.min(axis=0) - 50) | (middle > around.max(axis=0) + 50)
    return float(alone.mean()) > _NOISY_SHARE


def skew_angle(gray: Image.Image) -> float:
    """Degrees to turn the picture counter-clockwise so that lines of text are level.

    At the right angle the dark pixels gather in few rows, so the row totals vary the most.
    """
    small = gray.copy()
    small.thumbnail((_SKEW_SIDE, _SKEW_SIDE), Image.Resampling.BILINEAR)
    pixels = np.asarray(small, dtype=np.int16)
    # Darker than the surroundings: letters are, the dark edges of a scan are not.
    around = np.asarray(small.filter(ImageFilter.BoxBlur(_LETTER_RADIUS)), dtype=np.int16)
    rows, columns = np.nonzero(around - pixels > _INK_CONTRAST)
    if len(rows) < _MIN_INK_POINTS or len(rows) > pixels.size // 2:
        return 0.0
    if len(rows) > _MAX_INK_POINTS:
        chosen = np.random.default_rng(0).choice(len(rows), _MAX_INK_POINTS, replace=False)
        rows, columns = rows[chosen], columns[chosen]

    def spread(degrees: float) -> float:
        slope = math.tan(math.radians(degrees))
        shifted = rows - columns * slope
        counts = np.bincount((shifted - shifted.min()).astype(np.int64))
        return float(np.square(counts, dtype=np.float64).sum())

    steps = round(2 * _MAX_SKEW_DEGREES)
    coarse = [step / 2 for step in range(-steps, steps + 1)]
    best = max(coarse, key=spread)
    fine = [best + step / 10 for step in range(-5, 6)]
    best = max(fine, key=spread)
    # A page without lines of text has no clear best angle.
    if abs(best) < _MIN_SKEW_DEGREES or spread(best) < 1.05 * spread(0.0):
        return 0.0
    return round(best, 2)
