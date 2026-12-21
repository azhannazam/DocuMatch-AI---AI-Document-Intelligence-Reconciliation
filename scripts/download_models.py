"""Download the PaddleOCR models once. Afterwards text recognition works without a network.

Usage, from the repository root:  backend\\.venv\\Scripts\\python scripts\\download_models.py

About 13 MB. Changes nothing when the models are already there.
"""

import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.config import Settings
from app.pipelines import ocr


def _download() -> None:
    from paddleocr import PaddleOCR  # type: ignore[import-untyped, unused-ignore]

    # Naming the models without a folder makes PaddleOCR fetch those that are missing.
    PaddleOCR(
        text_detection_model_name=ocr.DETECTION_MODEL,
        text_recognition_model_name=ocr.RECOGNITION_MODEL,
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        device="cpu",
        enable_mkldnn=False,
    )


def main() -> int:
    folder = ocr.paddle_model_dir(ocr.DETECTION_MODEL).parent
    if ocr.paddle_models_present():
        print(f"The OCR models are already in {folder}")
    elif importlib.util.find_spec("paddleocr") is None:
        print('PaddleOCR is not installed. Run: pip install -e "backend[ocr]"')
        print("Until then, OCR uses Tesseract.")
        return 1
    else:
        print(f"Downloading the OCR models to {folder} ...")
        try:
            _download()
        except Exception as error:  # Network and file errors of several libraries.
            print(f"The download failed: {error}")
            return 1
        if not ocr.paddle_models_present():
            print("The download is incomplete. Run this script again.")
            return 1
        print("Done.")
    print(f"The language model comes from Ollama: ollama pull {Settings().ollama_model}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
