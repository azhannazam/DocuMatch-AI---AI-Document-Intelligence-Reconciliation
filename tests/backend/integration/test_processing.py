"""Documents on their way from upload to data (specification 13.3)."""

import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text

from app.models import DocType, FieldValue
from app.pipelines.types import (
    ExtractionFailedError,
    PipelineError,
    RunStatus,
    SkippedRow,
    StatementResult,
    TransactionRow,
)
from app.services import processing
from app.services.results import ResultStore
from conftest import Env, MakeEnv
from fakes import INVOICE, LINES, RECEIPT_TEXT, attempt, record
from support import (
    CLEAR_CSV,
    UNCLEAR_CSV,
    assert_error,
    audit_entries,
    batch_status,
    chain_status,
    detail,
    files_under,
    image,
    new_batch,
    pdf,
    reprocess,
    row_counts,
    table,
    upload,
    verify,
)


@pytest.fixture
def batch(env: Env) -> int:
    return new_batch(env.reviewer)


def unavailable() -> PipelineError:
    return PipelineError("LLM_UNAVAILABLE", "Ollama is not running.", retryable=True)


def page_images(env: Env) -> set[Path]:
    return {path for path in files_under(env.data_dir / "files") if path.suffix == ".png"}


# --- The way to a result ---


def test_invoice_is_read_classified_and_stored(env: Env) -> None:
    batch = new_batch(env.reviewer, date_order="DMY")
    env.reader.pages = 2
    upload(env.reviewer, batch, ("inv.pdf", pdf(2)))
    assert batch_status(env.viewer, batch) == "PROCESSING"
    assert env.run_jobs() == 1

    assert env.extractor.calls == [(DocType.INVOICE, "MYR", "DMY")]
    body = detail(env.viewer)
    assert body["status"] == "EXTRACTED"
    assert (body["doc_type"], body["doc_type_source"]) == ("INVOICE", "AUTO")
    assert (body["version"], body["job"], body["issues"]) == (2, None, [])
    assert body["batch"] == {"id": batch, "name": "January", "status": "OPEN", "currency": "MYR"}
    assert [field["name"] for field in body["fields"]] == list(INVOICE)
    assert body["fields"][0] == {
        "name": "invoice_number",
        "ai_value": "INV-2026/0042",
        "final_value": "INV-2026/0042",
        "confidence": None,
        "is_grounded": True,
        "is_critical": True,
        "page": 1,
        "bbox": [0.1, 0.2, 0.3, 0.4],
        "was_corrected": False,
        "issue": None,
    }
    critical = [field["name"] for field in body["fields"] if field["is_critical"]]
    assert critical == ["invoice_number", "supplier_name", "invoice_date", "total"]
    assert body["fields"][3]["is_grounded"] is None, "there is nothing to ground"
    assert body["line_items"][1] == {
        "line_no": 2,
        "description": "Ink",
        "quantity": 5.0,
        "unit_price": "100.00",
        "amount": "500.00",
    }
    assert body["extraction"] == {
        "model_name": "fake:1b",
        "prompt_version": "invoice-v1",
        "schema_version": "1.0",
        "attempts": 1,
    }
    assert [page["number"] for page in body["pages"]] == [1, 2]
    assert (body["pages"][0]["text_source"], body["pages"][0]["ocr_engine"]) == ("OCR", "TESSERACT")
    assert set(body["timings"]) == {"reading", "classifying", "extracting", "total"}
    assert (body["import_report"], body["transaction_count"]) == (None, 0)

    with env.services.db.read() as session:
        row = session.execute(text("SELECT * FROM invoices")).mappings().one()
    assert row["invoice_number_norm"] == "INV20260042"
    assert row["supplier_name_norm"] == "northwind supplies"
    assert (row["subtotal_minor"], row["tax_minor"], row["total_minor"]) == (100000, 8000, 108000)
    assert batch_status(env.viewer, batch) == "OPEN"

    entry = audit_entries(env.services.db)[-1]
    assert (entry.action, entry.actor_type, entry.batch_id) == ("EXTRACTION_COMPLETED", "AI", batch)
    metadata = json.loads(entry.metadata_json or "")
    assert (metadata["model_name"], metadata["prompt_version"]) == ("fake:1b", "invoice-v1")
    assert metadata["schema_version"] == "1.0"
    assert chain_status(env.services.db).valid


