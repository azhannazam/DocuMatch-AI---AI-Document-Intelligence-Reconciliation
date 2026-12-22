"""What reviewers do with matches: approve, reject, unmatch, match by hand."""

import json
import threading
from typing import Any

import pytest
from sqlalchemy import select, text

from app.models import ExceptionRecord, MatchGroup
from conftest import Env
from support import (
    NewInvoice,
    NewLine,
    assert_error,
    audit_entries,
    listed,
    matches,
    new_batch,
    run_matching,
    seed,
    summary,
)


@pytest.fixture
def batch(env: Env) -> int:
    return new_batch(env.reviewer)


def status_of(env: Env, batch: int, kind: str, number: int) -> str:
    rows = listed(env.viewer, f"/batches/{batch}/{kind}")
    return str(next(row for row in rows if row["id"] == number)["reconciliation_status"])


def suggested(env: Env, batch: int) -> dict[str, Any]:
    [match] = matches(env.viewer, batch, status="SUGGESTED")
    return match


def manual(env: Env, batch: int, **body: Any) -> Any:
    return env.reviewer.post(f"/batches/{batch}/matches", json=body)


def unmatch(env: Env, match: dict[str, Any], status: str | None = None) -> Any:
    """Sends the status the reviewer saw, as the page does."""
    seen = status or match["status"]
    return env.reviewer.delete(f"/matches/{match['id']}", params={"status": seen})


def open_exceptions(env: Env, batch: int, rule: str) -> list[dict[str, Any]]:
    return [
        row
        for row in listed(env.viewer, f"/batches/{batch}/exceptions")
        if row["rule_code"] == rule
    ]


# --- Approving and rejecting ---


