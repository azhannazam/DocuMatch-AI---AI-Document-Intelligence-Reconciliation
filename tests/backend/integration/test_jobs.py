"""The queue and its workers: races, cancelling, stopping and restarting."""

import json
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.config import Settings
from app.container import Container, build_container
from app.models import BatchStatus
from app.pipelines.types import PipelineError
from app.services import worker as worker_module
from app.services.job_queue import ClaimedJob, derive_batch_status
from app.services.processing import Engines
from conftest import Env, MakeEnv
from fakes import INVOICE, FakeExtractor, FakeReader
from support import (
    assert_error,
    audit_entries,
    batch_status,
    chain_status,
    detail,
    files_under,
    make_settings,
    new_batch,
    pdf,
    reprocess,
    row_counts,
    upload,
)

WAIT = 10.0


@pytest.fixture
def batch(env: Env) -> int:
    return new_batch(env.reviewer)


def put(env: Env, batch: int, count: int) -> None:
    files = [(f"{number}.pdf", pdf(width=200 + number)) for number in range(count)]
    assert upload(env.reviewer, batch, *files).status_code == 202


def claim(env: Env) -> ClaimedJob:
    claimed = env.services.queue.claim()
    assert claimed is not None
    return claimed


class Gate:
    """Lets a worker thread arrive somewhere and wait there until the test lets it go on."""

    def __init__(self) -> None:
        self.arrived = threading.Event()
        self.opened = threading.Event()

    def __call__(self) -> None:
        self.arrived.set()
        assert self.opened.wait(WAIT)


def in_thread(action: Callable[[], Any]) -> threading.Thread:
    thread = threading.Thread(target=action, daemon=True)
    thread.start()
    return thread


def test_batch_status_rule() -> None:
    assert derive_batch_status(is_closed=False, has_active_jobs=False) is BatchStatus.OPEN
    assert derive_batch_status(is_closed=False, has_active_jobs=True) is BatchStatus.PROCESSING
    assert derive_batch_status(is_closed=True, has_active_jobs=False) is BatchStatus.CLOSED


# --- Claiming ---


def test_every_job_is_claimed_exactly_once(env: Env, batch: int) -> None:
    put(env, batch, 12)
    start = threading.Barrier(6)

    def claim_all(_: int) -> list[int]:
        start.wait(WAIT)
        found = []
        while (claimed := env.services.queue.claim()) is not None:
            found.append(claimed.id)
        return found

    with ThreadPoolExecutor(6) as pool:
        claims = [job for jobs in pool.map(claim_all, range(6)) for job in jobs]
    assert sorted(claims) == list(range(1, 13))


def test_oldest_job_goes_first(env: Env, batch: int) -> None:
    put(env, batch, 3)
    assert [claim(env).document_id for _ in range(3)] == [1, 2, 3]


def test_progress_is_visible_while_running(env: Env, batch: int) -> None:
    env.reader.pages = 4
    seen = []

    def look() -> None:
        body = detail(env.viewer)
        seen.append((body["status"], body["job"]["status"], body["job"]["progress"]))

    env.extractor.before = look
    env.reader.before = look
    put(env, batch, 1)
    env.run_jobs()
    assert seen == [("OCR_RUNNING", "RUNNING", 0), ("EXTRACTING", "RUNNING", 0.6)]


# --- Cancelling ---


def test_cancel_a_waiting_job(env: Env, batch: int) -> None:
    put(env, batch, 1)
    response = env.reviewer.post("/jobs/1/cancel")
    assert response.status_code == 200
    assert response.json()["status"] == "CANCELLED"
    body = detail(env.viewer)
    assert (body["status"], body["error_code"], body["job"]) == ("FAILED", "CANCELLED", None)
    assert batch_status(env.viewer, batch) == "OPEN"
    assert env.run_jobs() == 0
    entry = audit_entries(env.services.db)[-1]
    assert (entry.action, entry.actor_user_id) == ("PROCESSING_CANCELLED", 2)

    assert_error(env.reviewer.post("/jobs/1/cancel"), 409, "INVALID_STATE_TRANSITION")
    assert_error(env.reviewer.post("/jobs/9/cancel"), 404, "NOT_FOUND")
    assert reprocess(env.reviewer, body["version"]).json()["status"] == "QUEUED"


def test_running_documents_cannot_be_changed(env: Env, batch: int) -> None:
    put(env, batch, 1)
    claim(env)
    for response in (
        env.reviewer.post("/jobs/1/cancel"),
        env.reviewer.delete("/documents/1"),
        env.reviewer.post(f"/batches/{batch}/close"),
        env.admin.delete(f"/batches/{batch}"),
        reprocess(env.reviewer, 1),
        env.reviewer.patch("/documents/1", json={"version": 1, "doc_type": "RECEIPT"}),
        env.reviewer.patch("/documents/1/fields", json={"version": 1}),
    ):
        assert_error(response, 409, "INVALID_STATE_TRANSITION")


