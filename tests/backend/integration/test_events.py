"""Live events over a real server: Starlette's test client cannot read an endless response."""

import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn

from app.api.v1 import batches as batches_route
from app.config import REPO_ROOT
from app.services.events import Change, EventHub, Subscription
from conftest import Env, MakeEnv
from support import API, PASSWORD, assert_error, new_batch, pdf, reprocess, upload

WAIT = 10.0


class Server:
    """The application of ``env`` on a real port, sharing its running services."""

    def __init__(self, env: Env) -> None:
        self._env = env
        config = uvicorn.Config(env.app, port=0, lifespan="off", log_config=None)
        self._server = uvicorn.Server(config)
        self._socket = socket.create_server(("127.0.0.1", 0))
        self.port = self._socket.getsockname()[1]
        self._thread = threading.Thread(target=self._run)

    def _run(self) -> None:
        async def serve() -> None:
            self._env.services.events.open()
            await self._server.serve([self._socket])

        asyncio.run(serve())

    def __enter__(self) -> "Server":
        self._thread.start()
        return self

    def __exit__(self, *_: Any) -> None:
        self._env.services.events.close()
        self._server.should_exit = True
        self._thread.join(WAIT)
        assert not self._thread.is_alive(), "an event stream kept the server running"

    def client(self, env: Env, role: str = "viewer") -> httpx.Client:
        cookie = getattr(env, role).cookies["dm_session"]
        return httpx.Client(
            base_url=f"http://127.0.0.1:{self.port}{API}",
            cookies={"dm_session": cookie},
            timeout=WAIT,
        )