def test_receipt(env: Env, batch: int) -> None:
    env.reader.text = RECEIPT_TEXT
    upload(env.reviewer, batch, ("r.png", image()))
    env.run_jobs()
    body = detail(env.viewer)
    assert (body["doc_type"], body["status"], body["line_items"]) == ("RECEIPT", "EXTRACTED", [])
    values = {field["name"]: field["final_value"] for field in body["fields"]}
    assert (values["amount"], values["referenced_invoice_number"]) == ("50.00", "INV-2026/0042")
    with env.services.db.read() as session:
        row = session.execute(text("SELECT * FROM receipts")).mappings().one()
    assert row["referenced_invoice_number_norm"] == "INV20260042"
    assert (row["amount_minor"], row["payee_name_norm"]) == (5000, "northwind supplies")


def test_chosen_type_is_not_classified(env: Env, batch: int) -> None:
    env.reader.text = RECEIPT_TEXT
    upload(env.reviewer, batch, ("a.pdf", pdf()), doc_type="INVOICE")
    env.run_jobs()
    assert [call[0] for call in env.extractor.calls] == ["INVOICE"]
    assert detail(env.viewer)["doc_type_source"] == "USER"


def test_unknown_type_goes_to_review(env: Env, batch: int) -> None:
    env.reader.text = "Lorem ipsum dolor sit amet"
    upload(env.reviewer, batch, ("a.pdf", pdf()))
    env.run_jobs()
    body = detail(env.viewer)
    assert (body["doc_type"], body["status"], body["fields"]) == ("UNKNOWN", "NEEDS_REVIEW", [])
    assert "type" in body["issues"][0]
    assert env.extractor.calls == []
    error = assert_error(verify(env.reviewer, body["version"]), 400, "VALIDATION_ERROR")
    assert error["details"][0]["field"] == "doc_type"


def test_problems_are_shown_with_the_result(env: Env, batch: int) -> None:
    values = INVOICE | {"invoice_date": None, "tax": "-5.00", "supplier_name": "A\u202eB\tC " * 200}
    env.extractor.results[DocType.INVOICE] = record(
        values, LINES, issues=("It has two totals.",), field_issues={"invoice_date": "Ambiguous."}
    )
    upload(env.reviewer, batch, ("a.pdf", pdf()))
    env.run_jobs()
    body = detail(env.viewer)
    assert (body["status"], body["issues"]) == ("NEEDS_REVIEW", ["It has two totals."])
    fields = {field["name"]: field for field in body["fields"]}
    invoice_date = fields["invoice_date"]
    assert (invoice_date["final_value"], invoice_date["issue"]) == (None, "Ambiguous.")
    # A value that the columns cannot hold does not make the document fail.
    assert (fields["tax"]["ai_value"], fields["tax"]["final_value"]) == ("-5.00", None)
    assert fields["tax"]["issue"]
    supplier = fields["supplier_name"]["final_value"]
    assert supplier.startswith("A B C A B C")
    assert len(supplier) <= 500


# --- Scenario 2 and 3: the model's answers ---


def test_every_model_call_is_kept(env: Env, batch: int) -> None:
    env.extractor.attempts = (
        attempt(1, RunStatus.INVALID_JSON),
        attempt(2, RunStatus.SCHEMA_ERROR),
        attempt(3),
    )
    upload(env.reviewer, batch, ("a.pdf", pdf()))
    env.run_jobs()
    assert detail(env.viewer)["status"] == "EXTRACTED"
    assert detail(env.viewer)["extraction"]["attempts"] == 3
    technical = env.viewer.get("/documents/1/technical")
    # Raw output is data in a JSON document; nothing may interpret it as a page.
    assert technical.headers["content-type"] == "application/json"
    runs = technical.json()["runs"]
    assert [(run["attempt"], run["status"], run["is_current"]) for run in runs] == [
        (1, "INVALID_JSON", False),
        (2, "SCHEMA_ERROR", False),
        (3, "SUCCESS", True),
    ]
    assert runs[0]["raw_response"] == "<script>not json"
    assert technical.json()["pages"][0]["text"].startswith("TAX INVOICE")