def test_cancel_and_claim_cannot_both_win(env: Env, batch: int) -> None:
    put(env, batch, 10)
    start = threading.Barrier(2)
    claimed: list[int] = []

    def claim_all() -> None:
        start.wait(WAIT)
        while (job := env.services.queue.claim()) is not None:
            claimed.append(job.id)

    thread = in_thread(claim_all)
    start.wait(WAIT)
    # From the other end, so that both meet in the middle.
    statuses = {
        job: env.reviewer.post(f"/jobs/{job}/cancel").status_code for job in range(10, 0, -1)
    }
    thread.join(WAIT)
    cancelled = {job for job, status in statuses.items() if status == 200}
    assert cancelled | set(claimed) == set(range(1, 11))
    assert not cancelled & set(claimed)
    for job in range(1, 11):
        expected = "FAILED" if job in cancelled else "OCR_RUNNING"
        assert detail(env.viewer, job)["status"] == expected


# --- Closing and deleting ---


def test_closing_cancels_what_waits(env: Env, batch: int) -> None:
    put(env, batch, 2)
    closed = env.reviewer.post(f"/batches/{batch}/close")
    assert closed.json()["status"] == "CLOSED"
    assert env.run_jobs() == 0
    assert detail(env.viewer)["error_code"] == "CANCELLED"
    entry = audit_entries(env.services.db)[-1]
    assert (entry.action, '"cancelled_jobs":2' in str(entry.metadata_json)) == (
        "BATCH_CLOSED",
        True,
    )
    assert env.admin.post(f"/batches/{batch}/reopen").json()["status"] == "OPEN"
    assert reprocess(env.reviewer, detail(env.viewer)["version"]).status_code == 200


def test_deleting_cancels_what_waits(env: Env, batch: int) -> None:
    put(env, batch, 3)
    assert env.reviewer.delete("/documents/2").status_code == 204
    assert batch_status(env.viewer, batch) == "PROCESSING"
    assert env.viewer.get("/jobs/2").json()["status"] == "CANCELLED"
    assert env.run_jobs() == 2
    put_back = new_batch(env.reviewer)
    put(env, put_back, 1)
    assert env.admin.delete(f"/batches/{put_back}").status_code == 204
    assert env.run_jobs() == 0


@pytest.mark.parametrize("change", ["delete", "close", "other job"])
def test_result_is_dropped_when_nobody_wants_it(env: Env, batch: int, change: str) -> None:
    """The API refuses these changes while a job runs, so they are made behind its back."""
    statements = {
        "delete": "DELETE FROM documents",
        "close": "UPDATE batches SET closed_at = 'now', status = 'CLOSED'",
        "other job": "UPDATE jobs SET locked_at = 'later'",
    }

    def interfere() -> None:
        with env.services.db.write() as session:
            session.execute(text(statements[change]))

    env.extractor.before = interfere
    put(env, batch, 1)
    env.run_jobs()
    assert set(row_counts(env.services.db).values()) == {0}
    assert files_under(env.data_dir / "tmp") == []
    assert not [p for p in files_under(env.data_dir / "files") if p.suffix == ".png"]
    expected = "RUNNING" if change == "other job" else "CANCELLED"
    assert env.viewer.get("/jobs/1").json()["status"] == expected


# --- Worker threads ---


def test_threads_process_uploads_two_at_a_time(make_env: MakeEnv) -> None:
    env = make_env(job_workers=2)
    batch = new_batch(env.reviewer)
    both = threading.Barrier(2)
    done = threading.Event()
    env.reader.before = lambda: both.wait(WAIT) and None
    complete = env.services.queue.succeed
    finished = []

    def succeed(*args: Any) -> None:
        complete(*args)
        finished.append(1)
        if len(finished) == 2:
            done.set()

    env.services.queue.succeed = succeed  # type: ignore[method-assign]
    put(env, batch, 2)
    assert done.wait(WAIT)


def test_a_broken_job_does_not_stop_the_threads(
    make_env: MakeEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker_module, "_PAUSE_AFTER_ERROR_SECONDS", 0.01)
    calls = []
    done = threading.Event()

    def process(claimed: ClaimedJob) -> None:
        calls.append(claimed.id)
        if len(calls) == 1:
            raise RuntimeError("the disk is gone")
        done.set()

    env = make_env()
    worker = worker_module.Worker(env.services.queue, process, 1)
    batch = new_batch(env.reviewer)
    worker.start()
    try:
        put(env, batch, 2)
        assert done.wait(WAIT)
    finally:
        worker.stop(WAIT)
    assert detail(env.viewer, 1)["status"] == "FAILED"


