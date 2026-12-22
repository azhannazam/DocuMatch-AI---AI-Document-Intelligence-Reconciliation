"""Correcting and verifying documents."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Any

import pytest
from sqlalchemy import text

from app.models import DocType
from app.pipelines.balances import balance_issues
from app.pipelines.types import (
    ExtractionFailedError,
    PipelineError,
    RunStatus,
    StatementResult,
    TransactionRow,
)
from conftest import Env
from fakes import INVOICE, LINES, RECEIPT_TEXT, attempt, record
from support import (
    CLEAR_CSV,
    UNCLEAR_CSV,
    assert_error,
    audit_entries,
    batch_status,
    chain_status,
    detail,
    new_batch,
    pdf,
    reprocess,
    upload,
    verify,
)

TOTALS = {"subtotal": "1000.00", "tax": "80.00"}


@pytest.fixture
def invoice(env: Env) -> dict[str, Any]:
    """An extracted invoice as document 1."""
    batch = new_batch(env.reviewer)
    upload(env.reviewer, batch, ("inv.pdf", pdf()))
    env.run_jobs()
    return detail(env.viewer)


@pytest.fixture
def statement(env: Env) -> list[dict[str, Any]]:
    """The rows of an imported statement, document 1."""
    batch = new_batch(env.reviewer)
    upload(env.reviewer, batch, ("bank.csv", CLEAR_CSV))
    env.run_jobs()
    rows: list[dict[str, Any]] = env.viewer.get("/documents/1/transactions").json()["items"]
    return rows


def correct(env: Env, version: int, **changes: Any) -> Any:
    return env.reviewer.patch("/documents/1/fields", json={"version": version} | changes)


def set_field(env: Env, version: int, name: str, value: str | None) -> Any:
    return correct(env, version, fields=[{"name": name, "value": value}])


def fields_of(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {field["name"]: field for field in body["fields"]}


def corrections_logged(env: Env) -> list[tuple[Any, Any]]:
    return [
        (json.loads(entry.before_json or "null"), json.loads(entry.after_json or "null"))
        for entry in audit_entries(env.services.db)
        if entry.action == "FIELD_CORRECTED"
    ]


# --- Fields ---


def test_correction_keeps_where_the_value_came_from(env: Env, invoice: dict[str, Any]) -> None:
    response = correct(
        env,
        2,
        fields=[
            {"name": "invoice_number", "value": " inv-77/a "},
            {"name": "supplier_name", "value": "Contoso Sdn. Bhd."},
            {"name": "due_date", "value": "2026-02-07"},
            {"name": "currency", "value": "usd"},
        ],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["version"], body["status"]) == (3, "NEEDS_REVIEW"), "USD in a MYR batch"
    number = fields_of(body)["invoice_number"]
    assert (number["ai_value"], number["final_value"]) == ("INV-2026/0042", "inv-77/a")
    assert number["was_corrected"] is True
    assert number["bbox"] == [0.1, 0.2, 0.3, 0.4]
    assert fields_of(body)["currency"]["final_value"] == "USD"
    assert fields_of(body)["total"]["was_corrected"] is False
    with env.services.db.read() as session:
        row = session.execute(text("SELECT * FROM invoices")).mappings().one()
        value = (
            session.execute(text("SELECT * FROM field_values WHERE field_name = 'due_date'"))
            .mappings()
            .one()
        )
    assert (row["invoice_number"], row["invoice_number_norm"]) == ("inv-77/a", "INV77A")
    assert (row["supplier_name_norm"], row["due_date"]) == ("contoso", "2026-02-07")
    assert (value["ai_value"], value["corrected_by"]) == (None, 2)
    assert value["corrected_at"].endswith("Z")

    assert ({"due_date": None}, {"due_date": "2026-02-07"}) in corrections_logged(env)
    assert len(corrections_logged(env)) == 4
    assert chain_status(env.services.db).valid


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("total", "1,080.00"),
        ("total", "1080.005"),
        ("total", "-5"),
        ("total", "\u0661\u0660"),
        ("total", "1e3"),
        ("total", "9" * 13),
        ("invoice_date", "08/01/2026"),
        ("invoice_date", "2026-02-30"),
        ("currency", "RM"),
        ("supplier_name", "x" * 501),
        ("supplier_name", "a\u202eb"),
        ("amount", "5.00"),
        ("id", "7"),
    ],
)
def test_invalid_values_change_nothing(
    env: Env, invoice: dict[str, Any], name: str, value: str
) -> None:
    fields = [{"name": "po_number", "value": "PO-1"}, {"name": name, "value": value}]
    error = assert_error(correct(env, 2, fields=fields), 400, "VALIDATION_ERROR")
    assert [item["field"] for item in error["details"]] == [name]
    assert detail(env.viewer) == invoice


def test_all_problems_are_reported_together(env: Env, invoice: dict[str, Any]) -> None:
    response = correct(
        env,
        2,
        fields=[{"name": "total", "value": "x"}, {"name": "tax", "value": "y"}],
        line_items=[{"amount": "1.00"}, {"amount": "z"}],
        transactions=[{"id": 5, "amount": "1.00"}],
    )
    error = assert_error(response, 400, "VALIDATION_ERROR")
    assert [item["field"] for item in error["details"]] == [
        "total",
        "tax",
        "line_items.1.amount",
        "transactions.5",
    ]


def test_clearing_and_verifying(env: Env, invoice: dict[str, Any]) -> None:
    for number, value in enumerate((None, "", "  ")):
        body = set_field(env, 2 + 2 * number, "total", value).json()
        assert fields_of(body)["total"]["final_value"] is None
        assert body["status"] == "NEEDS_REVIEW", "a critical field is missing"
        error = assert_error(verify(env.reviewer, body["version"]), 400, "VALIDATION_ERROR")
        assert [item["field"] for item in error["details"]] == ["total"]
        body = set_field(env, body["version"], "total", "1080").json()
        assert fields_of(body)["total"]["final_value"] == "1080.00"
        assert fields_of(body)["total"]["was_corrected"] is False, "it is what was read"

    verified = verify(env.reviewer, body["version"]).json()
    assert verified["status"] == "VERIFIED"
    assert verified["verified_by"] == {"id": 2, "display_name": "Reviewer User"}
    assert verified["verified_at"].endswith("Z")
    entry = next(
        item for item in audit_entries(env.services.db) if item.action == "DOCUMENT_VERIFIED"
    )
    assert entry.actor_user_id == 2
    assert '"prompt_version":"invoice-v1"' in str(entry.metadata_json)
    again = verify(env.reviewer, verified["version"])
    assert "already" in assert_error(again, 409, "INVALID_STATE_TRANSITION")["message"]


def test_editing_a_verified_document_returns_it_to_review(
    env: Env, invoice: dict[str, Any]
) -> None:
    version = verify(env.reviewer, 2).json()["version"]
    entries = len(audit_entries(env.services.db))
    unchanged = set_field(env, version, "total", "1080.00").json()
    assert (unchanged["status"], unchanged["version"]) == ("VERIFIED", version)
    assert correct(env, version).json()["version"] == version
    assert len(audit_entries(env.services.db)) == entries, "no change, no entry"

    body = set_field(env, version, "po_number", "PO-9").json()
    assert (body["status"], body["verified_by"], body["verified_at"]) == (
        "NEEDS_REVIEW",
        None,
        None,
    )
    assert verify(env.reviewer, body["version"]).json()["status"] == "VERIFIED"


def test_issue_of_a_field_disappears_with_its_correction(env: Env) -> None:
    env.extractor.results[DocType.INVOICE] = record(
        INVOICE | {"invoice_date": None},
        LINES,
        issues=("There are two invoice numbers.",),
        field_issues={"invoice_date": "Ambiguous.", "due_date": "Unreadable."},
    )
    upload(env.reviewer, new_batch(env.reviewer), ("a.pdf", pdf()))
    env.run_jobs()
    body = set_field(env, 2, "invoice_date", "2026-01-08").json()
    assert fields_of(body)["invoice_date"]["issue"] is None
    assert fields_of(body)["due_date"]["issue"] == "Unreadable."
    assert body["issues"] == ["There are two invoice numbers."], "only a person can settle this"


def test_arithmetic_is_checked_after_every_correction(env: Env, invoice: dict[str, Any]) -> None:
    assert (invoice["status"], invoice["issues"]) == ("EXTRACTED", [])
    wrong = set_field(env, 2, "total", "1100.00").json()
    assert (wrong["status"], len(wrong["issues"])) == ("NEEDS_REVIEW", 1)
    still = set_field(env, 3, "total", "1200.00").json()
    assert len(still["issues"]) == 1, "the old finding is replaced"
    right = set_field(env, 4, "total", "1080.00").json()
    assert right["issues"] == []
    assert right["status"] == "NEEDS_REVIEW", "until a person confirms it"
    lines = correct(env, 5, line_items=[{"description": "Paper", "amount": "1.00"}]).json()
    assert len(lines["issues"]) == 1


# --- Line items ---


def test_line_items_are_replaced(env: Env, invoice: dict[str, Any]) -> None:
    items = [
        {"description": " Paper ", "quantity": 2.5, "unit_price": "440", "amount": "1100.00"},
        {"description": None, "quantity": None, "unit_price": "-100.00", "amount": "-100.00"},
    ]
    body = correct(env, 2, line_items=items).json()
    assert body["line_items"] == [
        {
            "line_no": 1,
            "description": "Paper",
            "quantity": 2.5,
            "unit_price": "440.00",
            "amount": "1100.00",
        },
        {
            "line_no": 2,
            "description": None,
            "quantity": None,
            "unit_price": "-100.00",
            "amount": "-100.00",
        },
    ]
    before, after = corrections_logged(env)[0]
    assert [item["description"] for item in before["line_items"]] == ["Paper", "Ink"]
    assert after["line_items"][1]["amount"] == "-100.00"
    same = [{key: value for key, value in item.items() if key != "line_no"} for item in items]
    assert correct(env, 3, line_items=same).json()["version"] == 3
    assert correct(env, 3, line_items=[]).json()["line_items"] == []
    for bad in ({"quantity": -1}, {"quantity": "NaN"}, {"line_no": 1}):
        assert_error(correct(env, 4, line_items=[bad]), 400, "VALIDATION_ERROR")


def test_only_invoices_have_line_items(env: Env) -> None:
    env.reader.text = RECEIPT_TEXT
    upload(env.reviewer, new_batch(env.reviewer), ("r.pdf", pdf()))
    env.run_jobs()
    error = assert_error(correct(env, 2, line_items=[]), 400, "VALIDATION_ERROR")
    assert error["details"][0]["field"] == "line_items"
    assert set_field(env, 2, "amount", "60.00").status_code == 200


# --- Bank transactions ---


def test_transactions_are_corrected_with_provenance(
    env: Env, statement: list[dict[str, Any]]
) -> None:
    row = statement[0]
    change = {
        "id": row["id"],
        "txn_date": "2026-01-04",
        "description": "Northwind INV-2",
        "reference": "Ref 9/a",
        "direction": "DEBIT",
        "amount": "100",
    }
    body = correct(env, 2, transactions=[change]).json()
    assert body["version"] == 3
    after = env.viewer.get("/documents/1/transactions").json()["items"]
    assert after[0] == row | {
        "txn_date": "2026-01-04",
        "description": "Northwind INV-2",
        "reference": "Ref 9/a",
        "was_corrected": True,
    }
    assert after[1:] == statement[1:]
    with env.services.db.read() as session:
        values = dict(
            session.execute(text("SELECT field_name, ai_value FROM field_values")).tuples().all()
        )
        norm = session.scalar(
            text("SELECT reference_norm FROM bank_transactions WHERE id = :id"), {"id": row["id"]}
        )
    assert values == {
        "txn_date": "2026-01-05",
        "description": "Northwind INV-1",
        "reference": None,
    }
    assert norm == "REF9A"
    assert corrections_logged(env)[0][0] == {
        "txn_date": "2026-01-05",
        "description": "Northwind INV-1",
        "reference": None,
    }

    undone = {"id": row["id"], "txn_date": "2026-01-05", "description": "Northwind INV-1"}
    correct(env, 3, transactions=[undone | {"reference": None}])
    restored = env.viewer.get("/documents/1/transactions").json()["items"][0]
    assert restored == row


def test_wrong_amounts_break_the_running_balance(env: Env, statement: list[dict[str, Any]]) -> None:
    body = correct(env, 2, transactions=[{"id": statement[1]["id"], "amount": "60.00"}]).json()
    assert (body["status"], len(body["issues"])) == ("NEEDS_REVIEW", 1)
    body = correct(env, 3, transactions=[{"id": statement[1]["id"], "amount": "50.00"}]).json()
    assert body["issues"] == []


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"amount": "0.00"}, "amount"),
        ({"amount": "-1"}, "amount"),
        ({"amount": None}, "amount"),
        ({"txn_date": "yesterday"}, "txn_date"),
        ({"description": " "}, "description"),
        ({"direction": None}, "direction"),
    ],
)
def test_invalid_transaction_corrections(
    env: Env, statement: list[dict[str, Any]], change: dict[str, Any], field: str
) -> None:
    number = statement[0]["id"]
    error = assert_error(
        correct(env, 2, transactions=[{"id": number} | change]), 400, "VALIDATION_ERROR"
    )
    assert error["details"][0]["field"] == f"transactions.{number}.{field}"
    assert env.viewer.get("/documents/1/transactions").json()["items"] == statement


def test_transactions_of_another_document_are_refused(
    env: Env, statement: list[dict[str, Any]]
) -> None:
    upload(env.reviewer, new_batch(env.reviewer), ("other.csv", CLEAR_CSV))
    env.run_jobs()
    other = env.viewer.get("/documents/2/transactions").json()["items"][0]["id"]
    response = correct(env, 2, transactions=[{"id": other, "description": "x"}])
    assert_error(response, 400, "VALIDATION_ERROR")
    twice = [{"id": statement[0]["id"], "description": word} for word in "ab"]
    assert_error(correct(env, 2, transactions=twice), 400, "VALIDATION_ERROR")
    error = assert_error(set_field(env, 2, "total", "1.00"), 400, "VALIDATION_ERROR")
    assert error["details"][0]["field"] == "fields"


def transactions(env: Env) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = env.viewer.get("/documents/1/transactions").json()["items"]
    return rows


NEW_ROW = {
    "txn_date": "2026-01-05",
    "description": "Missing row",
    "direction": "DEBIT",
    "amount": "1.00",
}


def test_adding_and_deleting_transactions(env: Env, statement: list[dict[str, Any]]) -> None:
    second = statement[1]["id"]
    added = [
        NEW_ROW | {"before_id": second, "description": "First"},
        NEW_ROW
        | {
            "before_id": second,
            "description": "Second",
            "reference": "R 1",
            "value_date": "2026-01-06",
            "balance": "-5.5",
        },
        NEW_ROW | {"description": "Last"},
    ]
    body = correct(env, 2, new_transactions=added, deleted_transactions=[second]).json()
    assert (body["version"], body["transaction_count"]) == (3, 5)
    assert body["status"] == "NEEDS_REVIEW", "the balances no longer add up"
    rows = transactions(env)
    assert [row["description"] for row in rows] == [
        "Northwind INV-1",
        "First",
        "Second",
        "Bank fee",
        "Last",
    ]
    assert rows[2] | {"id": 0} == {
        "id": 0,
        "document_id": 1,
        "line_no": rows[2]["line_no"],
        "source_type": "TRANSACTION_LISTING",
        "txn_date": "2026-01-05",
        "value_date": "2026-01-06",
        "description": "Second",
        "reference": "R 1",
        "direction": "DEBIT",
        "amount_minor": 100,
        "amount": "1.00",
        "balance_minor": -550,
        "balance": "-5.50",
        "currency": rows[0]["currency"],
        "was_corrected": True,
    }
    logged = corrections_logged(env)
    assert [after["added"]["description"] for _, after in logged if after] == [
        "First",
        "Second",
        "Last",
    ]
    assert logged[-1][0]["deleted"]["description"] == "Customer deposit"
    assert chain_status(env.services.db).valid
    # Undoing it makes the balances right again.
    extra = [row["id"] for row in rows if row["was_corrected"]]
    restored = NEW_ROW | {
        "txn_date": "2026-01-06",
        "direction": "CREDIT",
        "amount": "50.00",
        "balance": "950.00",
        "before_id": rows[3]["id"],
    }
    body = correct(env, 3, new_transactions=[restored], deleted_transactions=extra).json()
    assert body["issues"] == []


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"new_transactions": [NEW_ROW | {"amount": "0"}]}, "new_transactions.0.amount"),
        ({"new_transactions": [NEW_ROW | {"amount": "1,5"}]}, "new_transactions.0.amount"),
        ({"new_transactions": [NEW_ROW | {"description": " "}]}, "new_transactions.0.description"),
        (
            {"new_transactions": [NEW_ROW, NEW_ROW | {"txn_date": "x"}]},
            "new_transactions.1.txn_date",
        ),
        ({"new_transactions": [NEW_ROW | {"balance": "x"}]}, "new_transactions.0.balance"),
        ({"new_transactions": [NEW_ROW | {"before_id": 999}]}, "new_transactions.0.before_id"),
        ({"deleted_transactions": [999]}, "deleted_transactions.999"),
    ],
)
def test_invalid_rows_change_nothing(
    env: Env, statement: list[dict[str, Any]], changes: dict[str, Any], field: str
) -> None:
    error = assert_error(correct(env, 2, **changes), 400, "VALIDATION_ERROR")
    assert error["details"][0]["field"] == field
    assert transactions(env) == statement


def test_invoices_have_no_transactions(env: Env, invoice: dict[str, Any]) -> None:
    error = assert_error(correct(env, 2, new_transactions=[NEW_ROW]), 400, "VALIDATION_ERROR")
    assert error["details"][0]["field"] == "new_transactions"


def test_value_date_and_balance_can_be_corrected(env: Env, statement: list[dict[str, Any]]) -> None:
    row = statement[2]
    change = {"id": row["id"], "value_date": "2026-01-09", "balance": "-1.25"}
    body = correct(env, 2, transactions=[change]).json()
    assert len(body["issues"]) == 1
    changed = transactions(env)[2]
    assert (changed["value_date"], changed["balance_minor"]) == ("2026-01-09", -125)
    body = correct(env, 3, transactions=[{"id": row["id"], "balance": None}]).json()
    assert body["issues"] == []
    assert transactions(env)[2]["balance"] is None


def test_a_statement_without_transactions_cannot_be_verified(
    env: Env, statement: list[dict[str, Any]]
) -> None:
    ids = [row["id"] for row in statement]
    body = correct(env, 2, deleted_transactions=ids).json()
    assert (body["status"], body["transaction_count"]) == ("NEEDS_REVIEW", 0)
    error = assert_error(verify(env.reviewer, 3), 400, "VALIDATION_ERROR")
    assert error["details"][0]["field"] == "transactions"


def test_correcting_a_row_settles_the_closing_balance(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    def imported(sheet: Any, mapping: Any) -> StatementResult:
        rows = (TransactionRow(1, "2026-01-05", "Payment", "DEBIT", 9000, balance_minor=None),)
        issues = tuple(balance_issues(rows, 100000, 90000))
        assert len(issues) == 1
        return StatementResult(rows, issues=issues, opening_minor=100000, closing_minor=90000)

    monkeypatch.setattr("app.services.mappings.import_rows", imported)
    upload(env.reviewer, new_batch(env.reviewer), ("bank.csv", CLEAR_CSV))
    env.run_jobs()
    assert detail(env.viewer)["status"] == "NEEDS_REVIEW"
    row = transactions(env)[0]
    body = correct(env, 2, transactions=[{"id": row["id"], "amount": "95.00"}]).json()
    assert "95.00" in body["issues"][0], "says what is wrong now"
    body = correct(env, 3, transactions=[{"id": row["id"], "amount": "100.00"}]).json()
    assert body["issues"] == []


def test_foreign_currency_is_kept_and_flagged(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = (
        TransactionRow(1, "2026-01-05", "Payment", "DEBIT", 9000, currency="EUR"),
        TransactionRow(2, "2026-01-05", "Payment", "DEBIT", 9000, currency="MYR"),
        TransactionRow(3, "2026-01-05", "Payment", "DEBIT", 9000),
    )
    monkeypatch.setattr("app.services.mappings.import_rows", lambda *_: StatementResult(rows))
    upload(env.reviewer, new_batch(env.reviewer, currency="MYR"), ("bank.csv", CLEAR_CSV))
    env.run_jobs()
    body = detail(env.viewer)
    assert body["status"] == "NEEDS_REVIEW"
    assert body["issues"] == ["1 of 3 transactions are in EUR, but this batch is in MYR."]
    assert [row["currency"] for row in transactions(env)] == ["EUR", "MYR", "MYR"]


def test_a_new_total_settles_doubts_about_the_old_one(env: Env) -> None:
    doubt = "5.00 was read as the total, but the document shows 9.00 next to the word total."
    values = INVOICE | {"subtotal": None, "tax": None, "total": "5.00"}
    env.extractor.results[DocType.INVOICE] = record(values, issues=(doubt, "Other."))
    upload(env.reviewer, new_batch(env.reviewer), ("inv.pdf", pdf()))
    env.run_jobs()
    assert set_field(env, 2, "po_number", "P-1").json()["issues"] == [doubt, "Other."]
    assert set_field(env, 3, "total", "9.00").json()["issues"] == ["Other."]


def test_reprocessing_logs_the_rows_it_discards(env: Env, statement: list[dict[str, Any]]) -> None:
    correct(env, 2, new_transactions=[NEW_ROW])
    assert reprocess(env.reviewer, 3).status_code == 200
    before = json.loads(audit_entries(env.services.db)[-1].before_json or "")
    assert [row["description"] for row in before["corrected_transactions"]] == ["Missing row"]


@pytest.mark.parametrize("name", ["invoice.pdf", "receipt.pdf"])
def test_a_document_in_another_currency_needs_review(env: Env, name: str) -> None:
    if name == "receipt.pdf":
        env.reader.text = RECEIPT_TEXT
    upload(env.reviewer, new_batch(env.reviewer, currency="EUR"), (name, pdf()))
    env.run_jobs()
    body = detail(env.viewer)
    assert body["status"] == "NEEDS_REVIEW"
    assert body["issues"] == ["This document is in MYR, but its batch is in EUR."]
    assert set_field(env, 2, "currency", "USD").json()["issues"] == [
        "This document is in USD, but its batch is in EUR."
    ]
    assert set_field(env, 3, "currency", "EUR").json()["issues"] == []


# --- Entering data by hand ---


def enter_by_hand(env: Env, version: int, doc_type: str) -> Any:
    return env.reviewer.post("/documents/1/manual", json={"version": version, "doc_type": doc_type})


def test_an_invoice_can_be_entered_without_the_model(env: Env) -> None:
    """NFR-7: everything but extraction works while Ollama is down."""
    failure = PipelineError("LLM_UNAVAILABLE", "Ollama is not running.", retryable=True)
    env.extractor.failures = [failure] * 4
    batch = new_batch(env.reviewer)
    upload(env.reviewer, batch, ("inv.pdf", pdf()))
    env.run_jobs()
    waiting = detail(env.viewer)
    assert (waiting["status"], batch_status(env.viewer, batch)) == ("QUEUED", "PROCESSING")
    body = enter_by_hand(env, waiting["version"], "INVOICE").json()
    assert (body["status"], body["doc_type_source"], body["job"]) == ("NEEDS_REVIEW", "USER", None)
    assert {field["final_value"] for field in body["fields"]} == {None}
    assert batch_status(env.viewer, batch) == "OPEN"
    env.advance(3600)
    assert env.run_jobs() == 0, "the waiting job was cancelled"

    assert_error(verify(env.reviewer, body["version"]), 400, "VALIDATION_ERROR")
    values = {
        "invoice_number": "INV-9",
        "supplier_name": "Acme",
        "invoice_date": "2026-01-05",
        "total": "10.00",
    }
    fields = [{"name": name, "value": value} for name, value in values.items()]
    body = correct(env, body["version"], fields=fields).json()
    number = fields_of(body)["invoice_number"]
    assert (number["ai_value"], number["was_corrected"]) == (None, True)
    assert verify(env.reviewer, body["version"]).json()["status"] == "VERIFIED"
    assert "DOCUMENT_ENTERED_BY_HAND" in {e.action for e in audit_entries(env.services.db)}


def test_data_entered_by_hand_does_not_name_a_model(env: Env) -> None:
    failed = attempt(status=RunStatus.INVALID_JSON)
    env.extractor.failures = [ExtractionFailedError("SCHEMA_ERROR", "No answer.", (failed,))]
    upload(env.reviewer, new_batch(env.reviewer), ("inv.pdf", pdf()))
    env.run_jobs()
    before = detail(env.viewer)
    assert before["status"] == "FAILED"
    assert enter_by_hand(env, before["version"], "INVOICE").json()["extraction"] is None


def test_a_failed_statement_can_be_entered_by_hand(env: Env) -> None:
    env.reader.before = lambda: (_ for _ in ()).throw(PipelineError("OCR_FAILED", "Unreadable."))
    upload(env.reviewer, new_batch(env.reviewer), ("bank.pdf", pdf()))
    env.run_jobs()
    failed = detail(env.viewer)
    assert failed["status"] == "FAILED"
    body = enter_by_hand(env, failed["version"], "BANK_STATEMENT").json()
    assert (body["status"], body["error_code"]) == ("NEEDS_REVIEW", None)
    body = correct(env, body["version"], new_transactions=[NEW_ROW]).json()
    assert transactions(env)[0]["source_type"] == "BANK_STATEMENT"
    assert verify(env.reviewer, body["version"]).status_code == 200


def test_entering_by_hand_never_replaces_data(env: Env, invoice: dict[str, Any]) -> None:
    assert_error(enter_by_hand(env, 2, "INVOICE"), 409, "INVALID_STATE_TRANSITION")
    set_field(env, 2, "total", None)
    assert detail(env.viewer)["status"] == "NEEDS_REVIEW"
    assert_error(enter_by_hand(env, 3, "RECEIPT"), 409, "INVALID_STATE_TRANSITION")
    assert fields_of(detail(env.viewer))["supplier_name"]["final_value"]


def test_a_spreadsheet_cannot_be_entered_as_an_invoice(env: Env) -> None:
    upload(env.reviewer, new_batch(env.reviewer), ("odd.csv", UNCLEAR_CSV))
    env.run_jobs()
    waiting = detail(env.viewer)
    assert waiting["status"] == "MAPPING_REQUIRED"
    assert_error(enter_by_hand(env, waiting["version"], "INVOICE"), 400, "VALIDATION_ERROR")
    assert enter_by_hand(env, waiting["version"], "TRANSACTION_LISTING").status_code == 200


def test_the_models_own_answer_is_kept(env: Env) -> None:
    result = record(INVOICE)
    fields = tuple(
        replace(field, model_value="5555.00") if field.name == "total" else field
        for field in result.fields
    )
    env.extractor.results[DocType.INVOICE] = replace(result, fields=fields)
    upload(env.reviewer, new_batch(env.reviewer), ("inv.pdf", pdf()))
    env.run_jobs()
    total = fields_of(detail(env.viewer))["total"]
    assert (total["ai_value"], total["final_value"]) == ("5555.00", "1080.00")
    assert not total["was_corrected"]


# --- Versions and states ---


def test_stale_version_is_refused_everywhere(env: Env, invoice: dict[str, Any]) -> None:
    set_field(env, 2, "po_number", "PO-1")
    for response in (
        set_field(env, 2, "po_number", "PO-2"),
        verify(env.reviewer, 2),
        reprocess(env.reviewer, 2),
        env.reviewer.patch("/documents/1", json={"version": 2, "doc_type": "RECEIPT"}),
        verify(env.reviewer, 99),
    ):
        error = assert_error(response, 409, "INVALID_STATE_TRANSITION")
        assert "someone else" in error["message"]
    assert fields_of(detail(env.viewer))["po_number"]["final_value"] == "PO-1"


def test_one_of_two_simultaneous_editors_wins(env: Env, invoice: dict[str, Any]) -> None:
    clients = [env.login("reviewer"), env.login("admin")]
    start = threading.Barrier(2)

    def edit(number: int) -> int:
        start.wait(10)
        fields = [{"name": "po_number", "value": f"PO-{number}"}]
        return int(
            clients[number]
            .patch("/documents/1/fields", json={"version": 2, "fields": fields})
            .status_code
        )

    with ThreadPoolExecutor(2) as pool:
        statuses = list(pool.map(edit, range(2)))
    assert sorted(statuses) == [200, 409]
    winner = statuses.index(200)
    body = detail(env.viewer)
    assert (body["version"], fields_of(body)["po_number"]["final_value"]) == (3, f"PO-{winner}")


@pytest.mark.parametrize("status", ["QUEUED", "FAILED", "MAPPING_REQUIRED"])
def test_documents_without_data_cannot_be_edited(
    env: Env, invoice: dict[str, Any], status: str
) -> None:
    with env.services.db.write() as session:
        session.execute(text("UPDATE documents SET status = :status"), {"status": status})
    assert_error(set_field(env, 2, "total", "1.00"), 409, "INVALID_STATE_TRANSITION")
    assert_error(verify(env.reviewer, 2), 409, "INVALID_STATE_TRANSITION")


def test_closed_batch_refuses_every_change(env: Env, invoice: dict[str, Any]) -> None:
    batch = invoice["batch_id"]
    assert env.reviewer.post(f"/batches/{batch}/close").status_code == 200
    mapping = {
        "version": 2,
        "sheet": "x",
        "columns": {},
        "date_format": "%Y-%m-%d",
        "amount_style": "SIGNED",
    }
    for response in (
        set_field(env, 2, "total", "1.00"),
        verify(env.reviewer, 2),
        reprocess(env.reviewer, 2),
        env.reviewer.patch("/documents/1", json={"version": 2, "doc_type": "RECEIPT"}),
        env.reviewer.put("/documents/1/mapping", json=mapping),
        env.reviewer.delete("/documents/1"),
        env.reviewer.post("/jobs/1/cancel"),
    ):
        assert_error(response, 409, "BATCH_CLOSED")
    assert detail(env.viewer)["fields"] == invoice["fields"]