def test_failure_of_one_document_leaves_the_others_alone(env: Env, batch: int) -> None:
    tries = tuple(attempt(number, RunStatus.INVALID_JSON) for number in (1, 2, 3))
    env.extractor.failures = [
        ExtractionFailedError("SCHEMA_ERROR", "The model gave no usable answer.", tries)
    ]
    upload(env.reviewer, batch, ("bad.pdf", pdf()), ("good.pdf", pdf(width=300)))
    assert env.run_jobs() == 2
    bad, good = detail(env.viewer, 1), detail(env.viewer, 2)
    assert (bad["status"], bad["error_code"]) == ("FAILED", "SCHEMA_ERROR")
    assert bad["error_message"] == "The model gave no usable answer."
    assert bad["fields"] == []
    assert len(bad["pages"]) == 1, "the reviewer can still look at it"
    assert bad["extraction"]["attempts"] == 3
    assert good["status"] == "EXTRACTED"
    assert batch_status(env.viewer, batch) == "OPEN"
    entry = next(e for e in audit_entries(env.services.db) if e.action == "EXTRACTION_FAILED")
    assert (entry.actor_type, entry.entity_id) == ("AI", 1)
    assert "SCHEMA_ERROR" in str(entry.after_json)


# --- Scenario 4: Ollama is down ---


def test_retries_with_growing_pauses_then_fails(env: Env, batch: int) -> None:
    env.extractor.failures = [unavailable() for _ in range(4)]
    env.advance(0)
    upload(env.reviewer, batch, ("a.pdf", pdf()))
    for number, pause in enumerate((5, 30, 120), 1):
        assert env.run_jobs() == 1
        body = detail(env.viewer)
        assert body["status"] == "QUEUED"
        assert body["job"]["last_error"] == "Ollama is not running."
        assert (body["job"]["attempts"], body["job"]["status"]) == (number, "QUEUED")
        assert batch_status(env.viewer, batch) == "PROCESSING"
        env.advance(pause - 1)
        assert env.run_jobs() == 0
        env.advance(1.5)
    assert env.run_jobs() == 1
    body = detail(env.viewer)
    assert (body["status"], body["error_code"], body["job"]) == ("FAILED", "LLM_UNAVAILABLE", None)
    assert env.reader.calls == 1, "pages are not read again for a retry"
    assert env.viewer.get("/jobs/1").json() == {
        "id": 1,
        "job_type": "PROCESS_DOCUMENT",
        "status": "FAILED",
        "progress": 0.6,
        "attempts": 4,
        "last_error": "Ollama is not running.",
        "batch_id": batch,
    }
    # Everything else works, and one click tries again.
    assert upload(env.reviewer, batch, ("b.pdf", pdf(width=300))).status_code == 202
    assert reprocess(env.reviewer, body["version"]).status_code == 200
    env.run_jobs()
    assert detail(env.viewer)["status"] == "EXTRACTED"


def test_retry_uses_the_stored_pages(env: Env, batch: int) -> None:
    env.extractor.failures = [unavailable()]
    env.reader.pages = 3
    upload(env.reviewer, batch, ("a.pdf", pdf(3)))
    env.run_jobs()
    first = env.extractor.pages
    env.advance(6)
    env.run_jobs()
    assert detail(env.viewer)["status"] == "EXTRACTED"
    assert env.extractor.pages == first
    assert len(page_images(env)) == 3


# --- Unexpected failures ---


