import httpx
import pytest

from app.clients.ollama import OllamaClient, OllamaStatus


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
