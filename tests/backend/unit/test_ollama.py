import json

import httpx
import pytest

from app.clients.ollama import OllamaClient, OllamaStatus
from app.pipelines.types import PipelineError


def client(handler: httpx.MockTransport, model: str = "qwen2.5:7b") -> OllamaClient:
    return OllamaClient("http://ollama", model, transport=handler)


def tags(*names: str) -> httpx.MockTransport:
    return httpx.MockTransport(
        lambda _: httpx.Response(200, json={"models": [{"name": name} for name in names]})
    )


def test_model_present_and_missing() -> None:
    assert client(tags("qwen2.5:7b")).status() == OllamaStatus(True, True)
    assert client(tags("qwen2.5:14b")).status() == OllamaStatus(True, False)
    assert client(tags("mistral:latest"), "mistral").status() == OllamaStatus(True, True)


def refuse(_: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("refused")


@pytest.mark.parametrize(
    "handler",
    [
        refuse,
        lambda _: httpx.Response(500),
        lambda _: httpx.Response(200, text="<html>"),
        lambda _: httpx.Response(200, json=["unexpected"]),
        lambda _: httpx.Response(200, json={"models": None}),
    ],
)
def test_any_failure_means_unavailable(handler: object) -> None:
    status = client(httpx.MockTransport(handler)).status()  # type: ignore[arg-type]
    assert status == OllamaStatus(False, False)


def test_result_is_cached_briefly() -> None:
    calls = []
    now = [0.0]

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json={"models": []})

    ollama = OllamaClient(
        "http://ollama", "m", transport=httpx.MockTransport(handler), clock=lambda: now[0]
    )
    ollama.status()
    ollama.status()
    assert calls == ["/api/tags"]
    now[0] = 60
    ollama.status()
    assert len(calls) == 2


# --- Chat ---


def chat(handler: object) -> str:
    ollama = client(httpx.MockTransport(handler))  # type: ignore[arg-type]
    return ollama.chat("rules", "document", {"type": "object"}, num_ctx=8192)


def test_chat_request_and_answer(caplog: pytest.LogCaptureFixture) -> None:
    sent: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": '{"a": 1}'}, "eval_count": 5})

    caplog.set_level("INFO")
    assert chat(handler) == '{"a": 1}'
    (body,) = sent
    assert body["model"] == "qwen2.5:7b"
    assert body["messages"] == [
        {"role": "system", "content": "rules"},
        {"role": "user", "content": "document"},
    ]
    assert body["format"] == {"type": "object"}
    assert body["stream"] is False
    assert body["truncate"] is False
    options = {"temperature": 0, "seed": 42, "num_ctx": 8192, "num_predict": 4096}
    assert body["options"] == options
    assert "document" not in caplog.text


def slow(_: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("slow")


def unreachable(_: httpx.Request) -> httpx.Response:
    raise httpx.ConnectTimeout("no answer")


@pytest.mark.parametrize(
    ("handler", "code", "retryable"),
    [
        (refuse, "LLM_UNAVAILABLE", True),
        (unreachable, "LLM_UNAVAILABLE", True),
        (slow, "LLM_TIMEOUT", False),
        (lambda _: httpx.Response(503), "LLM_UNAVAILABLE", True),
        (lambda _: httpx.Response(400, text="secret prompt"), "LLM_UNAVAILABLE", False),
        (lambda _: httpx.Response(404), "MODEL_NOT_FOUND", False),
        (lambda _: httpx.Response(200, text="<html>"), "LLM_UNAVAILABLE", False),
        (
            lambda _: httpx.Response(200, json={"message": {"content": None}}),
            "LLM_UNAVAILABLE",
            False,
        ),
    ],
)
def test_chat_failures(
    handler: object, code: str, retryable: bool, caplog: pytest.LogCaptureFixture
) -> None:
    with pytest.raises(PipelineError) as caught:
        chat(handler)
    assert (caught.value.code, caught.value.retryable) == (code, retryable)
    assert "secret" not in caught.value.message + caplog.text
    if code == "MODEL_NOT_FOUND":
        assert "ollama pull qwen2.5:7b" in caught.value.message
