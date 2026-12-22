"""How matches, statuses and exceptions follow changes to the data, and the batch's figures."""

import json
from typing import Any

import pytest
from sqlalchemy import text

from app.services.events import Change
from app.services.statuses import Allocation, derive_status
from conftest import Env
from support import (
    CLEAR_CSV,
    NewInvoice,
    NewLine,
    assert_error,
    audit_entries,
    detail,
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


def uploaded_invoice(env: Env, batch: int) -> int:
    """INV-2026/0042 of Northwind for 1080.00, paid by a seeded statement line."""
    upload(env.reviewer, batch, ("inv.pdf", pdf()), doc_type="INVOICE")
    env.run_jobs()
    seed(env.services.db, batch, lines=[NewLine(amount=108_000, reference="INV-2026/0042")])
    run_matching(env, batch)
    return 1


def correct(env: Env, document: int, **values: str) -> Any:
    fields = [{"name": name, "value": value} for name, value in values.items()]
    version = detail(env.viewer, document)["version"]
    return env.reviewer.patch(
        f"/documents/{document}/fields", json={"version": version, "fields": fields}
    )


# --- Status table, specification 9.6.7 ---


@pytest.mark.parametrize(
    ("allocation", "require_approval", "expected"),
    [
        (None, False, "UNMATCHED"),
        (Allocation(has_suggested=True), False, "SUGGESTED"),
        (Allocation(approved=40, has_approved=True), False, "PARTIALLY_MATCHED"),
        (Allocation(approved=99, has_approved=True), False, "PARTIALLY_MATCHED"),
        (Allocation(approved=100, has_approved=True), False, "RECONCILED"),
        (Allocation(automatic=100, has_automatic=True), False, "RECONCILED"),
        (Allocation(automatic=100, has_automatic=True), True, "SUGGESTED"),
        (Allocation(approved=100, has_approved=True), True, "RECONCILED"),
        (
            Allocation(automatic=40, has_automatic=True, has_suggested=True),
            True,
            "PARTIALLY_MATCHED",
        ),
    ],
)
def test_status_table(allocation: Allocation | None, require_approval: bool, expected: str) -> None:
    status = derive_status(100, allocation, tolerance=0, require_approval=require_approval)
    assert status == expected


def test_tolerance_and_unknown_totals() -> None:
    almost = Allocation(approved=99, has_approved=True)
    assert derive_status(100, almost, tolerance=1, require_approval=False) == "RECONCILED"
    assert derive_status(None, almost, tolerance=1, require_approval=False) == "PARTIALLY_MATCHED"


def test_a_twin_has_the_status_of_its_counterpart(env: Env, batch: int) -> None:
    statement = seed(env.services.db, batch, [NewInvoice()], [NewLine(reference="INV-1001")])
    listing = seed(
        env.services.db,
        batch,
        lines=[NewLine(reference="INV-1001")],
        source="TRANSACTION_LISTING",
    )
    run_matching(env, batch)
    lines = listed(env.viewer, f"/batches/{batch}/transactions", include_twins=True)
    by_id = {line["id"]: line for line in lines}
    twin = by_id[listing.lines[0]]
    assert twin["twin_of"] == statement.lines[0]
    assert twin["reconciliation_status"] == by_id[statement.lines[0]]["reconciliation_status"]
    assert twin["allocated_minor"] == 0
    assert [line["id"] for line in listed(env.viewer, f"/batches/{batch}/transactions")] == [
        statement.lines[0]
    ], "twins are left out by default"
    report = summary(env.viewer, batch)["transactions"]
    assert (report["total"], report["twins"], report["debits"]) == (2, 1, 1)
    assert (report["only_in_statement"], report["only_in_listing"]) == (0, 0)

    # The link has no ON DELETE: deleting either document must still work.
    assert env.reviewer.delete(f"/documents/{statement.statement}").status_code == 204
    remaining = listed(env.viewer, f"/batches/{batch}/transactions", include_twins=True)
    assert [line["twin_of"] for line in remaining] == [None]


# --- Changing matched documents ---


def test_correcting_a_matched_value_removes_the_system_match(env: Env, batch: int) -> None:
    document = uploaded_invoice(env, batch)
    assert [match["status"] for match in matches(env.viewer, batch)] == ["AUTO_MATCHED"]
    response = correct(env, document, total="1090.00")
    assert response.status_code == 200, response.text
    assert matches(env.viewer, batch) == []
    assert (
        listed(env.viewer, f"/batches/{batch}/invoices")[0]["reconciliation_status"] == "UNMATCHED"
    )
    removed = [item for item in audit_entries(env.services.db) if item.action == "MATCH_REMOVED"]
    assert removed[-1].actor_user_id == 2
    assert summary(env.viewer, batch)["matching"]["is_stale"] is True


def test_an_approved_match_protects_its_documents(env: Env, batch: int) -> None:
    document = uploaded_invoice(env, batch)
    match = matches(env.viewer, batch)[0]
    env.reviewer.post(f"/matches/{match['id']}/approve")
    for name, value in (("total", "1090.00"), ("due_date", "2026-02-01"), ("tax", "81.00")):
        error = assert_error(
            correct(env, document, **{name: value}), 409, "INVALID_STATE_TRANSITION"
        )
        assert "Unmatch it first" in error["message"]
    version = detail(env.viewer, document)["version"]
    for response in (
        env.reviewer.post(f"/documents/{document}/reprocess", json={"version": version}),
        env.reviewer.delete(f"/documents/{document}"),
        env.reviewer.patch(
            f"/documents/{document}", json={"version": version, "doc_type": "RECEIPT"}
        ),
    ):
        assert_error(response, 409, "INVALID_STATE_TRANSITION")
    assert correct(env, document, po_number="PO-9").status_code == 200, "does not matter"
    assert matches(env.viewer, batch)[0]["status"] == "APPROVED"

    env.reviewer.delete(f"/matches/{match['id']}", params={"status": "APPROVED"})
    assert correct(env, document, total="1090.00").status_code == 200


def test_transactions_of_an_approved_match_are_protected(env: Env, batch: int) -> None:
    upload(env.reviewer, batch, ("bank.csv", CLEAR_CSV), doc_type="BANK_STATEMENT")
    env.run_jobs()
    statement = detail(env.viewer, 1)
    lines = listed(env.viewer, f"/batches/{batch}/transactions")
    paid = next(line for line in lines if line["description"] == "Northwind INV-1")
    other = next(line for line in lines if line["description"] == "Bank fee")
    invoice = seed(env.services.db, batch, [NewInvoice(number="INV-1", total=10_000)]).invoices[0]
    created = env.reviewer.post(
        f"/batches/{batch}/matches",
        json={"invoice_ids": [invoice], "bank_transaction_ids": [paid["id"]]},
    )
    assert created.status_code == 201, created.text
    with env.services.db.write() as session:
        session.execute(text("UPDATE bank_transactions SET ai_hints_json = '{}'"))

    def change(line: int, **values: str) -> Any:
        version = detail(env.viewer, 1)["version"]
        return env.reviewer.patch(
            "/documents/1/fields",
            json={"version": version, "transactions": [{"id": line} | values]},
        )

    assert_error(change(paid["id"], value_date="2026-01-06"), 409, "INVALID_STATE_TRANSITION")
    # A lower amount than the match holds is refused the same way, not with a database error.
    assert_error(change(paid["id"], amount="60.00"), 409, "INVALID_STATE_TRANSITION")
    response = change(other["id"], description="Bank charges")
    assert response.status_code == 200, response.text
    with env.services.db.read() as session:
        hints = dict(
            session.execute(text("SELECT id, ai_hints_json FROM bank_transactions")).tuples().all()
        )
    assert hints[other["id"]] is None, "the model read another text"
    assert hints[paid["id"]] == "{}"
    assert statement["status"] == "EXTRACTED"


def test_lowering_the_amount_of_an_automatically_matched_line(env: Env, batch: int) -> None:
    seeded = seed(env.services.db, batch, [NewInvoice()], [NewLine(reference="INV-1001")])
    run_matching(env, batch)
    assert [match["status"] for match in matches(env.viewer, batch)] == ["AUTO_MATCHED"]
    paid = listed(env.viewer, f"/batches/{batch}/transactions")[0]
    assert paid["allocated_minor"] == 100_000

    statement = seeded.statement
    version = detail(env.viewer, statement)["version"]
    response = env.reviewer.patch(
        f"/documents/{statement}/fields",
        json={"version": version, "transactions": [{"id": paid["id"], "amount": "600.00"}]},
    )
    assert response.status_code == 200, response.text
    assert matches(env.viewer, batch) == []
    line = next(
        line
        for line in listed(env.viewer, f"/batches/{batch}/transactions")
        if line["id"] == paid["id"]
    )
    assert (line["amount_minor"], line["allocated_minor"]) == (60_000, 0)
    assert line["reconciliation_status"] == "UNMATCHED"
    removed = [item for item in audit_entries(env.services.db) if item.action == "MATCH_REMOVED"]
    assert len(removed) == 1


def test_processing_again_forgets_matches_rejections_and_exceptions(env: Env, batch: int) -> None:
    document = uploaded_invoice(env, batch)
    match = matches(env.viewer, batch)[0]
    env.reviewer.delete(f"/matches/{match['id']}", params={"status": "AUTO_MATCHED"})
    assert [item["status"] for item in matches(env.viewer, batch)] == ["REJECTED"]
    version = detail(env.viewer, document)["version"]
    response = env.reviewer.post(f"/documents/{document}/reprocess", json={"version": version})
    assert response.status_code == 200, response.text
    assert matches(env.viewer, batch) == []
    with env.services.db.read() as session:
        subjects = session.execute(
            text("SELECT entity_type FROM exceptions WHERE entity_type = 'INVOICE'")
        ).all()
    assert subjects == []
    env.run_jobs()
    run_matching(env, batch)
    assert [item["status"] for item in matches(env.viewer, batch)] == ["AUTO_MATCHED"]


# --- Settings ---


def test_settings(env: Env, batch: int) -> None:
    current = env.admin.get("/settings").json()
    assert len(current) == 12
    assert current["suspicious_rules"] == [f"SUS-{number}" for number in range(1, 8)]
    for bad in (
        {"auto_match_min_score": 40},
        {"auto_match_min_score": "90"},
        {"review_confidence_threshold": 1.5},
        {"suspicious_rules": ["SUS-9"]},
        {"suspicious_rules": ["SUS-1", "SUS-1"]},
        {"amount_tolerance_minor": None},
        {"unknown": 1},
    ):
        assert_error(env.admin.put("/settings", json=bad), 400, "VALIDATION_ERROR")
    assert env.admin.get("/settings").json() == current

    seed(env.services.db, batch, [NewInvoice()], [NewLine(reference="INV-1001")])
    run_matching(env, batch)
    response = env.admin.put(
        "/settings", json={"require_approval_for_auto_matches": True, "suspicious_rules": ["SUS-2"]}
    )
    assert response.status_code == 200, response.text
    assert response.json()["require_approval_for_auto_matches"] is True
    entry = [item for item in audit_entries(env.services.db) if item.action == "SETTINGS_CHANGED"][
        -1
    ]
    assert json.loads(entry.before_json or "{}") == {
        "require_approval_for_auto_matches": False,
        "suspicious_rules": current["suspicious_rules"],
    }
    assert entry.actor_user_id == 1
    assert (
        listed(env.viewer, f"/batches/{batch}/invoices")[0]["reconciliation_status"] == "SUGGESTED"
    )
    assert summary(env.viewer, batch)["matching"]["is_stale"] is True
    assert_error(env.reviewer.put("/settings", json={}), 403, "FORBIDDEN")


def test_the_review_threshold_reaches_the_extractor(env: Env, batch: int) -> None:
    env.admin.put("/settings", json={"review_confidence_threshold": 0.9})
    upload(env.reviewer, batch, ("inv.pdf", pdf()), doc_type="INVOICE")
    env.run_jobs()
    assert env.extractor.thresholds == [0.9]


# --- Figures ---


def test_summary_agrees_with_the_lists(env: Env, batch: int) -> None:
    seed(
        env.services.db,
        batch,
        [
            NewInvoice(),
            NewInvoice(number="INV-2002", total=50_000),
            NewInvoice(number="INV-3003", total=70_000, supplier="Contoso"),
            NewInvoice(number="INV-4004", total=9_900, currency="USD"),
        ],
        [
            NewLine(reference="INV-1001"),
            NewLine(amount=50_000),
            NewLine(amount=30_000, description="CONTOSO"),
            NewLine(amount=5_000, direction="CREDIT", description="REFUND"),
        ],
    )
    run_matching(env, batch)
    report = summary(env.viewer, batch)
    url = f"/batches/{batch}"
    invoices = listed(env.viewer, f"{url}/invoices")
    assert report["invoices"]["total"] == len(invoices)
    for status, key in (
        ("RECONCILED", "reconciled"),
        ("SUGGESTED", "suggested"),
        ("PARTIALLY_MATCHED", "partially_matched"),
        ("UNMATCHED", "unmatched"),
    ):
        found = listed(env.viewer, f"{url}/invoices", reconciliation_status=status)
        assert report["invoices"][key] == len(found), status
    in_currency = [row for row in invoices if row["currency"] in (None, "MYR")]
    assert report["invoices"]["total_minor"] == sum(row["total_minor"] for row in in_currency)
    assert report["invoices"]["reconciled_minor"] == sum(
        row["total_minor"] for row in in_currency if row["reconciliation_status"] == "RECONCILED"
    )
    lines = listed(env.viewer, f"{url}/transactions", include_twins=True)
    assert report["transactions"]["total"] == len(lines)
    assert report["transactions"]["debits"] == len(
        listed(env.viewer, f"{url}/transactions", direction="DEBIT")
    )
    assert report["transactions"]["unmatched_debits"] == len(
        listed(
            env.viewer, f"{url}/transactions", direction="DEBIT", reconciliation_status="UNMATCHED"
        )
    )
    every = matches(env.viewer, batch)
    for status in ("auto_matched", "approved", "suggested", "rejected"):
        assert report["matches"][status] == sum(
            1 for match in every if match["status"] == status.upper()
        )
    assert report["documents"]["by_type"]["INVOICE"] == 4


def test_record_filters(env: Env, batch: int) -> None:
    seed(
        env.services.db,
        batch,
        [NewInvoice(), NewInvoice(number="INV-2002", total=50_000, day="2026-01-15")],
        [NewLine(reference="INV-1001"), NewLine(amount=7_000, description="TRF ACME BHD")],
    )
    run_matching(env, batch)
    url = f"/batches/{batch}/invoices"

    def numbers(**params: Any) -> list[str]:
        return [row["invoice_number"] for row in listed(env.viewer, url, **params)]

    assert numbers(reconciliation_status="RECONCILED") == ["INV-1001"]
    assert sorted(numbers(reconciliation_status=["RECONCILED", "UNMATCHED"])) == [
        "INV-1001",
        "INV-2002",
    ]
    assert numbers(amount_min="500.00", amount_max="999.99") == ["INV-2002"]
    assert numbers(date_from="2026-01-10") == ["INV-2002"]
    assert numbers(date_to="2026-01-10") == ["INV-1001"]
    for bad in (
        {"amount_min": "1,000"},
        {"date_from": "15/01/2026"},
        {"reconciliation_status": "X"},
    ):
        assert_error(env.viewer.get(url, params=bad), 400, "VALIDATION_ERROR")
    with env.services.db.write() as session:
        session.execute(
            text("UPDATE bank_transactions SET counterparty_name = 'Globex' WHERE id = 2")
        )
    lines = listed(env.viewer, f"/batches/{batch}/transactions", q="globex")
    assert [line["counterparty_name"] for line in lines] == ["Globex"]


# --- Announcements ---


def test_decisions_are_announced(env: Env, batch: int) -> None:
    seed(env.services.db, batch, [NewInvoice()], [NewLine()])
    run_matching(env, batch)
    published: list[Change] = []
    env.services.events.publish = published.append  # type: ignore[method-assign]
    match = matches(env.viewer, batch)[0]
    env.reviewer.post(f"/matches/{match['id']}/approve")
    assert published == [Change(batch)]
    env.reviewer.delete(f"/matches/{match['id']}", params={"status": "APPROVED"})
    exception = listed(env.viewer, f"/batches/{batch}/exceptions")[0]
    env.reviewer.post(f"/exceptions/{exception['id']}/approve", json={"note": "ok"})
    env.admin.put("/settings", json={"amount_tolerance_minor": 1})
    env.reviewer.post(f"/batches/{batch}/matching-runs")
    env.run_jobs()
    assert len(published) >= 5
    assert {change.batch_id for change in published} == {batch}
    assert {change.document_id for change in published} == {None}
