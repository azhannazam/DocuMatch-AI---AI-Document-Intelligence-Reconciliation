from typing import Literal

from pydantic import BaseModel, ConfigDict


class OcrAvailability(BaseModel):
    paddleocr: bool
    tesseract: bool


class Health(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    status: Literal["ok", "degraded", "error"]
    db: Literal["ok", "error"]
    ollama: Literal["ok", "unavailable"]
    model: str
    model_present: bool
    ocr: OcrAvailability
    max_upload_mb: int


class ErrorItem(BaseModel):
    field: str
    issue: str


class ErrorBody(BaseModel):
    code: str
    message: str
    details: list[ErrorItem]
    request_id: str


class ErrorEnvelope(BaseModel):
    """Documents the error format in the OpenAPI schema. Built in ``app.errors``."""

    error: ErrorBody