def test_unexpected_errors_are_generic_and_do_not_reach_the_log(make_env: MakeEnv) -> None:
    env = make_env(log_level="INFO")
    batch = new_batch(env.reviewer)
    env.extractor.failures = [ValueError("secret amount 1080.00")]
    upload(env.reviewer, batch, ("private-name.pdf", pdf()))
    env.run_jobs()
    body = detail(env.viewer)
    assert (body["status"], body["error_code"]) == ("FAILED", "INTERNAL_ERROR")
    assert "secret" not in json.dumps(body)
    log = (env.data_dir / "logs" / "app.log").read_text(encoding="utf-8")
    entries = [json.loads(line) for line in log.splitlines()]
    crashed = next(entry for entry in entries if entry["event"] == "job_crashed")
    assert (crashed["error_type"], crashed["document_id"]) == ("ValueError", 1)
    assert any("processing.py" in frame for frame in crashed["stack"])
    for secret in ("secret", "1080", "INV-2026", "Northwind", "private-name"):
        assert secret not in log


@pytest.mark.parametrize("damage", ["missing", "changed"])
def test_stored_file_must_be_intact(env: Env, batch: int, damage: str) -> None:
    upload(env.reviewer, batch, ("a.pdf", pdf()))
    stored = files_under(env.data_dir / "files")[0]
    if damage == "missing":
        stored.unlink()
    else:
        stored.write_bytes(pdf(2))
    env.run_jobs()
    body = detail(env.viewer)
    assert (body["status"], body["error_code"]) == ("FAILED", "CORRUPT_FILE")
    assert env.reader.calls == 0


