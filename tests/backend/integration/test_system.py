import json
import re
import sqlite3
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.clients.ollama import OllamaClient
from app.services import health as health_module
from app.services.batches import BatchService
from conftest import Env, RunApp
from support import API, PASSWORD, assert_error, new_batch, new_client, pdf, upload

ADMIN = {"username": "admin", "display_name": "A", "password": PASSWORD}


def use_ollama(client: TestClient, response: httpx.Response) -> None:
    service = client.app.state.container.health  # type: ignore[attr-defined]
    transport = httpx.MockTransport(lambda _: response)
    service._ollama = OllamaClient("http://ollama", "qwen2.5:7b", transport=transport)


def test_health_when_everything_is_available(
    fresh: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_ollama(fresh, httpx.Response(200, json={"models": [{"name": "qwen2.5:7b"}]}))
    monkeypatch.setattr(health_module, "find_tesseract", lambda: Path("tesseract"))
    response = fresh.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body["ocr"].pop("paddleocr"), bool)
    assert body == {
        "status": "ok",
        "db": "ok",
        "ollama": "ok",
        "model": "qwen2.5:7b",
        "model_present": True,
        "ocr": {"tesseract": True},
        "max_upload_mb": 25,
    }


def test_health_is_degraded_without_the_model_or_ollama(fresh: TestClient) -> None:
    use_ollama(fresh, httpx.Response(200, json={"models": []}))
    body = fresh.get("/health").json()
    assert (body["status"], body["ollama"], body["model_present"]) == ("degraded", "ok", False)
    use_ollama(fresh, httpx.Response(500))
    response = fresh.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert (body["status"], body["ollama"]) == ("degraded", "unavailable")


def test_health_with_an_unusable_database(fresh: TestClient, tmp_path: Path) -> None:
    connection = sqlite3.connect(tmp_path / "data" / "app.db")
    connection.execute("ALTER TABLE users RENAME TO lost")
    connection.commit()
    connection.close()
    response = fresh.get("/health")
    assert response.status_code == 503
    assert (response.json()["status"], response.json()["db"]) == ("error", "error")


def test_tesseract_is_found_outside_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health_module.shutil, "which", lambda _: None)
    monkeypatch.setenv("PROGRAMFILES", str(tmp_path))
    assert health_module.find_tesseract() is None
    executable = tmp_path / "Tesseract-OCR" / "tesseract.exe"
    executable.parent.mkdir()
    executable.touch()
    assert health_module.find_tesseract() == executable


def test_errors_use_the_envelope_everywhere(env: Env) -> None:
    assert_error(env.viewer.get("/nope"), 404, "NOT_FOUND")
    assert_error(env.viewer.get("/batches/"), 404, "NOT_FOUND")
    assert_error(TestClient(env.app).get("/"), 404, "NOT_FOUND")
    response = env.admin.put("/batches")
    assert_error(response, 405, "METHOD_NOT_ALLOWED")
    assert response.headers["allow"]
    headers = {"Content-Type": "application/json"}
    malformed = env.admin.post("/batches", content=b"{", headers=headers)
    error = assert_error(malformed, 400, "VALIDATION_ERROR")
    assert error["details"] == [{"field": "body", "issue": "is not valid JSON"}]
    assert_error(env.admin.post("/batches"), 400, "VALIDATION_ERROR")
    assert_error(env.admin.post("/batches", json=[1]), 400, "VALIDATION_ERROR")


def test_unexpected_errors_reveal_nothing(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(*_: object) -> None:
        raise RuntimeError("secret detail")

    monkeypatch.setattr(BatchService, "get_batch", explode)
    response = env.viewer.get("/batches/1")
    assert_error(response, 500, "INTERNAL_ERROR")
    assert "secret detail" not in response.text
    assert response.headers["x-content-type-options"] == "nosniff"


def test_security_headers_and_request_ids(fresh: TestClient) -> None:
    first, second = fresh.get("/setup/status"), fresh.get("/setup/status")
    assert re.fullmatch(r"[0-9a-f]{8}", first.headers["x-request-id"])
    assert first.headers["x-request-id"] != second.headers["x-request-id"]
    assert first.headers["x-frame-options"] == "DENY"
    assert first.headers["referrer-policy"] == "no-referrer"
    assert first.headers["cache-control"] == "no-store"
    assert "default-src 'none'" in first.headers["content-security-policy"]
    assert "access-control-allow-origin" not in first.headers


def test_docs_work_offline_and_within_their_policy(fresh: TestClient) -> None:
    page = fresh.get("/docs")
    assert page.status_code == 200
    assert "http" not in page.text, "nothing may be loaded from elsewhere"
    assert "<script>" not in page.text
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assets = re.findall(r'(?:src|href)="([^"]+)"', page.text)
    assert len(assets) == 3
    for asset in assets:
        assert fresh.get(f"/{asset}").status_code == 200
    assert_error(fresh.get("/docs/LICENSE"), 404, "NOT_FOUND")

    schema = fresh.get("/openapi.json").json()
    operation = schema["paths"][f"{API}/batches/{{batch_id}}/documents"]["post"]
    assert "multipart/form-data" in operation["requestBody"]["content"]


def test_state_survives_a_restart(run_app: RunApp, tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    first = new_client(run_app(data_dir=shared, session_secret=None))
    first.post("/setup/admin", json=ADMIN)
    batch = new_batch(first)
    upload(first, batch, ("a.pdf", pdf()))
    assert (shared / "secret.key").is_file()

    second = new_client(run_app(data_dir=shared, session_secret=None))
    second.cookies.set("dm_session", first.cookies["dm_session"])
    assert second.get("/auth/me").json()["username"] == "admin"
    assert second.get("/documents/1/file").status_code == 200


def test_logs_are_json_without_personal_data(run_app: RunApp, tmp_path: Path) -> None:
    client = new_client(run_app(log_level="INFO"))
    client.post("/setup/admin", json=ADMIN)
    client.post("/auth/login", json={"username": "typed-secret", "password": "wrong-secret"})
    batch = new_batch(client)
    response = upload(client, batch, ("confidential.csv", b"private content"))
    client.get("/batches", params={"q": "searched-secret"})

    content = (tmp_path / "data" / "logs" / "app.log").read_text(encoding="utf-8")
    entries = [json.loads(line) for line in content.splitlines()]
    uploaded = next(entry for entry in entries if entry["event"] == "document_uploaded")
    assert uploaded["request_id"] == response.headers["x-request-id"]
    assert (uploaded["batch_id"], uploaded["document_id"]) == (batch, 1)
    request = next(entry for entry in entries if entry.get("status") == 202)
    assert (request["event"], request["method"]) == ("http_request", "POST")
    assert request["duration_ms"] > 0
    for secret in ("secret", "confidential", "private", PASSWORD, "dm_session"):
        assert secret not in content