# --- Stopping ---


@pytest.fixture
def start(tmp_path: Path) -> Any:
    """Start and stop the services of one data directory without a web server."""
    running: list[Container] = []

    def build(engines: Engines, **settings: Any) -> Container:
        config: Settings = make_settings(tmp_path / "data", **settings)
        config.data_dir.mkdir(exist_ok=True)
        container = build_container(config, engines)
        running.append(container)
        return container

    yield build
    for container in running:
        container.close()


def seed(container: Container, documents: int = 1) -> None:
    """Rows as Phase 1 would have left them, with files."""
    files = container.files.files_dir
    with container.db.write() as session:
        session.execute(
            text(
                "INSERT INTO users (id, username, display_name, password_hash, role, created_at)"
                " VALUES (1, 'u', 'U', 'x', 'admin', 'now')"
            )
        )
        session.execute(
            text(
                "INSERT INTO batches (id, name, currency, created_by, created_at)"
                " VALUES (1, 'b', 'MYR', 1, 'now')"
            )
        )
        for number in range(1, documents + 1):
            import hashlib

            content = pdf(width=200 + number)
            sha256 = hashlib.sha256(content).hexdigest()
            path = files / "1" / str(number) / f"{sha256}.pdf"
            path.parent.mkdir(parents=True)
            path.write_bytes(content)
            session.execute(
                text(
                    "INSERT INTO documents (id, batch_id, original_filename, stored_path,"
                    " mime_type, file_size_bytes, sha256, uploaded_by, uploaded_at)"
                    " VALUES (:id, 1, 'a.pdf', :path, 'application/pdf', 1, :sha, 1, 'now')"
                ),
                {
                    "id": number,
                    "path": path.relative_to(container.settings.data_dir).as_posix(),
                    "sha": sha256,
                },
            )


def scalar(container: Container, query: str) -> Any:
    with container.db.read() as session:
        return session.scalar(text(query))


