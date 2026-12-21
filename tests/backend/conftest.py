from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from argon2 import PasswordHasher
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import security
from app.container import Container
from app.main import create_app
from support import PASSWORD, make_settings, new_client


@dataclass
class Env:
    """A running application with one logged-in client per role."""

    app: FastAPI
    data_dir: Path
    admin: TestClient
    reviewer: TestClient
    viewer: TestClient

    @property
    def services(self) -> Container:
        container: Container = self.app.state.container
        return container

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
    running: list[TestClient] = []

    def start(**settings: Any) -> FastAPI:
        app = create_app(make_settings(settings.pop("data_dir", tmp_path / "data"), **settings))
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
    def make(**settings: Any) -> Env:
        app = run_app(**settings)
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
        env = Env(app, tmp_path / "data", admin, admin, admin)
        env.reviewer = env.login("reviewer")
        env.viewer = env.login("viewer")
        return env

    return make


@pytest.fixture
def env(make_env: MakeEnv) -> Env:
    return make_env()
