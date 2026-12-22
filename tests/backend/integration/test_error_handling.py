"""Rules of specification 11.1, 11.4 and 13.2 that no other module checks exactly."""

import sqlite3
from pathlib import Path

import pytest
from edge_fixtures import load
from sqlalchemy.exc import OperationalError

from app import db as db_module
from app.db import Database
from conftest import Env
from support import (
    NewInvoice,
    NewLine,
    assert_error,
    detail,
    files_under,
    listed,
    matches,
    new_batch,
    pdf,
    run_matching,
    seed,
    upload,
)

# --- E2: a PDF that was readable at upload but no longer is ---


def test_damaged_stored_pdf_fails_and_becomes_an_exception(env: Env) -> None:
    """Unreadable PDFs are refused at upload (D3); one that breaks later still fails cleanly."""
    batch = new_batch(env.reviewer)
    upload(env.reviewer, batch, ("a.pdf", pdf()), ("b.pdf", pdf(width=300)))
    files_under(env.data_dir / "files")[0].write_bytes(load("encrypted.pdf"))
    env.run_jobs()
    failed, other = detail(env.viewer, 1), detail(env.viewer, 2)
    assert (failed["status"], failed["error_code"]) == ("FAILED", "CORRUPT_FILE")
    assert other["status"] == "EXTRACTED"
    [exception] = listed(env.viewer, f"/batches/{batch}/exceptions")
    assert (exception["rule_code"], exception["exception_type"], exception["entity_id"]) == (
        "DOC-2",
        "EXTRACTION_FAILED",
        1,
    )


# --- E21: SQLite busy ---


def test_busy_database_is_tried_three_more_times_with_growing_pauses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Specification 11.2: three retries after 100, 300 and 900 ms, then the error."""
    connect = db_module._on_connect

    def impatient(connection: sqlite3.Connection, record: object) -> None:
        connect(connection, record)
        connection.execute("PRAGMA busy_timeout = 0")

    monkeypatch.setattr(db_module, "_on_connect", impatient)
    pauses: list[float] = []
    monkeypatch.setattr("app.db.time.sleep", pauses.append)
    path = tmp_path / "busy.db"
    database = Database(path)
    blocker = sqlite3.connect(path)
    blocker.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(OperationalError, match="locked"), database.write():
            pass
    finally:
        blocker.rollback()
        blocker.close()
        database.dispose()
    assert pauses == [0.1, 0.3, 0.9]


# --- 11.4: free-text notes are limited to 2,000 characters ---


def test_notes_are_limited_to_two_thousand_characters(env: Env) -> None:
    batch = new_batch(env.reviewer)
    seed(env.services.db, batch, [NewInvoice()], [NewLine()])
    run_matching(env, batch)
    [match] = matches(env.viewer, batch, status="SUGGESTED")
    url = f"/matches/{match['id']}/approve"
    error = assert_error(env.reviewer.post(url, json={"note": "x" * 2001}), 400, "VALIDATION_ERROR")
    assert error["details"][0]["field"] == "note"
    response = env.reviewer.post(url, json={"note": "x" * 2000})
    assert response.status_code == 200, response.text


# --- 13.2: the dedupe key prevents duplicate exceptions when the rules run again ---


def test_running_the_rules_again_adds_no_exception(env: Env) -> None:
    batch = new_batch(env.reviewer)
    seed(
        env.services.db,
        batch,
        [NewInvoice(), NewInvoice(number="INV-1002")],
        [NewLine(amount=200_000, description="ATM CASH", day="2026-01-15")],
    )
    run_matching(env, batch)
    url = f"/batches/{batch}/exceptions"
    first = sorted((row["id"], row["rule_code"]) for row in listed(env.viewer, url))
    assert {"DUP-2", "MIS-1", "SUS-3"} <= {rule for _, rule in first}
    for _ in range(2):
        assert env.reviewer.post(f"/batches/{batch}/validation-runs").status_code == 202
        env.run_jobs()
    run_matching(env, batch)
    assert sorted((row["id"], row["rule_code"]) for row in listed(env.viewer, url)) == first
