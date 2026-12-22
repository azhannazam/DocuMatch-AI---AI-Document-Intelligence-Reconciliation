"""Application settings, read from the environment and the repository's ``.env`` file."""

from functools import cached_property
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.pipelines.types import OcrEngine

REPO_ROOT = Path(__file__).resolve().parents[2]
MIN_SECRET_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        # A refused value, such as a too-short SESSION_SECRET, must not be printed in the logs.
        hide_input_in_errors=True,
    )

    data_dir: Path = Path("data")
    # A folder of dataset versions (v1, v2, ...), each with ground_truth.json.
    eval_dataset_dir: Path = Path("evaluation/dataset")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    ollama_base_url: str = Field(default="http://localhost:11434", pattern=r"^https?://")
    ollama_model: str = "qwen2.5:7b"
    llm_timeout_seconds: float = Field(default=120, gt=0)
    llm_max_concurrency: int = Field(default=1, ge=1, le=16)
    ocr_primary: OcrEngine = OcrEngine.PADDLEOCR
    ocr_lang: str = Field(default="en", pattern=r"^[A-Za-z_]{2,20}$")
    # Documents processed at the same time. 0 accepts and queues work without doing it.
    job_workers: int = Field(default=2, ge=0, le=8)

    max_upload_mb: int = Field(default=25, ge=1, le=1024)
    max_pdf_pages: int = Field(default=50, ge=1)
    max_files_per_batch: int = Field(default=200, ge=1)

    session_secret: SecretStr | None = None
    session_idle_hours: float = Field(default=12, gt=0, le=24 * 30)

    @field_validator("data_dir", "eval_dataset_dir")
    @classmethod
    def _resolve_from_repository(cls, value: Path) -> Path:
        return (REPO_ROOT / value.expanduser()).resolve()

    @field_validator("log_level", "ocr_primary", mode="before")
    @classmethod
    def _uppercase_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("session_secret")
    @classmethod
    def _long_enough(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and len(value.get_secret_value()) < MIN_SECRET_LENGTH:
            raise ValueError(
                f"must be at least {MIN_SECRET_LENGTH} characters, or empty to generate one"
            )
        return value

    @cached_property
    def db_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024
