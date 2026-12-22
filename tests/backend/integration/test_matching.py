"""Matching runs: what they store, what they keep, and what happens when things go wrong."""

import json
import time
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.engines import matching as engine
from app.engines.types import AiHint
from app.models import MatchGroup, MatchingRun
from conftest import Env, MakeEnv
from fakes import FakeAssistant
from support import (
    NewInvoice,
    NewLine,
    assert_error,
    audit_entries,
    batch_status,
    chain_status,
    listed,
    matches,
    new_batch,
    pdf,
    run_matching,
    seed,
    summary,
    upload,
)


@pytest.fixture
def batch(env: Env) -> int:
    return new_batch(env.reviewer)


def actions(env: Env) -> list[str]:
    return [entry.action for entry in audit_entries(env.services.db)]


def statuses(env: Env, batch: int, kind: str) -> list[str]:
    return [row["reconciliation_status"] for row in listed(env.viewer, f"/batches/{batch}/{kind}")]


def test_a_referenced_payment_is_matched_automatically(env: Env, batch: int) -> None:
    seed(env.services.db, batch, [NewInvoice()], [NewLine(reference="INV-1001")])
    assert batch_status(env.viewer, batch) == "OPEN"
    response = env.reviewer.post(f"/batches/{batch}/matching-runs")
    assert response.status_code == 202, response.text
    assert response.json()["job_type"] == "RUN_MATCHING"
    assert batch_status(env.viewer, batch) == "PROCESSING"
    assert summary(env.viewer, batch)["matching"]["job"]["status"] == "QUEUED"
    env.run_jobs()

    [match] = matches(env.viewer, batch)
    assert (match["status"], match["origin"], match["all_gates_passed"]) == (
        "AUTO_MATCHED",
        "ENGINE",
        True,
    )
    assert match["difference_minor"] == 0
    assert statuses(env, batch, "invoices") == ["RECONCILED"]
    assert statuses(env, batch, "transactions") == ["RECONCILED"]
    assert listed(env.viewer, f"/batches/{batch}/transactions")[0]["allocated_minor"] == 100_000
    assert batch_status(env.viewer, batch) == "READY_FOR_REVIEW"
    run = summary(env.viewer, batch)["matching"]
    assert run["last_run"]["status"] == "SUCCEEDED"
    assert run["last_run"]["started_by"]["display_name"] == "Reviewer User"
    assert run["last_run"]["stats"]["auto_matched"] == 1
    assert (run["is_stale"], run["job"]) == (False, None)
    found = actions(env)
    assert found.index("MATCHING_RUN_STARTED") < found.index("MATCH_CREATED")
    assert found.index("MATCH_CREATED") < found.index("MATCHING_RUN_COMPLETED")
    created = next(
        entry for entry in audit_entries(env.services.db) if entry.action == "MATCH_CREATED"
    )
    assert created.actor_type == "SYSTEM"
    assert json.loads(created.after_json or "{}")["status"] == "AUTO_MATCHED"
    assert chain_status(env.services.db).valid


def test_automatic_matches_need_approval_when_the_setting_says_so(env: Env, batch: int) -> None:
    response = env.admin.put("/settings", json={"require_approval_for_auto_matches": True})
    assert response.status_code == 200, response.text
    seed(env.services.db, batch, [NewInvoice()], [NewLine(reference="INV-1001")])
    run_matching(env, batch)
    assert matches(env.viewer, batch)[0]["status"] == "AUTO_MATCHED"
    assert statuses(env, batch, "invoices") == ["SUGGESTED"]
    assert statuses(env, batch, "transactions") == ["SUGGESTED"]

    match = matches(env.viewer, batch)[0]
    assert env.reviewer.post(f"/matches/{match['id']}/approve").status_code == 200
    assert statuses(env, batch, "invoices") == ["RECONCILED"]


