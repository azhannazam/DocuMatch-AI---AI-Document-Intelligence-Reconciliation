import ssl
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import timedelta
from functools import partial
from pathlib import Path
from typing import Any, cast

import pytest
from argon2 import PasswordHasher
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import security
from app.container import Container
from app.main import create_app
from app.pipelines.assist import MatchAssistant
from app.services.processing import Engines
from fakes import FakeAssistant, FakeExtractor, FakeReader
from support import PASSWORD, make_settings, new_client


@dataclass
class Env:
    """A running application with one logged-in client per role."""

    app: FastAPI
    data_dir: Path
    admin: TestClient
    reviewer: TestClient
    viewer: TestClient
    reader: FakeReader = field(default_factory=FakeReader)
    extractor: FakeExtractor = field(default_factory=FakeExtractor)

    @property
    def services(self) -> Container:
        container: Container = self.app.state.container
        return container

    def run_jobs(self) -> int:
        """Process everything that is due, in this thread. Returns the number of jobs run."""
        count = 0
        while self.services.worker.run_one():
            count += 1
        return count

    def advance(self, seconds: float) -> None:
        """Move the job queue's clock forward and stop it there, so slow tests see the same time."""
        now = self.services.queue.clock() + timedelta(seconds=seconds)
        self.services.queue.clock = lambda: now

    def anonymous(self) -> TestClient:
        return new_client(self.app)

    def login(self, username: str, password: str = PASSWORD) -> TestClient:
        client = self.anonymous()
        response = client.post("/auth/login", json={"username": username, "password": password})
        assert response.status_code == 200, response.text
        return client


RunApp = Callable[..., FastAPI]


@pytest.fixture
def run_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[RunApp]:
    """Start applications that are stopped again when the test ends."""
    # Real parameters are covered in unit/test_security.py. Here they would only cost minutes.
    cheap = partial(PasswordHasher, time_cost=1, memory_cost=8, parallelism=1)
    monkeypatch.setattr(security, "PasswordHasher", cheap)
    # Nothing here uses HTTPS, and reading the certificates takes longer than most tests.
    empty = partial(ssl.SSLContext, ssl.PROTOCOL_TLS_CLIENT)
    monkeypatch.setattr(ssl, "create_default_context", lambda **_: empty())
    running: list[TestClient] = []

    def start(**settings: Any) -> FastAPI:
        engines = settings.pop("engines", None) or Engines(FakeReader(), FakeExtractor())
        data_dir = settings.pop("data_dir", tmp_path / "data")
        app = create_app(make_settings(data_dir, **settings), engines)
        client = TestClient(app)
        client.__enter__()
        running.append(client)
        return app

    yield start
    for client in reversed(running):
        client.__exit__(None, None, None)


@pytest.fixture
def fresh(run_app: RunApp) -> TestClient:
    """A client for an application that has no users yet."""
    return new_client(run_app())


MakeEnv = Callable[..., Env]


@pytest.fixture
def make_env(run_app: RunApp, tmp_path: Path) -> MakeEnv:
    def make(
        *, assistant: FakeAssistant | None = None, engines: Engines | None = None, **settings: Any
    ) -> Env:
        """``assistant`` stands in for the model in matching; without one there is no AI.
        ``engines`` replaces the fake reader and extractor, e.g. by the real ones with a fake model.
        """
        reader, extractor = FakeReader(), FakeExtractor()
        if engines is None:
            assisting = cast(MatchAssistant | None, assistant)
            engines = Engines(reader, extractor, assistant=assisting)
        app = run_app(engines=engines, **settings)
        admin = new_client(app)
        response = admin.post(
            "/setup/admin",
            json={"username": "admin", "display_name": "Ada Admin", "password": PASSWORD},
        )
        assert response.status_code == 201, response.text
        for role in ("reviewer", "viewer"):
            created = admin.post(
                "/users",
                json={
                    "username": role,
                    "display_name": f"{role.title()} User",
                    "password": PASSWORD,
                    "role": role,
                },
            )
            assert created.status_code == 201, created.text
        env = Env(app, tmp_path / "data", admin, admin, admin, reader, extractor)
        env.reviewer = env.login("reviewer")
        env.viewer = env.login("viewer")
        return env

    return make


@pytest.fixture
def env(make_env: MakeEnv) -> Env:
    return make_env()