@pytest.fixture
def heartbeat(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(batches_route, "HEARTBEAT_SECONDS", 0.05)


def events_in(lines: Iterator[str]) -> Iterator[dict[str, Any]]:
    for line in lines:
        if line.startswith("data: "):
            yield json.loads(line.removeprefix("data: "))


def test_changes_arrive_at_once_and_in_order(env: Env) -> None:
    batch, other = new_batch(env.reviewer), new_batch(env.reviewer)
    with Server(env) as server, server.client(env) as client:
        with client.stream("GET", f"/batches/{batch}/events") as stream:
            assert stream.status_code == 200
            assert stream.headers["content-type"].startswith("text/event-stream")
            assert stream.headers["cache-control"] == "no-store"
            assert stream.headers["x-request-id"]
            lines = stream.iter_lines()
            assert next(lines).startswith(":"), "proves that nothing holds the response back"

            upload(env.reviewer, other, ("elsewhere.pdf", pdf()))
            upload(env.reviewer, batch, ("a.pdf", pdf()))
            events = events_in(lines)
            first, second = next(events), next(events)
            assert {"document_id": 2, "status": "QUEUED", "progress": 0} in (first, second)
            assert {"document_id": None, "status": None, "progress": None} in (first, second)

            env.run_jobs()
            seen = []
            while not seen or seen[-1]["status"] != "EXTRACTED":
                event = next(events)
                if event["document_id"] is not None:
                    seen.append(event)
            assert seen[-1] == {"document_id": 2, "status": "EXTRACTED", "progress": 1}
            assert {event["document_id"] for event in seen} == {2}
        assert client.get("/auth/me").status_code == 200


def test_waiting_clients_hold_no_connection_or_thread(env: Env) -> None:
    batch = new_batch(env.reviewer)
    pool = env.services.db._engine.pool
    with Server(env) as server, server.client(env) as client:
        streams = []
        for _ in range(60):  # More than AnyIO's 40 threads and the 50 database connections.
            manager = client.stream("GET", f"/batches/{batch}/events")
            stream = manager.__enter__()
            streams.append((manager, stream.iter_lines()))
            assert next(streams[-1][1]).startswith(":")
        assert pool.checkedout() == 0  # type: ignore[attr-defined]
        assert env.services.events.client_count == 60
        assert client.get(f"/batches/{batch}").status_code == 200
        upload(env.reviewer, batch, ("a.pdf", pdf()))
        for manager, lines in streams:
            assert next(events_in(lines))
            manager.__exit__(None, None, None)


@pytest.mark.usefixtures("heartbeat")
def test_stream_ends_with_the_session(env: Env) -> None:
    batch = new_batch(env.reviewer)
    with Server(env) as server, server.client(env) as client:
        with client.stream("GET", f"/batches/{batch}/events") as stream:
            lines = (line for line in stream.iter_lines() if line)
            assert [next(lines)[0] for _ in range(3)] == [":", ":", ":"], "heartbeats go on"
            env.admin.patch("/users/3", json={"is_active": False})
            assert all(line.startswith(":") for line in lines), "and then it simply ends"
        assert_error(client.get(f"/batches/{batch}/events"), 401, "NOT_AUTHENTICATED")


@pytest.mark.usefixtures("heartbeat")
def test_stream_ends_when_the_session_expires(env: Env) -> None:
    batch = new_batch(env.reviewer)
    sessions = env.services.sessions
    with (
        Server(env) as server,
        server.client(env) as client,
        client.stream("GET", f"/batches/{batch}/events") as stream,
    ):
        lines = stream.iter_lines()
        next(lines)
        now = sessions.clock()
        sessions.clock = lambda: now + sessions.idle_seconds + 1
        assert list(events_in(lines)) == []


def test_stream_ends_when_the_batch_is_deleted(env: Env) -> None:
    batch = new_batch(env.reviewer)
    with (
        Server(env) as server,
        server.client(env) as client,
        client.stream("GET", f"/batches/{batch}/events") as stream,
    ):
        lines = stream.iter_lines()
        next(lines)
        assert env.admin.delete(f"/batches/{batch}").status_code == 204
        list(lines)
    assert env.services.events.client_count == 0


def test_client_that_leaves_is_forgotten(env: Env) -> None:
    batch = new_batch(env.reviewer)
    hub = env.services.events
    left = threading.Event()
    subscribe = hub.subscribe

    class Watched:
        def __init__(self, batch_id: int) -> None:
            self._manager = subscribe(batch_id)

        def __enter__(self) -> Subscription:
            return self._manager.__enter__()

        def __exit__(self, *args: Any) -> None:
            self._manager.__exit__(*args)
            left.set()

    hub.subscribe = Watched  # type: ignore[assignment, method-assign]
    with Server(env) as server, server.client(env) as client:
        with client.stream("GET", f"/batches/{batch}/events") as stream:
            next(stream.iter_lines())
        assert left.wait(WAIT)
        assert hub.client_count == 0


def test_stopping_the_application_ends_streams(env: Env) -> None:
    batch = new_batch(env.reviewer)
    with (
        Server(env) as server,
        server.client(env) as client,
        client.stream("GET", f"/batches/{batch}/events") as stream,
    ):
        lines = stream.iter_lines()
        next(lines)
        env.services.events.close()
        list(lines)
        # A client that reconnects in the last moment is not kept either.
        with client.stream("GET", f"/batches/{batch}/events") as late:
            list(late.iter_lines())


def test_unknown_batch_and_anonymous_clients(env: Env) -> None:
    assert_error(env.viewer.get("/batches/99/events"), 404, "NOT_FOUND")
    batch = new_batch(env.reviewer)
    assert_error(env.anonymous().get(f"/batches/{batch}/events"), 401, "NOT_AUTHENTICATED")


# --- The hub ---


def in_loop(check: Callable[[EventHub], Any]) -> None:
    async def run() -> None:
        hub = EventHub()
        hub.open()
        await check(hub)

    asyncio.run(run())


def test_slow_clients_get_the_latest_state_only() -> None:
    async def check(hub: EventHub) -> None:
        with hub.subscribe(1) as subscription:
            for progress in range(1000):
                hub.publish(Change(1, 7, "OCR_RUNNING", progress / 1000))
            hub.publish(Change(1, 8, "QUEUED", 0))
            hub.publish(Change(2, 9, "QUEUED", 0))
            await asyncio.sleep(0)
            changes = subscription.changes()
            first, second = await anext(changes), await anext(changes)
            assert (first.document_id, first.progress) == (7, 0.999)
            assert second.document_id == 8
            assert not subscription._waiting

    in_loop(check)


def test_memory_of_a_client_that_does_not_read_is_bounded() -> None:
    async def check(hub: EventHub) -> None:
        with hub.subscribe(1) as subscription:
            for document in range(5000):
                hub.publish(Change(1, document, "QUEUED", 0))
            await asyncio.sleep(0)
            assert len(subscription._waiting) <= 500
            assert await anext(subscription.changes()) == Change(1), "reload everything"

    in_loop(check)


def test_changes_are_published_only_after_a_commit(env: Env) -> None:
    published: list[Change] = []
    hub = env.services.events
    hub.publish = published.append  # type: ignore[method-assign]
    batch = new_batch(env.reviewer)
    with pytest.raises(ValueError, match="stop"), env.services.db.write() as session:
        hub.announce(session, Change(batch, 1))
        raise ValueError("stop")
    assert published == []
    with env.services.db.write() as session:
        hub.announce(session, Change(batch, 1, "QUEUED", 0))
        hub.announce(session, Change(batch, 1, "FAILED", 1))
        session.connection()
        assert published == []
    assert published == [Change(batch, 1, "FAILED", 1)]


def test_review_actions_are_announced(env: Env) -> None:
    published: list[Change] = []
    batch = new_batch(env.reviewer)
    upload(env.reviewer, batch, ("a.pdf", pdf()))
    env.run_jobs()
    env.services.events.publish = published.append  # type: ignore[method-assign]
    env.reviewer.patch(
        "/documents/1/fields", json={"version": 2, "fields": [{"name": "tax", "value": "81.00"}]}
    )
    assert published.pop().status == "NEEDS_REVIEW"
    env.reviewer.post("/documents/1/verify", json={"version": 3})
    assert published.pop().status == "VERIFIED"
    reprocess(env.reviewer, 4)
    assert {change.document_id for change in published} == {1, None}


# --- The real process ---


def test_server_stops_promptly_with_an_open_stream(tmp_path: Path, make_env: MakeEnv) -> None:
    """Uvicorn waits for open requests before it tells the application to stop."""
    with socket.create_server(("127.0.0.1", 0)) as probe:
        port = probe.getsockname()[1]
    environment = os.environ | {
        "DATA_DIR": str(tmp_path / "server"),
        "OLLAMA_BASE_URL": "http://127.0.0.1:9",
        "PYTHONUNBUFFERED": "1",
    }
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
        cwd=REPO_ROOT / "backend",
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        creationflags=flags,
    )
    try:
        assert process.stdout is not None
        for line in process.stdout:
            if "Uvicorn running" in line:
                break
        base = f"http://127.0.0.1:{port}{API}"
        headers = {"X-Requested-With": "documatch"}
        with httpx.Client(base_url=base, headers=headers, timeout=WAIT) as client:
            admin = {"username": "admin", "display_name": "A", "password": PASSWORD}
            assert client.post("/setup/admin", json=admin).status_code == 201
            batch = client.post("/batches", json={"name": "b", "currency": "MYR"}).json()["id"]
            with client.stream("GET", f"/batches/{batch}/events") as stream:
                lines = stream.iter_lines()
                next(lines)
                if sys.platform == "win32":
                    process.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    process.send_signal(signal.SIGTERM)
                list(lines)
        output, _ = process.communicate(timeout=WAIT)
        assert "application_stopped" in output
        assert "Traceback" not in output
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(WAIT)