def test_approving_a_suggestion(env: Env, batch: int) -> None:
    seeded = seed(env.services.db, batch, [NewInvoice()], [NewLine()])
    run_matching(env, batch)
    match = suggested(env, batch)
    assert status_of(env, batch, "invoices", seeded.invoices[0]) == "SUGGESTED"
    response = env.reviewer.post(f"/matches/{match['id']}/approve", json={"note": "Checked"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["status"], body["decision_note"]) == ("APPROVED", "Checked")
    assert body["decided_by"]["display_name"] == "Reviewer User"
    assert status_of(env, batch, "invoices", seeded.invoices[0]) == "RECONCILED"
    entry = audit_entries(env.services.db)
    approved = next(item for item in entry if item.action == "MATCH_APPROVED")
    assert (approved.actor_type, approved.actor_user_id) == ("USER", 2)
    assert json.loads(approved.before_json or "{}")["status"] == "SUGGESTED"
    assert json.loads(approved.after_json or "{}")["status"] == "APPROVED"
    again = env.reviewer.post(f"/matches/{match['id']}/approve")
    assert_error(again, 409, "INVALID_STATE_TRANSITION")


def test_a_failed_gate_needs_a_justification(env: Env, batch: int) -> None:
    seed(env.services.db, batch, [NewInvoice()], [NewLine(amount=99_000, reference="INV-1001")])
    run_matching(env, batch)
    match = suggested(env, batch)
    assert not match["all_gates_passed"]
    assert match["difference_minor"] == -1_000
    error = assert_error(
        env.reviewer.post(f"/matches/{match['id']}/approve"),
        422,
        "RULE_VIOLATION_REQUIRES_JUSTIFICATION",
    )
    assert [item["field"] for item in error["details"]] == ["AMOUNT_EQUAL"]
    [mismatch] = open_exceptions(env, batch, "AMT-1")
    assert mismatch["status"] == "OPEN"

    note = "The supplier gave a 10.00 discount for early payment."
    response = env.reviewer.post(f"/matches/{match['id']}/approve", json={"note": note})
    assert response.status_code == 200, response.text
    [mismatch] = open_exceptions(env, batch, "AMT-1")
    assert (mismatch["status"], mismatch["resolution_note"]) == ("APPROVED", note)
    assert mismatch["resolved_by"]["display_name"] == "Reviewer User"


def test_rejecting_needs_a_note_and_keeps_the_pair_away(env: Env, batch: int) -> None:
    seed(env.services.db, batch, [NewInvoice()], [NewLine()])
    run_matching(env, batch)
    match = suggested(env, batch)
    for body in (None, {}, {"note": "   "}):
        response = env.reviewer.post(f"/matches/{match['id']}/reject", json=body)
        assert_error(response, 400, "VALIDATION_ERROR")
    response = env.reviewer.post(f"/matches/{match['id']}/reject", json={"note": "Not ours"})
    assert response.json()["status"] == "REJECTED"
    run_matching(env, batch)
    assert matches(env.viewer, batch, status="SUGGESTED") == []
    assert [item["status"] for item in matches(env.viewer, batch)] == ["REJECTED"]


def test_unmatching(env: Env, batch: int) -> None:
    seed(
        env.services.db,
        batch,
        [NewInvoice(), NewInvoice(number="INV-2002", total=5_000, supplier="Contoso")],
        [NewLine(reference="INV-1001"), NewLine(amount=5_000, description="CONTOSO")],
    )
    run_matching(env, batch)
    automatic = matches(env.viewer, batch, status="AUTO_MATCHED")[0]
    suggestion = suggested(env, batch)
    assert_error(unmatch(env, suggestion), 409, "INVALID_STATE_TRANSITION")

    assert unmatch(env, automatic).status_code == 204
    assert env.viewer.get(f"/matches/{automatic['id']}").json()["status"] == "REJECTED"
    # A second reviewer, or a repeated request, who saw the automatic match is refused:
    # it would otherwise take the rejection back and let matching pair them again.
    error = assert_error(unmatch(env, automatic), 409, "INVALID_STATE_TRANSITION")
    assert "changed this match meanwhile" in error["message"]
    assert env.viewer.get(f"/matches/{automatic['id']}").json()["status"] == "REJECTED"
    rejected = env.viewer.get(f"/matches/{automatic['id']}").json()
    assert unmatch(env, rejected).status_code == 204
    assert_error(env.viewer.get(f"/matches/{automatic['id']}"), 404, "NOT_FOUND")
    run_matching(env, batch)
    assert matches(env.viewer, batch, status="AUTO_MATCHED"), "the rejection was taken back"

    approved = suggested(env, batch)
    env.reviewer.post(f"/matches/{approved['id']}/approve")
    # A page that still shows the suggestion cannot unmatch the approved match.
    assert_error(unmatch(env, approved), 409, "INVALID_STATE_TRANSITION")
    assert unmatch(env, approved, "APPROVED").status_code == 204
    assert_error(env.viewer.get(f"/matches/{approved['id']}"), 404, "NOT_FOUND")
    removed = [item for item in audit_entries(env.services.db) if item.action == "MATCH_REMOVED"]
    assert removed[-1].actor_user_id == 2
    run_matching(env, batch)
    assert len(matches(env.viewer, batch, status="SUGGESTED")) == 1, "it can be proposed again"


def test_a_stale_page_cannot_approve_a_match_that_was_replaced(env: Env, batch: int) -> None:
    seeded = seed(env.services.db, batch, [NewInvoice()], [NewLine()])
    run_matching(env, batch)
    old = suggested(env, batch)
    env.reviewer.delete(f"/documents/{seeded.statement}")
    seed(env.services.db, batch, lines=[NewLine()])
    run_matching(env, batch)
    new = suggested(env, batch)
    assert new["id"] != old["id"], "ids are never used again"
    assert_error(env.reviewer.post(f"/matches/{old['id']}/approve"), 404, "NOT_FOUND")


# --- Competing for one payment ---


def two_suggestions_for_one_payment(env: Env, batch: int) -> list[int]:
    seeded = seed(
        env.services.db,
        batch,
        [NewInvoice(), NewInvoice(number="INV-1002")],
        [NewLine()],
    )
    run_matching(env, batch)
    found = matches(env.viewer, batch, status="SUGGESTED")
    if len(found) == 2:
        return [match["id"] for match in found]
    # The engine proposes one of them; a second, equal suggestion is what another run made.
    line, invoice = seeded.lines[0], seeded.invoices[1]
    with env.services.db.write() as session:
        session.execute(
            text(
                "INSERT INTO match_groups (batch_id, match_type, origin, status, rule_checks_json,"
                " all_gates_passed, pair_key, created_at) VALUES (:batch, 'ONE_TO_ONE', 'ENGINE',"
                " 'SUGGESTED', '[]', 0, :key, 'now')"
            ),
            {"batch": batch, "key": f"BT:{line}|INV:{invoice}"},
        )
        group = session.scalar(text("SELECT max(id) FROM match_groups"))
        session.execute(
            text(
                "INSERT INTO match_group_items (match_group_id, invoice_id, allocated_minor)"
                " VALUES (:group, :invoice, 100000);"
            ),
            {"group": group, "invoice": invoice},
        )
        session.execute(
            text(
                "INSERT INTO match_group_items (match_group_id, bank_transaction_id,"
                " allocated_minor) VALUES (:group, :line, 100000)"
            ),
            {"group": group, "line": line},
        )
    return [found[0]["id"], int(group)]


def test_two_reviewers_approving_suggestions_for_the_same_payment(env: Env, batch: int) -> None:
    first, second = two_suggestions_for_one_payment(env, batch)
    note = {"note": "Checked against the remittance advice"}
    results: dict[int, int] = {}

    def approve(client: Any, number: int) -> None:
        results[number] = client.post(f"/matches/{number}/approve", json=note).status_code

    threads = [
        threading.Thread(target=approve, args=(env.reviewer, first)),
        threading.Thread(target=approve, args=(env.admin, second)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results.values()) in ([200, 404], [200, 409]), results
    with env.services.db.read() as session:
        statuses = list(session.scalars(select(MatchGroup.status)))
        allocated = session.scalar(text("SELECT allocated_minor FROM bank_transactions"))
    assert statuses.count("APPROVED") == 1
    assert allocated == 100_000


def test_approving_more_than_is_left_is_refused(env: Env, batch: int) -> None:
    first, second = two_suggestions_for_one_payment(env, batch)
    note = {"note": "Checked"}
    assert env.reviewer.post(f"/matches/{first}/approve", json=note).status_code == 200
    response = env.reviewer.post(f"/matches/{second}/approve", json=note)
    assert response.status_code in (404, 409), response.text
    if response.status_code == 409:
        assert_error(response, 409, "OVER_ALLOCATION")


# --- Matching by hand ---


def test_matching_by_hand(env: Env, batch: int) -> None:
    seeded = seed(
        env.services.db,
        batch,
        [NewInvoice(), NewInvoice(number="INV-2002", total=50_000)],
        [NewLine(amount=150_000, description="TRF NORTHWIND SUPPLIES INV-1001 INV-2002")],
    )
    response = manual(env, batch, invoice_ids=seeded.invoices, bank_transaction_ids=seeded.lines)
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["status"], body["origin"], body["match_type"]) == (
        "APPROVED",
        "MANUAL",
        "ONE_TO_MANY",
    )
    assert [item["allocated_here_minor"] for item in body["invoices"]] == [100_000, 50_000]
    assert body["transactions"][0]["allocated_here_minor"] == 150_000
    for number in seeded.invoices:
        assert status_of(env, batch, "invoices", number) == "RECONCILED"
    assert status_of(env, batch, "transactions", seeded.lines[0]) == "RECONCILED"
    assert summary(env.viewer, batch)["matches"]["approved"] == 1
    created = next(
        item for item in audit_entries(env.services.db) if item.action == "MATCH_CREATED"
    )
    assert (created.actor_type, created.actor_user_id) == ("USER", 2)


def test_partial_payments_add_up(env: Env, batch: int) -> None:
    seeded = seed(
        env.services.db,
        batch,
        [NewInvoice()],
        [NewLine(amount=40_000), NewLine(amount=60_000, day="2026-01-12")],
    )
    invoice = seeded.invoices[0]
    note = "Paid in two parts as agreed."
    first = manual(
        env,
        batch,
        invoice_ids=[invoice],
        bank_transaction_ids=[seeded.lines[0]],
        justification=note,
    )
    assert first.status_code == 201, first.text
    assert status_of(env, batch, "invoices", invoice) == "PARTIALLY_MATCHED"
    row = next(item for item in listed(env.viewer, f"/batches/{batch}/invoices"))
    assert (row["allocated_minor"], row["outstanding_minor"]) == (40_000, 60_000)
    second = manual(env, batch, invoice_ids=[invoice], bank_transaction_ids=[seeded.lines[1]])
    assert second.status_code == 201, second.text
    assert status_of(env, batch, "invoices", invoice) == "RECONCILED"


def test_one_pair_is_matched_once(env: Env, batch: int) -> None:
    seeded = seed(env.services.db, batch, [NewInvoice()], [NewLine(amount=250_00)])
    pair = {"invoice_ids": seeded.invoices, "bank_transaction_ids": seeded.lines}
    twice = [
        {
            "invoice_id": seeded.invoices[0],
            "bank_transaction_id": seeded.lines[0],
            "amount_minor": 100,
        }
    ] * 2
    error = assert_error(
        manual(env, batch, **pair, allocations=twice, justification="Part"), 400, "VALIDATION_ERROR"
    )
    assert "one amount only" in error["message"]

    once = [twice[0] | {"amount_minor": 100_00}]
    assert manual(env, batch, **pair, allocations=once, justification="Part").status_code == 201
    again = manual(env, batch, **pair, allocations=once, justification="Part")
    error = assert_error(again, 409, "INVALID_STATE_TRANSITION")
    assert "already matched together" in error["message"]
    assert len(matches(env.viewer, batch, status="APPROVED")) == 1


def test_justification_is_needed_when_a_gate_fails(env: Env, batch: int) -> None:
    seeded = seed(env.services.db, batch, [NewInvoice()], [NewLine(amount=90_000)])
    body = {"invoice_ids": seeded.invoices, "bank_transaction_ids": seeded.lines}
    error = assert_error(manual(env, batch, **body), 422, "RULE_VIOLATION_REQUIRES_JUSTIFICATION")
    assert "AMOUNT_EQUAL" in [item["field"] for item in error["details"]]
    assert matches(env.viewer, batch) == []
    response = manual(env, batch, **body, justification="Short payment, rest written off.")
    assert response.status_code == 201, response.text
    assert response.json()["decision_note"] == "Short payment, rest written off."


def test_over_allocation_is_refused(env: Env, batch: int) -> None:
    seeded = seed(
        env.services.db,
        batch,
        [NewInvoice(), NewInvoice(number="INV-2002")],
        [NewLine()],
    )
    one, two = seeded.invoices
    line = seeded.lines[0]
    assert manual(env, batch, invoice_ids=[one], bank_transaction_ids=[line]).status_code == 201
    response = manual(env, batch, invoice_ids=[two], bank_transaction_ids=[line], justification="x")
    assert_error(response, 409, "OVER_ALLOCATION")
    allocations = [{"invoice_id": two, "bank_transaction_id": line, "amount_minor": 1}]
    response = manual(
        env,
        batch,
        invoice_ids=[two],
        bank_transaction_ids=[line],
        allocations=allocations,
        justification="x",
    )
    assert_error(response, 409, "OVER_ALLOCATION")
    with pytest.raises(Exception), env.services.db.write() as session:  # noqa: B017
        session.execute(text("UPDATE bank_transactions SET allocated_minor = amount_minor + 1"))


def test_manual_matches_that_are_refused(env: Env, batch: int) -> None:
    other = new_batch(env.reviewer, name="Other")
    seeded = seed(
        env.services.db,
        batch,
        [NewInvoice(), NewInvoice(number="INV-2002"), NewInvoice(number="X", total=None)],
        [
            NewLine(),
            NewLine(day="2026-01-11"),
            NewLine(direction="CREDIT"),
            NewLine(currency="USD"),
        ],
    )
    elsewhere = seed(env.services.db, other, [NewInvoice()], [NewLine()])
    one, two, no_total = seeded.invoices
    debit, debit2, credit, foreign = seeded.lines
    cases = [
        {"invoice_ids": [one, two], "bank_transaction_ids": [debit, debit2]},
        {"invoice_ids": [one], "bank_transaction_ids": [credit]},
        {"invoice_ids": [one], "bank_transaction_ids": [foreign]},
        {"invoice_ids": [no_total], "bank_transaction_ids": [debit]},
        {"invoice_ids": elsewhere.invoices, "bank_transaction_ids": [debit]},
        {"invoice_ids": [one], "bank_transaction_ids": [debit], "receipt_ids": [99]},
        {"invoice_ids": [], "bank_transaction_ids": [debit]},
        {
            "invoice_ids": [one],
            "bank_transaction_ids": [debit],
            "allocations": [{"invoice_id": two, "bank_transaction_id": debit, "amount_minor": 5}],
        },
    ]
    for body in cases:
        assert_error(manual(env, batch, **body), 400, "VALIDATION_ERROR")
    with env.services.db.write() as session:
        session.execute(
            text("UPDATE bank_transactions SET cross_source_twin_id = :twin WHERE id = :id"),
            {"twin": debit, "id": debit2},
        )
    twin = manual(env, batch, invoice_ids=[two], bank_transaction_ids=[debit2])
    assert "other source" in assert_error(twin, 400, "VALIDATION_ERROR")["message"]
    assert matches(env.viewer, batch) == []


def test_a_manual_match_replaces_a_rejection_and_competing_suggestions(
    env: Env, batch: int
) -> None:
    seeded = seed(env.services.db, batch, [NewInvoice()], [NewLine()])
    run_matching(env, batch)
    match = suggested(env, batch)
    env.reviewer.post(f"/matches/{match['id']}/reject", json={"note": "Not sure"})
    response = manual(env, batch, invoice_ids=seeded.invoices, bank_transaction_ids=seeded.lines)
    assert response.status_code == 201, response.text
    assert [item["status"] for item in matches(env.viewer, batch)] == ["APPROVED"]


# --- Reading ---


def test_candidates_and_detail(env: Env, batch: int) -> None:
    seeded = seed(
        env.services.db,
        batch,
        [NewInvoice()],
        [NewLine(), NewLine(amount=100_000, day="2026-01-12", description="TRF NORTHWIND")],
    )
    run_matching(env, batch)
    invoice = seeded.invoices[0]
    candidates = env.viewer.get(f"/batches/{batch}/candidates", params={"invoice_id": invoice})
    assert candidates.status_code == 200, candidates.text
    found = candidates.json()
    assert {item["transaction"]["id"] for item in found} == set(seeded.lines)
    assert all(item["remaining_minor"] == 100_000 for item in found)
    first = matches(env.viewer, batch)[0]
    detail = env.viewer.get(f"/matches/{first['id']}").json()
    assert detail["candidates"], "other payments for its invoice"
    unknown = env.viewer.get(f"/batches/{batch}/candidates", params={"invoice_id": 999})
    assert_error(unknown, 404, "NOT_FOUND")


def test_list_filters_and_order(env: Env, batch: int) -> None:
    seed(
        env.services.db,
        batch,
        [
            NewInvoice(),
            NewInvoice(number="INV-2002", total=20_000, supplier="Contoso"),
            NewInvoice(number="INV-3003", total=30_000, supplier="Fabrikam"),
        ],
        [
            NewLine(reference="INV-1001", day="2026-01-07"),
            NewLine(amount=20_000, description="CONTOSO", day="2026-01-09"),
            NewLine(amount=29_000, description="FABRIKAM INV-3003", day="2026-01-08"),
        ],
    )
    run_matching(env, batch)
    every = matches(env.viewer, batch)
    days = [match["transactions"][0]["txn_date"] for match in every]
    assert days == sorted(days, reverse=True), "newest payment first"
    doubtful = matches(env.viewer, batch, status="SUGGESTED")
    scores = [match["score"] for match in doubtful]
    assert scores == sorted(scores), "lowest score first"
    assert [m["invoices"][0]["supplier_name"] for m in matches(env.viewer, batch, q="contoso")] == [
        "Contoso"
    ]
    assert len(matches(env.viewer, batch, amount_min="200.00", amount_max="200.00")) == 1
    assert len(matches(env.viewer, batch, date_from="2026-01-08", date_to="2026-01-08")) == 1
    assert len(matches(env.viewer, batch, score_min=100)) == len(
        matches(env.viewer, batch, status="AUTO_MATCHED")
    )
    bad = env.viewer.get(f"/batches/{batch}/matches", params={"amount_min": "12,50"})
    assert_error(bad, 400, "VALIDATION_ERROR")


def test_amount_mismatch_exception_of_an_unmatched_group_goes(env: Env, batch: int) -> None:
    seed(env.services.db, batch, [NewInvoice()], [NewLine(amount=99_000, reference="INV-1001")])
    run_matching(env, batch)
    match = suggested(env, batch)
    env.reviewer.post(f"/matches/{match['id']}/approve", json={"note": "Discount"})
    unmatch(env, match, "APPROVED")
    with env.services.db.read() as session:
        records = list(
            session.scalars(select(ExceptionRecord).where(ExceptionRecord.rule_code == "AMT-1"))
        )
    assert [record.status for record in records] == ["RESOLVED"]