def test_automatic_only_when_every_gate_passed(env: Env, batch: int) -> None:
    seed(
        env.services.db,
        batch,
        [NewInvoice(), NewInvoice(number="INV-2002", total=70_000)],
        [NewLine(reference="INV-1001"), NewLine(amount=69_000, reference="INV-2002")],
    )
    run_matching(env, batch)
    found = {match["invoices"][0]["invoice_number"]: match for match in matches(env.viewer, batch)}
    assert found["INV-1001"]["status"] == "AUTO_MATCHED"
    assert found["INV-2002"]["status"] == "SUGGESTED"
    assert not found["INV-2002"]["all_gates_passed"]
    with env.services.db.read() as session:
        for group in session.scalars(select(MatchGroup)):
            checks = json.loads(group.rule_checks_json)
            if group.status == "AUTO_MATCHED":
                assert group.all_gates_passed == 1
                assert all(check["passed"] for check in checks if check["is_gate"])


def test_the_database_refuses_an_automatic_match_that_failed_a_gate(env: Env, batch: int) -> None:
    """BR-1, below every service."""
    with pytest.raises(IntegrityError), env.services.db.write() as session:
        session.execute(
            text(
                "INSERT INTO match_groups (batch_id, match_type, origin, status,"
                " rule_checks_json, all_gates_passed, pair_key, created_at) VALUES"
                " (:batch, 'ONE_TO_ONE', 'ENGINE', 'AUTO_MATCHED', '[]', 0, 'BT:1|INV:1', 'now')"
            ),
            {"batch": batch},
        )


def test_running_again_keeps_ids_and_decisions(env: Env, batch: int) -> None:
    seed(
        env.services.db,
        batch,
        [
            NewInvoice(),
            NewInvoice(number="INV-2002", total=70_000),
            NewInvoice(number="INV-3003", total=30_000, supplier="Contoso Trading"),
        ],
        [
            NewLine(reference="INV-1001"),
            NewLine(amount=70_000),
            NewLine(amount=30_000, description="TRF CONTOSO TRADING"),
        ],
    )
    run_matching(env, batch)
    first = {match["id"]: match for match in matches(env.viewer, batch)}
    suggested = sorted(key for key, match in first.items() if match["status"] == "SUGGESTED")
    assert len(suggested) == 2, first
    approved, rejected = suggested
    assert env.reviewer.post(f"/matches/{approved}/approve").status_code == 200
    response = env.reviewer.post(f"/matches/{rejected}/reject", json={"note": "Wrong payment"})
    assert response.status_code == 200, response.text
    before = {match["id"]: match["status"] for match in matches(env.viewer, batch)}
    rejected_line = first[rejected]["transactions"][0]["id"]

    run_matching(env, batch)
    after = {match["id"]: match["status"] for match in matches(env.viewer, batch)}
    assert after == before, "same ids, same decisions"
    proposals = [
        match
        for match in matches(env.viewer, batch, status="SUGGESTED")
        if match["transactions"][0]["id"] == rejected_line
    ]
    assert proposals == [], "a rejected pair is not proposed again"
    completed = [
        entry
        for entry in audit_entries(env.services.db)
        if entry.action == "MATCHING_RUN_COMPLETED"
    ]
    metadata = json.loads(completed[-1].metadata_json or "{}")
    assert (metadata["created"], metadata["removed"]) == (0, 0)


def test_refused_while_documents_are_processed(env: Env, batch: int) -> None:
    upload(env.reviewer, batch, ("a.pdf", pdf()))
    response = env.reviewer.post(f"/batches/{batch}/matching-runs")
    assert_error(response, 409, "INVALID_STATE_TRANSITION")
    env.run_jobs()
    assert env.reviewer.post(f"/batches/{batch}/matching-runs").status_code == 202
    assert_error(env.reviewer.post(f"/batches/{batch}/matching-runs"), 409, "JOB_ALREADY_RUNNING")
    assert_error(env.reviewer.post(f"/batches/{batch}/validation-runs"), 409, "JOB_ALREADY_RUNNING")
    env.run_jobs()
    assert env.reviewer.post(f"/batches/{batch}/validation-runs").status_code == 202
    env.run_jobs()
    assert "VALIDATION_RUN_COMPLETED" in actions(env)


