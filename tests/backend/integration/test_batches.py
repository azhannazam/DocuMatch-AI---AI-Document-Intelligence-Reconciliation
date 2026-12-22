from typing import Any

import pytest
from sqlalchemy import text

from conftest import Env
from support import (
    assert_error,
    audit_entries,
    chain_status,
    files_under,
    image,
    new_batch,
    pdf,
    upload,
)

VALID = {"name": "January", "currency": "MYR"}


def set_status(env: Env, batch_id: int, status: str) -> None:
    with env.services.db.write() as session:
        session.execute(
            text("UPDATE batches SET status = :status WHERE id = :id"),
            {"status": status, "id": batch_id},
        )


def test_create_and_read(env: Env) -> None:
    body = {
        "name": "  January 2026 ",
        "currency": " myr ",
        "period_start": "2026-01-01",
        "period_end": "2026-01-31",
    }
    response = env.reviewer.post("/batches", json=body)
    assert response.status_code == 201
    batch = response.json()
    created_at = batch.pop("created_at")
    assert created_at.endswith("Z")
    assert batch == {
        "id": 1,
        "name": "January 2026",
        "currency": "MYR",
        "period_start": "2026-01-01",
        "period_end": "2026-01-31",
        "status": "OPEN",
        "created_by": {"id": 2, "display_name": "Reviewer User"},
        "closed_at": None,
        "date_order": None,
        "document_count": 0,
        "open_exceptions": 0,
    }
    assert env.viewer.get("/batches/1").json() == batch | {
        "created_at": created_at,
        "documents": {"total": 0, "by_type": {}, "by_status": {}},
    }


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"name": ""}, "name"),
        ({"name": "x" * 121}, "name"),
        ({"name": None}, "name"),
        ({"name": "tab\there"}, "name"),
        ({"currency": "MY"}, "currency"),
        ({"currency": "MYRR"}, "currency"),
        ({"currency": "12A"}, "currency"),
        ({"currency": "ÅÄÖ"}, "currency"),
        ({"period_start": "01/02/2026"}, "period_start"),
        ({"period_start": "2026-02-30"}, "period_start"),
        ({"period_start": 1735689600}, "period_start"),
        ({"period_start": "2026-01-01T00:00:00"}, "period_start"),
        ({"period_start": "2026-02-01", "period_end": "2026-01-01"}, "period_end"),
        ({"status": "CLOSED"}, "status"),
    ],
)
def test_create_validation(env: Env, change: dict[str, Any], field: str) -> None:
    response = env.reviewer.post("/batches", json=VALID | change)
    error = assert_error(response, 400, "VALIDATION_ERROR")
    assert [detail["field"] for detail in error["details"]] == [field]


def test_update(env: Env) -> None:
    batch = new_batch(env.reviewer, period_start="2026-01-01", period_end="2026-01-31")
    url = f"/batches/{batch}"
    updated = env.reviewer.patch(url, json={"name": "Renamed"}).json()
    assert (updated["name"], updated["period_start"]) == ("Renamed", "2026-01-01")
    updated = env.reviewer.patch(url, json={"period_start": None}).json()
    assert (updated["period_start"], updated["period_end"]) == (None, "2026-01-31")

    for body in ({"period_start": "2026-02-01"}, {"name": None}, {"currency": "USD"}):
        assert_error(env.reviewer.patch(url, json=body), 400, "VALIDATION_ERROR")
    assert env.viewer.get(url).json()["period_start"] is None

    entries = len(audit_entries(env.services.db))
    assert env.reviewer.patch(url, json={}).status_code == 200
    assert env.reviewer.patch(url, json={"name": "Renamed"}).status_code == 200
    assert len(audit_entries(env.services.db)) == entries, "no change, no audit entry"


def test_lifecycle(env: Env) -> None:
    batch = new_batch(env.reviewer)
    url = f"/batches/{batch}"
    upload(env.reviewer, batch, ("a.pdf", pdf()))
    assert_error(env.admin.post(f"{url}/reopen"), 409, "INVALID_STATE_TRANSITION")

    closed = env.reviewer.post(f"{url}/close").json()
    assert closed["status"] == "CLOSED"
    assert closed["closed_at"].endswith("Z")
    assert closed["document_count"] == 1

    assert_error(env.reviewer.post(f"{url}/close"), 409, "INVALID_STATE_TRANSITION")
    assert_error(env.reviewer.patch(url, json={"name": "x"}), 409, "BATCH_CLOSED")
    assert_error(upload(env.reviewer, batch, ("b.png", image())), 409, "BATCH_CLOSED")
    assert_error(env.reviewer.delete("/documents/1"), 409, "BATCH_CLOSED")
    assert env.viewer.get("/documents/1/file").status_code == 200

    reopened = env.admin.post(f"{url}/reopen").json()
    assert (reopened["status"], reopened["closed_at"]) == ("OPEN", None)
    assert env.reviewer.delete("/documents/1").status_code == 204

    actions = [e.action for e in audit_entries(env.services.db) if e.batch_id == batch]
    assert actions == [
        "BATCH_CREATED",
        "DOCUMENT_UPLOADED",
        "BATCH_CLOSED",
        "BATCH_REOPENED",
        "DOCUMENT_DELETED",
    ]


