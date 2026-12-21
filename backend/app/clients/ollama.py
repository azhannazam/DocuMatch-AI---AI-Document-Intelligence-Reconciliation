"""Ollama client. Phase 1 only checks availability; it sends no document data."""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

_TIMEOUT_SECONDS = 1.0
_CACHE_SECONDS = 15.0


@dataclass(frozen=True, slots=True)
class OllamaStatus:
    reachable: bool
    model_present: bool


class OllamaClient:
    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        # Ignoring the environment keeps this local call away from any configured proxy.
        self._http = httpx.Client(
            base_url=base_url, timeout=_TIMEOUT_SECONDS, transport=transport, trust_env=False
        )
        # Ollama lists a model pulled without a tag as "name:latest".
        self._model = model if ":" in model else f"{model}:latest"
        self._clock = clock
        self._lock = threading.Lock()
        self._cached: tuple[float, OllamaStatus] | None = None

    def status(self) -> OllamaStatus:
        with self._lock:
            now = self._clock()
            if self._cached is None or now - self._cached[0] >= _CACHE_SECONDS:
                self._cached = (now, self._probe())
            return self._cached[1]

    def _probe(self) -> OllamaStatus:
        try:
            response = self._http.get("/api/tags")
            response.raise_for_status()
            names = {model["name"] for model in response.json()["models"]}
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return OllamaStatus(reachable=False, model_present=False)
        return OllamaStatus(reachable=True, model_present=self._model in names)

    def close(self) -> None:
        self._http.close()