def test_a_cancelled_run_leaves_nothing_behind(env: Env, batch: int) -> None:
    seed(env.services.db, batch, [NewInvoice()], [NewLine(reference="INV-1001")])
    job = env.reviewer.post(f"/batches/{batch}/matching-runs").json()
    response = env.reviewer.post(f"/jobs/{job['id']}/cancel")
    assert response.status_code == 200, response.text
    env.run_jobs()
    assert matches(env.viewer, batch) == []
    assert summary(env.viewer, batch)["matching"]["last_run"]["status"] == "FAILED"
    assert batch_status(env.viewer, batch) == "OPEN"


def test_results_go_stale_when_data_changes(env: Env, batch: int) -> None:
    seeded = seed(env.services.db, batch, [NewInvoice()], [NewLine(reference="INV-1001")])
    run_matching(env, batch)
    assert summary(env.viewer, batch)["matching"]["is_stale"] is False
    response = env.reviewer.delete(f"/documents/{seeded.statement}")
    assert response.status_code == 204, response.text
    assert summary(env.viewer, batch)["matching"]["is_stale"] is True
    assert matches(env.viewer, batch) == []
    assert statuses(env, batch, "invoices") == ["UNMATCHED"]
    run_matching(env, batch)
    assert summary(env.viewer, batch)["matching"]["is_stale"] is False