def test_failed_store_leaves_no_half_result(
    env: Env, batch: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload(env.reviewer, batch, ("a.pdf", pdf()))
    env.run_jobs()
    images = page_images(env)
    reprocess(env.reviewer, 2)

    def fail(*_: Any) -> None:
        raise OSError("disk full: secret")

    with monkeypatch.context() as patch:
        patch.setattr("app.services.results.add_line_items", fail)
        env.run_jobs()
    body = detail(env.viewer)
    assert (body["status"], body["error_code"]) == ("FAILED", "INTERNAL_ERROR")
    assert "disk space" in body["error_message"]
    after = row_counts(env.services.db)
    assert (after["invoices"], after["field_values"], after["document_pages"]) == (0, 0, 1)
    assert page_images(env) == images
    assert env.viewer.get("/documents/1/pages/1/image").status_code == 200
    assert files_under(env.data_dir / "tmp") == []


def test_a_result_that_cannot_be_stored_at_all_fails_the_job(
    env: Env, batch: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload(env.reviewer, batch, ("a.pdf", pdf()))

    def fail(*_: Any, **__: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(ResultStore, "complete", fail)
    monkeypatch.setattr(ResultStore, "fail", fail)
    with pytest.raises(OSError, match="disk full"):
        env.run_jobs()
    assert detail(env.viewer)["status"] == "FAILED"
    assert batch_status(env.viewer, batch) == "OPEN"


# --- Processing again ---


def test_reprocessing_replaces_everything_without_leftovers(env: Env, batch: int) -> None:
    env.reader.pages = 2
    upload(env.reviewer, batch, ("a.pdf", pdf(2)))
    env.run_jobs()
    first = row_counts(env.services.db)
    assert first["field_values"] == len(INVOICE)
    old_images = page_images(env)
    env.reviewer.patch(
        "/documents/1/fields",
        json={"version": 2, "fields": [{"name": "total", "value": "1.00"}]},
    )

    env.reader.pages = 1
    queued = reprocess(env.reviewer, 3).json()
    assert (queued["status"], queued["fields"], queued["version"]) == ("QUEUED", [], 4)
    assert queued["job"]["status"] == "QUEUED"
    env.run_jobs()
    second = row_counts(env.services.db)
    assert second == first | {"document_pages": 1, "extraction_runs": 2}
    assert detail(env.viewer)["fields"][9]["final_value"] == "1080.00", "corrections are replaced"
    assert len(page_images(env)) == 1
    assert not page_images(env) & old_images
    runs = env.viewer.get("/documents/1/technical").json()["runs"]
    assert [run["is_current"] for run in runs] == [False, True]
    entry = next(e for e in audit_entries(env.services.db) if e.action == "DOCUMENT_REPROCESSED")
    assert json.loads(entry.before_json or "")["corrected_fields"] == {"total": "1.00"}


def test_changing_the_type_extracts_again(env: Env, batch: int) -> None:
    upload(env.reviewer, batch, ("a.pdf", pdf()))
    env.run_jobs()
    response = env.reviewer.patch("/documents/1", json={"version": 2, "doc_type": "RECEIPT"})
    assert response.status_code == 200
    assert (response.json()["status"], response.json()["doc_type"]) == ("QUEUED", "RECEIPT")
    assert env.viewer.get(f"/batches/{batch}/invoices").json()["total"] == 0
    env.run_jobs()
    body = detail(env.viewer)
    assert (body["status"], body["doc_type"]) == ("EXTRACTED", "RECEIPT")
    assert body["doc_type_source"] == "USER"
    after = row_counts(env.services.db)
    assert (after["invoices"], after["invoice_line_items"], after["receipts"]) == (0, 0, 1)
    with env.services.db.read() as session:
        assert set(session.scalars(select(FieldValue.entity_type))) == {"RECEIPT"}
    assert "DOCUMENT_TYPE_CHANGED" in [e.action for e in audit_entries(env.services.db)]

    for doc_type in ("UNKNOWN", "AUTO", None):
        response = env.reviewer.patch("/documents/1", json={"version": 4, "doc_type": doc_type})
        assert_error(response, 400, "VALIDATION_ERROR")


def test_changing_the_type_of_a_waiting_document_replaces_its_job(env: Env, batch: int) -> None:
    env.extractor.failures = [unavailable()]
    upload(env.reviewer, batch, ("a.pdf", pdf()))
    env.run_jobs()
    body = env.reviewer.patch("/documents/1", json={"version": 1, "doc_type": "RECEIPT"}).json()
    assert (body["job"]["id"], body["job"]["attempts"]) == (2, 0)
    assert env.viewer.get("/jobs/1").json()["status"] == "CANCELLED"
    assert env.run_jobs() == 1, "the old job must not run as well"
    assert detail(env.viewer)["doc_type"] == "RECEIPT"


# --- Spreadsheets (scenario 6 is in test_mappings.py) ---


def test_clear_table_is_imported_without_asking(env: Env, batch: int) -> None:
    upload(env.reviewer, batch, ("bank.csv", CLEAR_CSV))
    env.run_jobs()
    body = detail(env.viewer)
    assert (body["status"], body["doc_type"]) == ("EXTRACTED", "TRANSACTION_LISTING")
    assert (body["transaction_count"], body["import_report"]["imported"]) == (3, 3)
    assert (body["extraction"], body["fields"]) == (None, [])
    rows = env.viewer.get("/documents/1/transactions").json()["items"]
    assert rows[0].pop("id") > 0
    assert rows[0] == {
        "document_id": 1,
        "line_no": rows[0]["line_no"],
        "source_type": "TRANSACTION_LISTING",
        "txn_date": "2026-01-05",
        "value_date": None,
        "description": "Northwind INV-1",
        "reference": None,
        "direction": "DEBIT",
        "amount_minor": 10000,
        "amount": "100.00",
        "balance_minor": 90000,
        "balance": "900.00",
        "currency": "MYR",
        "was_corrected": False,
    }
    entry = audit_entries(env.services.db)[-1]
    assert (entry.action, entry.actor_type) == ("EXTRACTION_COMPLETED", "SYSTEM")
    assert '"imported":3' in str(entry.metadata_json)


@pytest.mark.parametrize(
    ("used_llm", "issues", "status"),
    [
        (False, (), "EXTRACTED"),
        (False, ("The balance is wrong.",), "NEEDS_REVIEW"),
        (True, (), "NEEDS_REVIEW"),
    ],
)
def test_pdf_statement(
    env: Env,
    batch: int,
    monkeypatch: pytest.MonkeyPatch,
    used_llm: bool,
    issues: tuple[str, ...],
    status: str,
) -> None:
    row = TransactionRow(1, "2026-01-05", "Northwind", "DEBIT", 10000, balance_minor=90000)
    result = StatementResult((row,), (SkippedRow(7, "no date"),), issues, used_llm)
    attempts = (attempt(),) if used_llm else ()

    def read(path: Path, pages: Any, order: Any, extractor: Any) -> Any:
        assert (path.is_file(), len(pages), extractor) == (True, 1, env.extractor)
        return result, attempts

    monkeypatch.setattr(processing, "read_statement", read)
    upload(env.reviewer, batch, ("bank.pdf", pdf()), doc_type="BANK_STATEMENT")
    env.run_jobs()
    body = detail(env.viewer)
    assert (body["status"], body["issues"]) == (status, list(issues))
    assert body["import_report"] == {"imported": 1, "skipped": [{"row": 7, "reason": "no date"}]}
    assert len(body["pages"]) == 1
    assert row_counts(env.services.db)["extraction_runs"] == len(attempts)
    items = env.viewer.get("/documents/1/transactions").json()["items"]
    assert [(item["amount"], item["balance"]) for item in items] == [("100.00", "900.00")]


def test_unclear_table_waits_for_the_columns(env: Env, batch: int) -> None:
    upload(env.reviewer, batch, ("bank.csv", UNCLEAR_CSV), doc_type="BANK_STATEMENT")
    env.run_jobs()
    body = detail(env.viewer)
    assert (body["status"], body["doc_type"]) == ("MAPPING_REQUIRED", "BANK_STATEMENT")
    assert batch_status(env.viewer, batch) == "OPEN"
    assert_error(verify(env.reviewer, body["version"]), 409, "INVALID_STATE_TRANSITION")


def test_file_without_a_table_fails(env: Env, batch: int) -> None:
    upload(env.reviewer, batch, ("notes.csv", table("just", "some", "words")))
    env.run_jobs()
    body = detail(env.viewer)
    assert (body["status"], body["error_code"]) == ("FAILED", "NO_TABLE_FOUND")


# --- Page images and deletion ---


def test_page_images_are_served_only_from_the_data_directory(
    env: Env, batch: int, tmp_path: Path
) -> None:
    upload(env.reviewer, batch, ("a.pdf", pdf()))
    env.run_jobs()
    response = env.viewer.get("/documents/1/pages/1/image")
    assert response.headers["content-type"] == "image/png"
    assert response.content.startswith(b"\x89PNG")
    assert_error(env.anonymous().get("/documents/1/pages/1/image"), 401, "NOT_AUTHENTICATED")
    for missing in ("/documents/1/pages/2/image", "/documents/9/pages/1/image"):
        assert_error(env.viewer.get(missing), 404, "NOT_FOUND")
    assert_error(env.viewer.get("/documents/1/pages/0/image"), 400, "VALIDATION_ERROR")

    (tmp_path / "outside.png").write_bytes(b"\x89PNG secret")
    for path in ("../outside.png", str(tmp_path / "outside.png"), "app.db"):
        with env.services.db.write() as session:
            session.execute(text("UPDATE document_pages SET image_path = :path"), {"path": path})
        assert_error(env.viewer.get("/documents/1/pages/1/image"), 404, "NOT_FOUND")


def test_deleting_removes_data_and_images(env: Env, batch: int) -> None:
    upload(env.reviewer, batch, ("a.pdf", pdf()), ("b.csv", CLEAR_CSV))
    env.run_jobs()
    row = env.viewer.get("/documents/2/transactions").json()["items"][0]
    env.reviewer.patch(
        "/documents/2/fields",
        json={"version": 2, "transactions": [{"id": row["id"], "description": "x"}]},
    )
    assert env.reviewer.delete("/documents/1").status_code == 204
    after = row_counts(env.services.db)
    assert (after["invoices"], after["field_values"]) == (0, 1)
    assert env.admin.delete(f"/batches/{batch}").status_code == 204
    assert set(row_counts(env.services.db).values()) == {0}
    assert files_under(env.data_dir / "files") == []
