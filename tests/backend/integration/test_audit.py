"""The audit log API: filters, paging, the chain check, and what an entry must never contain."""

import sqlite3
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from app.models import User
from app.services.audit import Action, EntityType
from conftest import Env
from support import PASSWORD, assert_error, audit_entries, new_batch

ENTRY_FIELDS = {
    "id",
    "occurred_at",
    "actor_type",
    "actor",
    "action",
    "entity_type",
    "entity_id",
    "batch_id",
    "batch_name",
    "before",
    "after",
    "metadata",
    "entry_hash",
    "prev_hash",
}


def entries(env: Env, **params: Any) -> list[dict[str, Any]]:
    response = env.viewer.get("/audit", params={"page_size": 200} | params)
    assert response.status_code == 200, response.text
    found: list[dict[str, Any]] = response.json()["items"]
    return found


def today(offset_days: int = 0) -> str:
    return (datetime.now(UTC) + timedelta(days=offset_days)).date().isoformat()


def test_entries_are_newest_first_and_paged(env: Env) -> None:
    new_batch(env.reviewer, name="First")
    new_batch(env.reviewer, name="Second")
    everything = entries(env)
    assert len(everything) == len(audit_entries(env.services.db))
    ids = [entry["id"] for entry in everything]
    assert ids == sorted(ids, reverse=True)
    first = env.viewer.get("/audit", params={"page_size": 2}).json()
    second = env.viewer.get("/audit", params={"page_size": 2, "page": 2}).json()
    assert first["total"] == second["total"] == len(everything)
    assert [entry["id"] for entry in first["items"] + second["items"]] == ids[:4]

    newest = everything[0]
    assert set(newest) == ENTRY_FIELDS
    assert newest["action"] == "BATCH_CREATED"
    assert newest["actor_type"] == "USER"
    assert newest["actor"] == {"id": 2, "display_name": "Reviewer User"}
    assert newest["batch_name"] == "Second"
    assert newest["after"]["name"] == "Second"
    assert newest["before"] is None
    assert newest["prev_hash"] == everything[1]["entry_hash"]
    assert len(newest["entry_hash"]) == 64


def test_filters(env: Env) -> None:
    first = new_batch(env.reviewer, name="First")
    second = new_batch(env.admin, name="Second")
    env.reviewer.patch(f"/batches/{first}", json={"name": "Renamed"})

    by_batch = entries(env, batch_id=first)
    assert [entry["action"] for entry in by_batch] == ["BATCH_UPDATED", "BATCH_CREATED"]
    assert {entry["batch_name"] for entry in by_batch} == {"Renamed"}
    assert [entry["entity_id"] for entry in entries(env, action="BATCH_CREATED")] == [
        second,
        first,
    ]
    assert len(entries(env, entity_type="batch", entity_id=second)) == 1
    assert {entry["action"] for entry in entries(env, entity_type="user")} == {
        "USER_CREATED",
        "USER_LOGIN",
    }
    by_admin = entries(env, actor_user_id=1, action="BATCH_CREATED")
    assert [entry["entity_id"] for entry in by_admin] == [second]
    assert entries(env, actor_type="AI") == []
    assert len(entries(env, actor_type="USER")) == len(entries(env))

    assert len(entries(env, occurred_from=today(), occurred_to=today())) == len(entries(env))
    assert entries(env, occurred_to=today(-1)) == []
    assert entries(env, occurred_from=today(1)) == []
    combined = entries(env, batch_id=first, action="BATCH_UPDATED", occurred_from=today())
    assert len(combined) == 1


def test_time_filters_take_days_or_instants(env: Env) -> None:
    batch = new_batch(env.reviewer)
    entry = entries(env, batch_id=batch)[0]
    stamp: str = entry["occurred_at"]  # 2026-01-15T08:30:00.123Z
    moment = datetime.fromisoformat(stamp)
    millisecond = timedelta(milliseconds=1)

    def found(**params: str) -> bool:
        return entry["id"] in {item["id"] for item in entries(env, batch_id=batch, **params)}

    # Both bounds are inclusive, to the millisecond.
    assert found(occurred_from=stamp, occurred_to=stamp)
    assert not found(occurred_from=(moment + millisecond).isoformat())
    assert not found(occurred_to=(moment - millisecond).isoformat())
    # The same instant in another time zone.
    elsewhere = moment.astimezone(timezone(timedelta(hours=8))).isoformat()
    assert "+08:00" in elsewhere
    assert found(occurred_from=elsewhere, occurred_to=elsewhere)
    # A local day as the browser sends it: from its start to its end, in UTC.
    day = moment.date()
    start = datetime.combine(day, datetime.min.time(), UTC)
    end = start + timedelta(days=1) - millisecond
    assert found(
        occurred_from=start.isoformat().replace("+00:00", "Z"),
        occurred_to=end.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
    )
    assert not found(occurred_to=(start - millisecond).isoformat())
    # Plain days still mean whole UTC days.
    assert found(occurred_from=day.isoformat(), occurred_to=day.isoformat())
    assert not found(occurred_to=(day - timedelta(days=1)).isoformat())


