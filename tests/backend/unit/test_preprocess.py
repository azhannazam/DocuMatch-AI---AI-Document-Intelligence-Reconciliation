import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.pipelines import preprocess
from pipeline_support import INVOICE_TEXT, picture


@pytest.mark.parametrize("angle", [-3.0, -1.5, 0.0, 0.8, 4.0])
def test_skew_is_found_and_removed(angle: float) -> None:
    leaning = picture(INVOICE_TEXT).rotate(-angle, expand=True, fillcolor="white")
    prepared = preprocess.prepare(leaning)
    assert prepared.angle == pytest.approx(angle, abs=0.2)
    shown = prepared.straighten(leaning)
    assert shown.size == prepared.image.size


def test_page_without_text_is_not_turned() -> None:
    noise = np.random.default_rng(1).integers(0, 255, (600, 400), dtype=np.uint8)
    assert preprocess.prepare(Image.fromarray(noise)).angle == 0
    assert preprocess.prepare(Image.new("RGB", (300, 300), "white")).angle == 0
    assert preprocess.prepare(Image.new("RGB", (1, 1), "white")).image.size == (1, 1)


def test_dark_edges_do_not_hide_the_skew() -> None:
    leaning = picture("One short line of text\nand another one\nand a third")
    leaning = leaning.rotate(-2, expand=True, fillcolor=(120, 120, 120))
    assert preprocess.prepare(leaning).angle == pytest.approx(2, abs=0.2)


def test_shadow_is_removed() -> None:
    pixels = np.asarray(picture(INVOICE_TEXT).convert("L"), dtype=float)
    shaded = pixels * np.linspace(1.0, 0.5, pixels.shape[1])
    evened = np.asarray(preprocess.prepare(Image.fromarray(shaded.astype(np.uint8))).source)
    assert np.percentile(evened[:, -50:], 50) > 230
    assert evened.min() < 80


def test_boxes_become_fractions() -> None:
    prepared = preprocess.prepare(Image.new("RGB", (200, 100), "white"))
    assert prepared.to_page((20, 10, 100, 120)) == (0.1, 0.1, 0.5, 1.0)


def test_phone_photo_is_turned_upright(tmp_path: Path) -> None:
    photo = Image.new("RGB", (40, 20), "white")
    photo.paste("red", (0, 0, 20, 20))
    exif = Image.Exif()
    exif[0x0112] = 6  # The top is on the right.
    photo.save(tmp_path / "photo.jpg", exif=exif, quality=95)
    loaded = preprocess.load_image(tmp_path / "photo.jpg")
    assert loaded.size == (20, 40)
    red, _, blue = loaded.getpixel((10, 5))  # type: ignore[misc]
    assert red > 200
    assert blue < 100


@pytest.mark.parametrize("mode", ["1", "L", "P", "RGBA", "LA", "I;16"])
def test_all_kinds_of_png(tmp_path: Path, mode: str) -> None:
    if mode == "I;16":
        image = Image.fromarray(np.full((30, 30), 65535, dtype=np.uint16))
    else:
        image = Image.new("RGBA", (30, 30), (255, 255, 255, 255)).convert(mode)
    image.save(tmp_path / "a.png")
    loaded = preprocess.load_image(tmp_path / "a.png")
    assert loaded.mode == "RGB"
    assert loaded.getpixel((5, 5)) == (255, 255, 255)


def test_transparent_becomes_white(tmp_path: Path) -> None:
    Image.new("RGBA", (30, 30), (0, 0, 0, 0)).save(tmp_path / "a.png")
    assert preprocess.load_image(tmp_path / "a.png").getpixel((5, 5)) == (255, 255, 255)


def test_huge_picture_is_reduced(tmp_path: Path) -> None:
    Image.new("L", (9000, 6000), 255).save(tmp_path / "a.png")
    assert max(preprocess.load_image(tmp_path / "a.png").size) == preprocess.MAX_OCR_SIDE


def test_display_picture_is_limited(tmp_path: Path) -> None:
    preprocess.save_display(Image.new("RGB", (3000, 1500)), tmp_path / "1.png")
    with Image.open(io.BytesIO((tmp_path / "1.png").read_bytes())) as shown:
        assert shown.size == (1800, 900)
