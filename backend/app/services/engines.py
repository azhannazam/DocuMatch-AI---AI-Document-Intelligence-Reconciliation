"""The real OCR and AI engines."""

import threading
from typing import Any

from app.clients.ollama import OllamaClient
from app.config import Settings
from app.pipelines.assist import MatchAssistant
from app.pipelines.extraction import Extractor
from app.pipelines.model_calls import ChatModel
from app.pipelines.ocr import PageReader
from app.services.processing import Engines


class LimitedModel:
    """Lets a few questions through at a time. More would only compete for the same GPU, and time
    spent waiting here does not count towards the model's time limit.
    """

    def __init__(self, llm: ChatModel, limit: int) -> None:
        self._llm = llm
        self._slots = threading.BoundedSemaphore(limit)
        self.model = llm.model

    def chat(self, system: str, user: str, schema: dict[str, Any], *, num_ctx: int) -> str:
        with self._slots:
            return self._llm.chat(system, user, schema, num_ctx=num_ctx)


def build_engines(settings: Settings, ollama: OllamaClient) -> Engines:
    # One limit for every question, whichever part of the application asks it.
    model = LimitedModel(ollama, settings.llm_max_concurrency)
    extractor = Extractor(model)
    return Engines(
        reader=PageReader(settings.ocr_primary, settings.ocr_lang),
        extractor=extractor,
        ask_llm=extractor.ask_label,
        assistant=MatchAssistant(model),
    )