def test_bad_filters_are_refused(env: Env) -> None:
    for params in (
        {"action": "NOT_AN_ACTION"},
        {"entity_type": "banana"},
        {"actor_type": "ROBOT"},
        {"occurred_from": "31/01/2026"},
        {"occurred_from": "2026-01-15T08:30:00"},
        {"occurred_to": "2026-01-15T08:30"},
        {"occurred_to": "2026-02-30"},
        {"occurred_to": "2026-01-15T25:00:00Z"},
        {"occurred_from": "20260115"},
        # At the edge of the calendar: no UTC equivalent, or no day after it.
        {"occurred_from": "0001-01-01T00:00:00+14:00"},
        {"occurred_to": "9999-12-31"},
        {"occurred_to": "9999-12-31T23:59:59-12:00"},
        {"batch_id": 0},
        {"page_size": 201},
    ):
        assert_error(env.viewer.get("/audit", params=params), 400, "VALIDATION_ERROR")


def test_the_vocabulary_lists_every_filter_value(env: Env) -> None:
    body = env.viewer.get("/audit/actions").json()
    assert body["actions"] == sorted(action.value for action in Action)
    assert body["entity_types"] == sorted(kind.value for kind in EntityType)
    assert {"EXPORT_REQUESTED", "EXPORT_GENERATED", "EXPORT_FAILED"} <= set(body["actions"])
    assert "export" in body["entity_types"]


def test_a_deleted_batch_keeps_its_entries_without_a_name(env: Env) -> None:
    batch = new_batch(env.reviewer, name="Short-lived")
    assert env.admin.delete(f"/batches/{batch}").status_code == 204
    found = entries(env, batch_id=batch)
    assert [entry["action"] for entry in found] == ["BATCH_DELETED", "BATCH_CREATED"]
    assert {entry["batch_name"] for entry in found} == {None}
    assert found[0]["before"]["name"] == "Short-lived"


def test_only_admins_verify_the_chain(env: Env) -> None:
    new_batch(env.reviewer)
    assert_error(env.viewer.get("/audit/verify"), 403, "FORBIDDEN")
    assert_error(env.reviewer.get("/audit/verify"), 403, "FORBIDDEN")
    check = env.admin.get("/audit/verify").json()
    assert set(check) == {
        "valid",
        "entries",
        "total_entries",
        "head_hash",
        "first_invalid_id",
        "checked_at",
    }
    assert check["valid"] is True
    assert check["entries"] == check["total_entries"] == len(audit_entries(env.services.db))
    assert check["head_hash"] == entries(env)[0]["entry_hash"]
    assert check["first_invalid_id"] is None
    assert check["checked_at"].endswith("Z")


def test_verify_reports_where_the_chain_was_changed(env: Env) -> None:
    batch = new_batch(env.reviewer)
    target = entries(env, batch_id=batch)[0]["id"]
    new_batch(env.reviewer, name="Later")
    connection = sqlite3.connect(env.services.settings.db_path)
    connection.execute("DROP TRIGGER audit_log_no_update")
    connection.execute(
        'UPDATE audit_log SET after_json = \'{"name":"Forged"}\' WHERE id = ?', (target,)
    )
    connection.commit()
    connection.close()
    check = env.admin.get("/audit/verify").json()
    assert (check["valid"], check["first_invalid_id"]) == (False, target)
    assert check["entries"] == target
    # Every entry is counted, and the newest hash given, also past the break.
    assert check["total_entries"] == len(audit_entries(env.services.db))
    assert check["head_hash"] == entries(env)[0]["entry_hash"]
    # The changed entry is still shown, as it now reads.
    assert entries(env, batch_id=batch)[0]["after"] == {"name": "Forged"}


def test_unreadable_json_in_a_changed_entry_is_shown_as_text(env: Env) -> None:
    batch = new_batch(env.reviewer)
    connection = sqlite3.connect(env.services.settings.db_path)
    connection.execute("DROP TRIGGER audit_log_no_update")
    connection.execute("UPDATE audit_log SET after_json = 'not json' WHERE batch_id = ?", (batch,))
    connection.commit()
    connection.close()
    assert entries(env, batch_id=batch)[0]["after"] == {"unreadable": "not json"}
    assert env.admin.get("/audit/verify").json()["valid"] is False


def test_no_entry_contains_a_secret(env: Env) -> None:
    created = env.admin.post(
        "/users",
        json={
            "username": "auditor",
            "display_name": "Audit Person",
            "password": PASSWORD,
            "role": "viewer",
        },
    )
    assert created.status_code == 201, created.text
    user = created.json()["id"]
    first = env.login("auditor")
    new_password = "another long password"
    reset = env.admin.patch(f"/users/{user}", json={"password": new_password})
    assert reset.status_code == 200, reset.text
    second = env.login("auditor", new_password)
    own = env.admin.patch("/users/1", json={"password": "admin's new password"})
    assert own.status_code == 200, own.text
    assert second.post("/auth/logout").status_code == 204

    with env.services.db.read() as session:
        hashes = list(session.scalars(select(User.password_hash)))
    tokens = [
        token
        for client in (env.admin, env.reviewer, env.viewer, first, second)
        if (token := client.cookies.get("dm_session"))
    ]
    secrets = [
        *hashes,
        *tokens,
        "test-secret-" * 4,
        PASSWORD,
        new_password,
        "admin's new password",
        "$argon2",
    ]
    assert len(tokens) >= 4
    logged = env.admin.get("/audit", params={"page_size": 200}).json()["items"]
    assert {entry["action"] for entry in logged} >= {"USER_CREATED", "USER_UPDATED", "USER_LOGIN"}
    stored = [
        " ".join(str(value) for value in vars(entry).values())
        for entry in audit_entries(env.services.db)
    ]
    for text in [*stored, str(logged)]:
        for secret in secrets:
            assert secret not in text
