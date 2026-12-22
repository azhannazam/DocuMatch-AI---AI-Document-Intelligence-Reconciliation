"""Exceptions: raised by the rules, decided by people, resolved or reopened by the system."""

import json
from typing import Any

import pytest
from sqlalchemy import text

from app.pipelines.types import ExtractionFailedError, PipelineError, RunStatus
from conftest import Env
from fakes import attempt
from support import (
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


def exceptions(env: Env, batch: int, **params: Any) -> list[dict[str, Any]]:
    return listed(env.viewer, f"/batches/{batch}/exceptions", **params)


def only(env: Env, batch: int, rule: str) -> dict[str, Any]:
    [found] = [row for row in exceptions(env, batch) if row["rule_code"] == rule]
    return found


def last(env: Env, action: str) -> Any:
    return [item for item in audit_entries(env.services.db) if item.action == action][-1]


def unpaid_invoice(env: Env, batch: int) -> int:
    """An invoice without payment, reported as MIS-1 once matching has run."""
    seeded = seed(env.services.db, batch, [NewInvoice()], [NewLine(amount=7, description="Fee")])
    run_matching(env, batch)
    return seeded.invoices[0]


def test_lifecycle_of_a_missing_payment(env: Env, batch: int) -> None:
    invoice = unpaid_invoice(env, batch)
    missing = only(env, batch, "MIS-1")
    assert (missing["status"], missing["entity_type"], missing["entity_id"]) == (
        "OPEN",
        "INVOICE",
        invoice,
    )
    assert missing["document_id"] is not None
    assert last(env, "EXCEPTION_RAISED").actor_type == "SYSTEM"

    url = f"/exceptions/{missing['id']}"
    assert_error(env.reviewer.post(f"{url}/approve", json={}), 400, "VALIDATION_ERROR")
    approved = env.reviewer.post(f"{url}/approve", json={"note": "Paid by cheque"})
    assert approved.status_code == 200, approved.text
    assert (approved.json()["status"], approved.json()["resolution_note"]) == (
        "APPROVED",
        "Paid by cheque",
    )
    again = env.reviewer.post(f"{url}/reject", json={"note": "x"})
    assert_error(again, 409, "INVALID_STATE_TRANSITION")
    run_matching(env, batch)
    assert only(env, batch, "MIS-1")["status"] == "APPROVED", "a decision on the same facts stays"

    reopened = env.reviewer.post(f"{url}/reopen", json={"note": "The cheque bounced"})
    assert reopened.json()["status"] == "OPEN"
    entry = last(env, "EXCEPTION_REOPENED")
    assert (entry.actor_type, json.loads(entry.metadata_json or "{}")["note"]) == (
        "USER",
        "The cheque bounced",
    )
    again = env.reviewer.post(f"{url}/reopen", json={"note": "x"})
    assert_error(again, 409, "INVALID_STATE_TRANSITION")

    line = seed(env.services.db, batch, lines=[NewLine(reference="INV-1001")]).lines[0]
    response = env.reviewer.post(
        f"/batches/{batch}/matches",
        json={"invoice_ids": [invoice], "bank_transaction_ids": [line]},
    )
    assert response.status_code == 201, response.text
    resolved = only(env, batch, "MIS-1")
    assert (resolved["status"], resolved["resolved_by"]) == ("RESOLVED", None)
    assert last(env, "EXCEPTION_RESOLVED").actor_type == "SYSTEM"


def test_changed_evidence_reopens_a_decided_exception(env: Env, batch: int) -> None:
    unpaid_invoice(env, batch)
    missing = only(env, batch, "MIS-1")
    env.reviewer.post(f"/exceptions/{missing['id']}/reject", json={"note": "Chase supplier"})
    with env.services.db.write() as session:
        session.execute(text("UPDATE invoices SET total_minor = 120000, due_date = '2026-01-25'"))
    assert env.reviewer.post(f"/batches/{batch}/validation-runs").status_code == 202
    env.run_jobs()
    assert only(env, batch, "MIS-1")["status"] == "OPEN"
    assert last(env, "EXCEPTION_REOPENED").actor_type == "SYSTEM"


def test_deciding_several_at_once_is_all_or_none(env: Env, batch: int) -> None:
    seed(
        env.services.db,
        batch,
        [NewInvoice(), NewInvoice(number="INV-2002", supplier="Contoso")],
        [NewLine(amount=7, description="Fee")],
    )
    run_matching(env, batch)
    ids = [row["id"] for row in exceptions(env, batch, status="OPEN")]
    assert len(ids) >= 2
    url = f"/batches/{batch}/exceptions/decide"
    env.reviewer.post(f"/exceptions/{ids[0]}/approve", json={"note": "Known"})
    body = {"ids": ids, "decision": "REJECT", "note": "Follow up"}
    assert_error(env.reviewer.post(url, json=body), 409, "INVALID_STATE_TRANSITION")
    assert_error(env.reviewer.post(url, json=body | {"ids": [*ids[1:], 999]}), 404, "NOT_FOUND")
    assert exceptions(env, batch, status="REJECTED") == []
    response = env.reviewer.post(url, json=body | {"ids": ids[1:]})
    assert response.json() == {"decided": len(ids) - 1}
    assert len(exceptions(env, batch, status="REJECTED")) == len(ids) - 1


def test_list_order_filters_and_detail(env: Env, batch: int) -> None:
    seed(
        env.services.db,
        batch,
        [NewInvoice(), NewInvoice()],
        [NewLine(amount=300_000, description="ATM CASH", day="2026-01-15")],
    )
    run_matching(env, batch)
    rows = exceptions(env, batch)
    order = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    keys = [(row["status"] != "OPEN", order[row["severity"]], -row["id"]) for row in rows]
    assert keys == sorted(keys)
    assert {row["severity"] for row in exceptions(env, batch, severity="HIGH")} <= {"HIGH"}
    assert "DUPLICATE_INVOICE" in {row["exception_type"] for row in rows}
    typed = exceptions(env, batch, type="DUPLICATE_INVOICE")
    assert {row["exception_type"] for row in typed} == {"DUPLICATE_INVOICE"}
    word = rows[0]["message"].split()[0]
    assert rows[0] in exceptions(env, batch, q=word)

    body = env.viewer.get(f"/exceptions/{typed[0]['id']}").json()
    assert body["rule_description"]
    assert isinstance(body["evidence"], dict)
    assert len(body["invoices"]) == 2
    assert len(body["documents"]) == 2
    assert body["match"] is None
    report = summary(env.viewer, batch)["exceptions"]
    assert report["open"] == len(exceptions(env, batch, status="OPEN"))
    assert sum(report["by_severity"].values()) == report["open"]
    assert sum(report["by_type"].values()) == report["open"]
    assert_error(env.viewer.get("/exceptions/999"), 404, "NOT_FOUND")


def test_document_shows_its_exceptions_and_approved_matches(env: Env, batch: int) -> None:
    seeded = seed(env.services.db, batch, [NewInvoice()], [NewLine(amount=90_000)])
    run_matching(env, batch)
    document = listed(env.viewer, f"/batches/{batch}/invoices")[0]["document_id"]
    shown = detail(env.viewer, document)
    assert "MIS-1" in [row["rule_code"] for row in shown["open_exceptions"]]
    assert shown["is_in_approved_match"] is False
    response = env.reviewer.post(
        f"/batches/{batch}/matches",
        json={
            "invoice_ids": seeded.invoices,
            "bank_transaction_ids": seeded.lines,
            "justification": "Partly paid",
        },
    )
    assert response.status_code == 201, response.text
    shown = detail(env.viewer, document)
    assert shown["is_in_approved_match"] is True
    assert "MIS-1" not in [row["rule_code"] for row in shown["open_exceptions"]]


# --- Scenarios 3 and 4 of specification 13.3 ---


def test_a_failed_extraction_is_an_exception_at_once(env: Env, batch: int) -> None:
    tries = tuple(attempt(number, RunStatus.INVALID_JSON) for number in (1, 2, 3))
    env.extractor.failures = [
        ExtractionFailedError("SCHEMA_ERROR", "The model gave no usable answer.", tries)
    ]
    upload(env.reviewer, batch, ("bad.pdf", pdf()), ("good.pdf", pdf(width=300)))
    env.run_jobs()
    failed = only(env, batch, "DOC-2")
    assert (failed["exception_type"], failed["severity"], failed["entity_id"]) == (
        "EXTRACTION_FAILED",
        "HIGH",
        1,
    )
    assert detail(env.viewer, 2)["status"] == "EXTRACTED"
    assert [row["rule_code"] for row in detail(env.viewer, 1)["open_exceptions"]] == ["DOC-2"]

    version = detail(env.viewer, 1)["version"]
    reprocessed = env.reviewer.post("/documents/1/reprocess", json={"version": version})
    assert reprocessed.status_code == 200, reprocessed.text
    env.run_jobs()
    assert only(env, batch, "DOC-2")["status"] == "RESOLVED"


def test_review_and_reconciliation_work_while_ollama_is_down(env: Env, batch: int) -> None:
    env.extractor.failures = [
        PipelineError("LLM_UNAVAILABLE", "Ollama is not running.") for _ in range(4)
    ]
    upload(env.reviewer, batch, ("a.pdf", pdf()))
    env.run_jobs()
    assert detail(env.viewer)["status"] == "FAILED"
    seed(env.services.db, batch, [NewInvoice()], [NewLine(reference="INV-1001")])
    assert run_matching(env, batch)["status"] == "SUCCEEDED"
    assert summary(env.viewer, batch)["exceptions"]["open"] >= 1
    assert len(matches(env.viewer, batch)) == 1


# --- Closing (scenario 8) ---


def test_closing_with_open_exceptions(env: Env, batch: int) -> None:
    unpaid_invoice(env, batch)
    url = f"/batches/{batch}/close"
    assert_error(env.reviewer.post(url), 409, "OPEN_EXCEPTIONS")
    refused = env.reviewer.post(url, json={"acknowledge_open_exceptions": False})
    assert_error(refused, 409, "OPEN_EXCEPTIONS")
    response = env.reviewer.post(url, json={"acknowledge_open_exceptions": True})
    assert response.status_code == 200, response.text
    assert response.json()["open_exceptions"] >= 1
    closed = last(env, "BATCH_CLOSED")
    assert json.loads(closed.metadata_json or "{}")["open_exceptions"] >= 1


def test_a_closed_batch_refuses_every_change(env: Env, batch: int) -> None:
    seeded = seed(
        env.services.db,
        batch,
        [NewInvoice(), NewInvoice(number="INV-2002", supplier="Contoso")],
        [NewLine(), NewLine(amount=3, description="Fee")],
    )
    run_matching(env, batch)
    match = matches(env.viewer, batch)[0]["id"]
    exception = exceptions(env, batch)[0]["id"]
    env.reviewer.post(f"/batches/{batch}/close", json={"acknowledge_open_exceptions": True})
    note = {"note": "x"}
    calls = [
        ("post", f"/batches/{batch}/matching-runs", None),
        ("post", f"/batches/{batch}/validation-runs", None),
        (
            "post",
            f"/batches/{batch}/matches",
            {"invoice_ids": [seeded.invoices[1]], "bank_transaction_ids": [seeded.lines[1]]},
        ),
        ("post", f"/matches/{match}/approve", note),
        ("post", f"/matches/{match}/reject", note),
        ("delete", f"/matches/{match}?status=AUTO_MATCHED", None),
        ("post", f"/exceptions/{exception}/approve", note),
        ("post", f"/exceptions/{exception}/reject", note),
        ("post", f"/exceptions/{exception}/reopen", note),
        (
            "post",
            f"/batches/{batch}/exceptions/decide",
            {"ids": [exception], "decision": "APPROVE", "note": "x"},
        ),
    ]
    for method, path, body in calls:
        response = getattr(env.reviewer, method)(path, **({"json": body} if body else {}))
        assert_error(response, 409, "BATCH_CLOSED")
