import logging
import os
import shutil
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from app.clients.ollama import OllamaClient
from app.db import Database
from app.pipelines.ocr import PaddleEngine
from app.repositories import users
from app.schemas.system import Health, OcrAvailability

logger = logging.getLogger(__name__)


def find_tesseract() -> Path | None:
    """The Windows installer does not add Tesseract to PATH, so look in its folder as well."""
    found = shutil.which("tesseract")
    if found:
        return Path(found)
    default = Path(os.environ.get("PROGRAMFILES", "")) / "Tesseract-OCR" / "tesseract.exe"
    return default if default.is_file() else None


def ocr_availability() -> OcrAvailability:
    """Which engines can really read a page now: PaddleOCR also needs its models on this disk."""
    return OcrAvailability(
        paddleocr=PaddleEngine().available(), tesseract=find_tesseract() is not None
    )


class HealthService:
    def __init__(self, db: Database, ollama: OllamaClient, model: str, max_upload_mb: int) -> None:
        self._db = db
        self._ollama = ollama
        self._model = model
        self._max_upload_mb = max_upload_mb

    def check(self) -> Health:
        db_ok = self._db_usable()
        ollama = self._ollama.status()
        if not db_ok:
            status = "error"
        elif ollama.model_present:
            status = "ok"
        else:
            status = "degraded"
        return Health.model_validate(
            {
                "status": status,
                "db": "ok" if db_ok else "error",
                "ollama": "ok" if ollama.reachable else "unavailable",
                "model": self._model,
                "model_present": ollama.model_present,
                "ocr": ocr_availability(),
                "max_upload_mb": self._max_upload_mb,
            }
        )

    def _db_usable(self) -> bool:
        try:
            with self._db.read() as session:
                users.any_exist(session)
        except SQLAlchemyError:
            logger.exception("database_unusable")
            return False
        return True