def test_data_that_changes_while_matching_is_loaded_again(
    env: Env, batch: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(env.services.db, batch, [NewInvoice()], [NewLine(reference="INV-1001")])
    plan = engine.plan_matches
    calls: list[int] = []

    def changing(data: Any, config: Any) -> Any:
        calls.append(len(data.transactions))
        if len(calls) == 1:
            # Someone adds a payment while the plan is made.
            seed(env.services.db, batch, lines=[NewLine(amount=5_000, description="Fee")])
            with env.services.db.write() as session:
                session.execute(text("UPDATE batches SET data_version = data_version + 1"))
        return plan(data, config)

    monkeypatch.setattr(engine, "plan_matches", changing)
    run_matching(env, batch)
    assert calls == [1, 2]
    with env.services.db.read() as session:
        run = session.scalars(select(MatchingRun)).one()
        version = session.scalar(text("SELECT data_version FROM batches"))
    assert (run.status, run.data_version) == ("SUCCEEDED", version)
    assert len(matches(env.viewer, batch)) == 1


def test_data_that_keeps_changing_fails_the_run_cleanly(
    env: Env, batch: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(env.services.db, batch, [NewInvoice()], [NewLine(reference="INV-1001")])
    plan = engine.plan_matches

    def changing(data: Any, config: Any) -> Any:
        with env.services.db.write() as session:
            session.execute(text("UPDATE batches SET data_version = data_version + 1"))
        return plan(data, config)

    monkeypatch.setattr(engine, "plan_matches", changing)
    job = run_matching(env, batch)
    assert job["status"] == "FAILED"
    assert "kept changing" in job["last_error"]
    assert matches(env.viewer, batch) == []
    assert summary(env.viewer, batch)["matching"]["last_run"]["status"] == "FAILED"
    assert batch_status(env.viewer, batch) == "OPEN"


def test_a_crash_during_matching_runs_it_again(env: Env, batch: int) -> None:
    seed(env.services.db, batch, [NewInvoice()], [NewLine(reference="INV-1001")])
    assert env.reviewer.post(f"/batches/{batch}/matching-runs").status_code == 202
    assert env.services.queue.claim() is not None  # The process dies here.
    env.services.queue.recover()
    assert env.run_jobs() == 1
    assert len(matches(env.viewer, batch)) == 1
    assert summary(env.viewer, batch)["matching"]["last_run"]["status"] == "SUCCEEDED"
    assert batch_status(env.viewer, batch) == "READY_FOR_REVIEW"


def test_a_run_that_kills_the_process_fails_after_three_tries(env: Env, batch: int) -> None:
    seed(env.services.db, batch, [NewInvoice()], [NewLine(reference="INV-1001")])
    assert env.reviewer.post(f"/batches/{batch}/matching-runs").status_code == 202
    for _ in range(3):
        assert env.services.queue.claim() is not None
        env.services.queue.recover()
    assert env.run_jobs() == 0
    assert matches(env.viewer, batch) == []
    assert summary(env.viewer, batch)["matching"]["last_run"]["status"] == "FAILED"
    assert env.reviewer.post(f"/batches/{batch}/matching-runs").status_code == 202


# --- The model ---


def test_the_model_reads_unclear_descriptions_and_explains(make_env: MakeEnv) -> None:
    assistant = FakeAssistant()
    env = make_env(assistant=assistant)
    batch = new_batch(env.reviewer)
    seed(
        env.services.db,
        batch,
        [NewInvoice(), NewInvoice(number="INV-1002")],
        [NewLine(), NewLine(amount=7_000, description="POS 88213 KL")],
    )
    with env.services.db.read() as session:
        unclear = session.scalar(
            text("SELECT id FROM bank_transactions WHERE description = 'POS 88213 KL'")
        )
    assistant.hints = {unclear: AiHint(counterparty="Kedai Lima", references=("88213",))}
    run_matching(env, batch)
    assert assistant.read, "the unclear line was asked about"
    rows = env.viewer.get(f"/batches/{batch}/transactions").json()["items"]
    shown = {row["description"]: row["ai_hint"] for row in rows}
    # Shown to the reviewer, so that what helped to find a candidate is visible.
    assert shown["POS 88213 KL"] == {"counterparty": "Kedai Lima", "references": ["88213"]}
    assert all(hint is None for name, hint in shown.items() if name != "POS 88213 KL")
    with env.services.db.read() as session:
        hints = session.scalars(text("SELECT ai_hints_json FROM bank_transactions")).all()
    assert any(hint and '"model_name": "fake:1b"' in hint for hint in hints)
    explained = [match for match in matches(env.viewer, batch) if match["ai_rationale"]]
    assert explained, "two equal invoices for one payment are explained"
    entry = next(
        item for item in audit_entries(env.services.db) if item.action == "MATCH_EXPLAINED"
    )
    assert entry.actor_type == "AI"
    assert summary(env.viewer, batch)["matching"]["last_run"]["stats"]["ai_available"] is True


def test_matching_works_while_the_model_is_down(make_env: MakeEnv) -> None:
    assistant = FakeAssistant()
    assistant.down = True
    env = make_env(assistant=assistant)
    batch = new_batch(env.reviewer)
    seed(
        env.services.db,
        batch,
        [NewInvoice()],
        [NewLine(reference="INV-1001"), NewLine(amount=7_000, description="POS 88213 KL")],
    )
    job = run_matching(env, batch)
    assert job["status"] == "SUCCEEDED"
    assert matches(env.viewer, batch)[0]["status"] == "AUTO_MATCHED"
    assert summary(env.viewer, batch)["matching"]["last_run"]["stats"]["ai_available"] is False


# --- Size ---


def test_two_hundred_invoices_and_two_thousand_payments(env: Env, batch: int) -> None:
    invoices = [
        NewInvoice(
            number=f"INV-{number:05d}", total=10_000 + number * 37, supplier=f"Supplier {number}"
        )
        for number in range(200)
    ]
    lines = [
        NewLine(
            amount=10_000 + number * 37, description="IBG TRANSFER", reference=f"INV-{number:05d}"
        )
        for number in range(200)
    ] + [
        NewLine(amount=50_000 + number, description=f"TRANSFER {number}", day="2026-01-20")
        for number in range(1_800)
    ]
    seed(env.services.db, batch, invoices, lines)
    started = time.perf_counter()
    job = run_matching(env, batch)
    took = time.perf_counter() - started
    assert job["status"] == "SUCCEEDED"
    assert took < 60, f"matching took {took:.1f} s"
    started = time.perf_counter()
    report = summary(env.viewer, batch)
    page = matches(env.viewer, batch)
    listed(env.viewer, f"/batches/{batch}/transactions")
    reads = time.perf_counter() - started
    assert report["matches"]["auto_matched"] == 200
    assert len(page) == 200
    assert reads < 5, f"reading took {reads:.1f} s"
    started = time.perf_counter()
    run_matching(env, batch)
    print(
        f"first run {took:.2f} s, reads {reads:.2f} s, second run "
        f"{time.perf_counter() - started:.2f} s"
    )
    assert summary(env.viewer, batch)["matching"]["last_run"]["stats"]["kept"] == 200