def test_uploads_are_allowed_in_every_status_but_closed(env: Env) -> None:
    """Phase 3 contract, section 6: also after matching, which makes the batch READY_FOR_REVIEW."""
    batch = new_batch(env.reviewer)
    set_status(env, batch, "READY_FOR_REVIEW")
    assert upload(env.reviewer, batch, ("a.pdf", pdf())).status_code == 202
    set_status(env, batch, "PROCESSING")
    assert upload(env.reviewer, batch, ("b.pdf", pdf(width=300))).status_code == 202
    set_status(env, batch, "CLOSED")
    assert_error(upload(env.reviewer, batch, ("c.pdf", pdf(width=400))), 409, "BATCH_CLOSED")


def test_date_order(env: Env) -> None:
    batch = new_batch(env.reviewer, date_order="DMY")
    url = f"/batches/{batch}"
    assert env.viewer.get(url).json()["date_order"] == "DMY"
    assert env.reviewer.patch(url, json={"name": "x"}).json()["date_order"] == "DMY"
    assert env.reviewer.patch(url, json={"date_order": "MDY"}).json()["date_order"] == "MDY"
    assert env.reviewer.patch(url, json={"date_order": None}).json()["date_order"] is None
    response = env.reviewer.patch(url, json={"date_order": "YMD"})
    assert_error(response, 400, "VALIDATION_ERROR")
    last = audit_entries(env.services.db)[-1]
    assert last.action == "BATCH_UPDATED"
    assert '"date_order":null' in str(last.after_json)


def test_running_job_blocks_closing_and_deleting(env: Env) -> None:
    batch = new_batch(env.reviewer)
    with env.services.db.write() as session:
        session.execute(
            text(
                "INSERT INTO jobs (job_type, payload_json, batch_id, status, run_after, created_at)"
                " VALUES ('RUN_MATCHING', '{}', :id, 'RUNNING', 'now', 'now')"
            ),
            {"id": batch},
        )
    response = env.reviewer.post(f"/batches/{batch}/close")
    assert_error(response, 409, "INVALID_STATE_TRANSITION")
    assert_error(env.admin.delete(f"/batches/{batch}"), 409, "INVALID_STATE_TRANSITION")


def test_delete_removes_documents_and_files(env: Env) -> None:
    batch, other = new_batch(env.reviewer), new_batch(env.reviewer)
    upload(env.reviewer, batch, ("a.pdf", pdf()), ("b.png", image()))
    upload(env.reviewer, other, ("a.pdf", pdf()))
    env.reviewer.post(f"/batches/{batch}/close")

    assert env.admin.delete(f"/batches/{batch}").status_code == 204
    assert_error(env.viewer.get(f"/batches/{batch}"), 404, "NOT_FOUND")
    assert_error(env.viewer.get("/documents/1"), 404, "NOT_FOUND")
    assert_error(env.admin.delete(f"/batches/{batch}"), 404, "NOT_FOUND")
    remaining = files_under(env.data_dir / "files")
    assert [path.parent.parent.name for path in remaining] == [str(other)]
    assert list((env.data_dir / "tmp").iterdir()) == []

    entry = audit_entries(env.services.db)[-1]
    assert (entry.action, entry.batch_id) == ("BATCH_DELETED", batch)
    assert '"document_count":2' in str(entry.before_json)
    assert chain_status(env.services.db).valid


def test_ids_are_not_reused_after_deletion(env: Env) -> None:
    batch = new_batch(env.reviewer)
    env.admin.delete(f"/batches/{batch}")
    assert new_batch(env.reviewer) == batch + 1


def test_list_filters_and_paging(env: Env) -> None:
    for name in ("Alpha", "100% done", "1000 done", "a_b", "axb", "back\\slash"):
        new_batch(env.reviewer, name=name)
    env.reviewer.post("/batches/1/close")
    upload(env.reviewer, 2, ("a.pdf", pdf()))

    def names(**params: Any) -> list[str]:
        response = env.viewer.get("/batches", params=params)
        assert response.status_code == 200
        return [batch["name"] for batch in response.json()["items"]]

    everything = ["back\\slash", "axb", "a_b", "1000 done", "100% done", "Alpha"]
    assert names() == everything
    assert names(q="  ") == everything
    assert names(q="ALPH") == ["Alpha"]
    assert names(q="100%") == ["100% done"]
    assert names(q="a_b") == ["a_b"]
    assert names(q="\\") == ["back\\slash"]
    assert names(status="CLOSED") == ["Alpha"]
    assert names(status="OPEN", q="alpha") == []
    assert names(page=2, page_size=4) == ["100% done", "Alpha"]
    assert names(page=99) == []
    page = env.viewer.get("/batches", params={"page": 2, "page_size": 4}).json()
    assert (page["page"], page["page_size"], page["total"]) == (2, 4, 6)
    assert [batch["document_count"] for batch in page["items"]] == [1, 0]


@pytest.mark.parametrize(
    "params",
    [{"page": 0}, {"page_size": 201}, {"page_size": 0}, {"page": "x"}, {"status": "NOPE"}],
)
def test_list_parameter_validation(env: Env, params: dict[str, Any]) -> None:
    error = assert_error(env.viewer.get("/batches", params=params), 400, "VALIDATION_ERROR")
    assert error["details"][0]["field"] == next(iter(params))


@pytest.mark.parametrize("batch_id", ["0", "-1", "abc", str(2**63), str(10**30)])
def test_impossible_ids(env: Env, batch_id: str) -> None:
    assert_error(env.viewer.get(f"/batches/{batch_id}"), 400, "VALIDATION_ERROR")