def test_stopping_does_not_wait_for_the_model(start: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.container._SHUTDOWN_GRACE_SECONDS", 0.05)
    gate = Gate()
    extractor = FakeExtractor()
    extractor.before = gate
    first = start(Engines(FakeReader(), extractor))
    seed(first)
    first.queue.recover()  # Phase 1 left the document UPLOADED.
    thread = in_thread(first.worker.run_one)
    assert gate.arrived.wait(WAIT)
    first.close()
    assert thread.is_alive(), "the model call is still going on"
    assert scalar(first, "SELECT status FROM jobs") == "QUEUED"
    assert scalar(first, "SELECT attempts FROM jobs") == 0, "stopping is not a failed attempt"

    second = start(Engines(FakeReader(), FakeExtractor()))
    assert second.worker.run_one()
    assert scalar(second, "SELECT status FROM documents") == "EXTRACTED"
    before = row_counts(second.db)
    gate.opened.set()
    thread.join(WAIT)
    assert not thread.is_alive()
    assert row_counts(second.db) == before, "the late result is ignored"
    assert before["invoices"] == 1


def test_a_job_claimed_while_stopping_is_given_back(env: Env, batch: int) -> None:
    put(env, batch, 1)
    env.services.worker.stop(0)
    assert env.services.worker.run_one() is False
    assert detail(env.viewer)["job"]["status"] == "QUEUED"
    assert detail(env.viewer)["job"]["attempts"] == 0


# --- Restarting after a crash (scenario 5) ---


def test_interrupted_job_runs_again_without_duplicates(start: Any) -> None:
    first = start(Engines(FakeReader(), FakeExtractor()))
    seed(first)
    first.queue.recover()
    assert first.queue.claim() is not None  # The process dies here.
    (first.files.temp_dir / "pages-dead").mkdir()
    orphan = first.files.files_dir / "1" / "1" / "pages-orphan"
    orphan.mkdir()
    (orphan / "1.png").write_bytes(b"x")

    second = start(Engines(FakeReader(), FakeExtractor()))
    assert scalar(second, "SELECT status FROM documents") == "QUEUED"
    assert list(second.files.temp_dir.iterdir()) == []
    assert not orphan.exists()
    assert second.worker.run_one()
    assert not second.worker.run_one()
    counts = row_counts(second.db)
    assert (counts["invoices"], counts["document_pages"]) == (1, 1)
    assert counts["field_values"] == len(INVOICE)
    assert scalar(second, "SELECT status FROM batches") == "OPEN"


def test_a_document_that_kills_the_process_fails_after_three_tries(start: Any) -> None:
    container = start(Engines(FakeReader(), FakeExtractor()))
    seed(container, documents=1)
    container.queue.recover()
    for _ in range(3):
        claimed = container.queue.claim()
        assert (claimed.document_id, claimed.attempt) == (1, 1), "a crash is not a failed attempt"
        container.queue.recover()
    assert scalar(container, "SELECT status FROM documents WHERE id = 1") == "FAILED"
    assert "3 times" in scalar(container, "SELECT error_message FROM documents WHERE id = 1")
    assert container.queue.claim() is None
    assert audit_entries(container.db)[-1].action == "EXTRACTION_FAILED"
    assert chain_status(container.db).valid


def test_waiting_for_ollama_does_not_count_as_a_crash(start: Any) -> None:
    extractor = FakeExtractor()
    extractor.failures = [PipelineError("LLM_UNAVAILABLE", "Off.", retryable=True)] * 2
    container = start(Engines(FakeReader(), extractor))
    seed(container, documents=1)
    container.queue.recover()
    for hours in (0, 1):
        later = datetime.now(UTC) + timedelta(hours=hours)
        container.queue.clock = lambda later=later: later
        assert container.worker.run_one()
    later = datetime.now(UTC) + timedelta(hours=2)
    container.queue.clock = lambda: later
    assert container.queue.claim().attempt == 3
    container.queue.recover()
    assert scalar(container, "SELECT status FROM documents") == "QUEUED"
    assert container.worker.run_one()
    assert scalar(container, "SELECT status FROM documents") == "EXTRACTED"


def test_startup_repairs_states(start: Any) -> None:
    container = start(Engines(FakeReader(), FakeExtractor()))
    seed(container, documents=3)
    with container.db.write() as session:
        session.execute(text("UPDATE documents SET status = 'EXTRACTING' WHERE id = 2"))
        session.execute(text("UPDATE documents SET status = 'VERIFIED' WHERE id = 3"))
        for payload in ("{}", '{"document_id": 99}'):
            session.execute(
                text(
                    "INSERT INTO jobs (job_type, payload_json, status, run_after, created_at)"
                    " VALUES ('PROCESS_DOCUMENT', :payload, 'RUNNING', 'x', 'x')"
                ),
                {"payload": payload},
            )
    container.queue.recover()
    with container.db.read() as session:
        rows = session.execute(text("SELECT payload_json, status FROM jobs ORDER BY id")).all()
    assert [status for _, status in rows] == ["CANCELLED", "CANCELLED", "QUEUED", "QUEUED"]
    assert [json.loads(payload)["document_id"] for payload, _ in rows[2:]] == [1, 2]
    assert scalar(container, "SELECT status FROM batches") == "PROCESSING"
    container.queue.recover()
    assert scalar(container, "SELECT count(*) FROM jobs") == 4, "nothing is queued twice"


def test_phase_1_uploads_in_a_closed_batch_wait_until_it_is_reopened(env: Env, batch: int) -> None:
    put(env, batch, 1)
    env.reviewer.post(f"/batches/{batch}/close")
    with env.services.db.write() as session:
        session.execute(text("UPDATE documents SET status = 'UPLOADED'"))
    env.services.queue.recover()
    assert detail(env.viewer)["status"] == "UPLOADED"
    assert env.admin.post(f"/batches/{batch}/reopen").json()["status"] == "PROCESSING"
    assert env.run_jobs() == 1
    assert detail(env.viewer)["status"] == "EXTRACTED"


# --- The database is not locked while OCR and the model work ---


def test_other_writes_go_on_while_a_document_is_processed(env: Env, batch: int) -> None:
    results = []

    def write() -> None:
        started = threading.Event()

        def rename() -> None:
            started.set()
            results.append(env.reviewer.patch(f"/batches/{batch}", json={"name": "New"}))

        thread = in_thread(rename)
        assert started.wait(WAIT)
        thread.join(2)  # A held write lock would make the request wait for five seconds.
        assert not thread.is_alive()

    env.reader.before = write
    env.extractor.before = write
    put(env, batch, 1)
    env.run_jobs()
    assert [response.status_code for response in results] == [200, 200]
    assert detail(env.viewer)["status"] == "EXTRACTED"


def test_failure_message_of_a_job_is_shown_as_the_pipeline_wrote_it(env: Env, batch: int) -> None:
    env.extractor.failures = [PipelineError("OCR_NO_TEXT", "No text was found. Scan it again.")]
    put(env, batch, 1)
    env.run_jobs()
    body = detail(env.viewer)
    assert (body["error_code"], body["error_message"]) == (
        "OCR_NO_TEXT",
        "No text was found. Scan it again.",
    )
    client: TestClient = env.viewer
    assert client.get("/jobs/1").json()["attempts"] == 1, "not worth a retry"
