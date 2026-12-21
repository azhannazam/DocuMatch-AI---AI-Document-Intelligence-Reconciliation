"""Ollama client: whether the model is available, and structured answers from it."""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from app.pipelines.types import PipelineError

logger = logging.getLogger(__name__)

_STATUS_TIMEOUT_SECONDS = 1.0
_CONNECT_TIMEOUT_SECONDS = 5.0
_CACHE_SECONDS = 15.0
# The same document must give the same answer.
_SEED = 42
_KEEP_ALIVE = "10m"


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
        timeout_seconds: float = 120.0,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        # Ignoring the environment keeps this local call away from any configured proxy.
        self._http = httpx.Client(
            base_url=base_url,
            timeout=_STATUS_TIMEOUT_SECONDS,
            transport=transport,
            trust_env=False,
        )
        self.model = model
        self._chat_timeout = httpx.Timeout(timeout_seconds, connect=_CONNECT_TIMEOUT_SECONDS)
        # Ollama lists a model pulled without a tag as "name:latest".
        self._listed_name = model if ":" in model else f"{model}:latest"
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
        return OllamaStatus(reachable=True, model_present=self._listed_name in names)

    def chat(self, system: str, user: str, schema: dict[str, Any], *, num_ctx: int) -> str:
        """The model's answer, which should be JSON that matches the schema but may not be.

        ``num_ctx`` covers the question and the answer. The answer may use up to half of it.
        """
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "format": schema,
            "stream": False,
            # An error is better than silently losing the start of the document or the rules.
            "truncate": False,
            "shift": False,
            "keep_alive": _KEEP_ALIVE,
            "options": {
                "temperature": 0,
                "seed": _SEED,
                "num_ctx": num_ctx,
                "num_predict": num_ctx // 2,
            },
        }
        started = time.perf_counter()
        try:
            response = self._http.post("/api/chat", json=body, timeout=self._chat_timeout)
        except httpx.ConnectTimeout as error:
            raise self._unavailable("Ollama does not answer.") from error
        except httpx.TimeoutException as error:
            raise PipelineError("LLM_TIMEOUT", "The AI model took too long to answer.") from error
        except httpx.HTTPError as error:
            raise self._unavailable("Ollama is not running, or the connection broke.") from error
        self._check(response)
        content, details = _answer(response)
        logger.info(
            "llm_answered",
            extra={"duration_ms": round((time.perf_counter() - started) * 1000), **details},
        )
        return content

    def _check(self, response: httpx.Response) -> None:
        status = response.status_code
        if status == httpx.codes.OK:
            return
        if status == httpx.codes.NOT_FOUND:
            raise PipelineError(
                "MODEL_NOT_FOUND",
                f"The AI model {self.model} is not installed. Run: ollama pull {self.model}",
            )
        # The body may quote the prompt, so it is neither shown nor logged.
        logger.warning("llm_request_failed", extra={"status": status})
        if status >= httpx.codes.INTERNAL_SERVER_ERROR or status == httpx.codes.TOO_MANY_REQUESTS:
            raise self._unavailable(f"Ollama reported a problem (HTTP {status}).")
        raise PipelineError(
            "LLM_UNAVAILABLE", f"Ollama did not accept the request (HTTP {status})."
        )

    @staticmethod
    def _unavailable(reason: str) -> PipelineError:
        return PipelineError(
            "LLM_UNAVAILABLE",
            f"{reason} Start Ollama, then process the document again.",
            retryable=True,
        )

    def close(self) -> None:
        self._http.close()


def _answer(response: httpx.Response) -> tuple[str, dict[str, Any]]:
    try:
        body = response.json()
        content = body["message"]["content"]
    except (ValueError, KeyError, TypeError) as error:
        raise PipelineError(
            "LLM_UNAVAILABLE", "The answer did not come from Ollama. Check OLLAMA_BASE_URL."
        ) from error
    if not isinstance(content, str):
        raise PipelineError("LLM_UNAVAILABLE", "Ollama sent an answer without text.")
    return content, {
        "code": body.get("done_reason"),
        "count": body.get("eval_count"),
    }
