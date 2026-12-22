"""Excel and PDF exports through the API: who may, what they contain, what happens on failure."""

import hashlib
import io
import json
from decimal import Decimal
from typing import Any

import pdfplumber
import pytest
from openpyxl import load_workbook

from app.models import ExportFormat
from app.services import exports as export_service
from app.services.events import Change
from app.services.file_store import FileStore
from app.services.job_queue import EXPORT_JOBS
from conftest import Env
from support import (
    NewInvoice,
    NewLine,
    assert_error,
    audit_entries,
    chain_status,
    files_under,
    listed,
    matches,
    new_batch,
    run_matching,
    seed,
    summary,
)

UNMATCHED = {"reconciliation_status": ["UNMATCHED", "SUGGESTED", "PARTIALLY_MATCHED"]}


@pytest.fixture
def batch(env: Env) -> int:
    return new_batch(env.reviewer, name="January =1+1")


def run_exports(env: Env) -> int:
    count = 0
    while env.services.export_worker.run_one():
        count += 1
    return count


def request(env: Env, batch: int, export_format: str = "XLSX") -> dict[str, Any]:
    response = env.reviewer.post(f"/batches/{batch}/exports", json={"format": export_format})
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


def export(env: Env, batch: int, export_format: str = "XLSX") -> tuple[dict[str, Any], bytes]:
    created = request(env, batch, export_format)
    assert run_exports(env) == 1
    found = env.viewer.get(f"/exports/{created['id']}").json()
    assert found["status"] == "READY", found
    response = env.viewer.get(f"/exports/{created['id']}/download")
    assert response.status_code == 200, response.text
    return found, response.content


def reconciliation_data(env: Env, batch: int) -> None:
    """A match, a suggestion, unpaid invoices, unexplained payments and open exceptions."""
    seed(
        env.services.db,
        batch,
        [
            NewInvoice(),
            NewInvoice(number="INV-2002", total=70_000),
            NewInvoice(number="=1+1", supplier="@SUM(A1)", total=1_234_56),
        ],
        [
            NewLine(reference="INV-1001"),
            NewLine(amount=69_000, reference="INV-2002"),
            NewLine(amount=5_000_00, description='=HYPERLINK("http://x","y")'),
        ],
    )
    run_matching(env, batch)


def rows(book: Any, name: str) -> list[dict[str, Any]]:
    header, *body = list(book[name].iter_rows(values_only=True))
    return [dict(zip(header, row, strict=True)) for row in body]


def amount(minor: int | None) -> Any:
    return None if minor is None else pytest.approx(float(Decimal(minor) / 100))


# --- Requests and roles ---


def test_an_export_from_request_to_download(env: Env, batch: int) -> None:
    assert_error(
        env.viewer.post(f"/batches/{batch}/exports", json={"format": "XLSX"}), 403, "FORBIDDEN"
    )
    created = request(env, batch)
    assert created["status"] == "PENDING"
    assert created["created_by"]["display_name"] == "Reviewer User"
    assert (created["finished_at"], created["error_message"], created["file_size_bytes"]) == (
        None,
        None,
        None,
    )
    assert_error(
        env.viewer.get(f"/exports/{created['id']}/download"), 409, "INVALID_STATE_TRANSITION"
    )
    assert run_exports(env) == 1

    ready = env.viewer.get(f"/exports/{created['id']}").json()
    assert ready["status"] == "READY"
    assert ready["finished_at"] is not None
    response = env.viewer.get(f"/exports/{created['id']}/download")
    assert response.status_code == 200
    assert response.headers["content-disposition"] == (
        f'attachment; filename="documatch-{batch}-{created["id"]}.xlsx"'
    )
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert ready["file_size_bytes"] == len(response.content)
    assert [path.name for path in files_under(env.data_dir / "exports")] == [
        f"{created['id']}.xlsx"
    ]

    requested, generated = [
        entry for entry in audit_entries(env.services.db) if entry.entity_type == "export"
    ]
    assert (requested.action, requested.actor_type, requested.actor_user_id) == (
        "EXPORT_REQUESTED",
        "USER",
        2,
    )
    assert (generated.action, generated.actor_type, generated.actor_user_id) == (
        "EXPORT_GENERATED",
        "USER",
        2,
    )
    metadata = env.admin.get("/audit", params={"action": "EXPORT_GENERATED"}).json()["items"][0]
    assert metadata["metadata"]["format"] == "XLSX"
    assert metadata["metadata"]["bytes"] == len(response.content)
    assert metadata["metadata"]["sha256"] == hashlib.sha256(response.content).hexdigest()
    assert chain_status(env.services.db).valid


def test_admins_export_too_and_lists_are_newest_first(env: Env, batch: int) -> None:
    first = request(env, batch, "PDF")
    response = env.admin.post(f"/batches/{batch}/exports", json={"format": "XLSX"})
    assert response.status_code == 202, response.text
    second = response.json()
    page = env.viewer.get(f"/batches/{batch}/exports", params={"page_size": 1}).json()
    assert (page["total"], [item["id"] for item in page["items"]]) == (2, [second["id"]])
    assert [item["id"] for item in listed(env.viewer, f"/batches/{batch}/exports")] == [
        second["id"],
        first["id"],
    ]
    run_exports(env)
    pdf = env.viewer.get(f"/exports/{first['id']}/download")
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["content-disposition"].endswith(f'-{first["id"]}.pdf"')


def test_unknown_batches_and_exports(env: Env, batch: int) -> None:
    assert_error(
        env.reviewer.post("/batches/999/exports", json={"format": "PDF"}), 404, "NOT_FOUND"
    )
    assert_error(env.viewer.get("/batches/999/exports"), 404, "NOT_FOUND")
    assert_error(env.viewer.get("/exports/999"), 404, "NOT_FOUND")
    assert_error(env.viewer.get("/exports/999/download"), 404, "NOT_FOUND")
    assert_error(env.viewer.get("/exports/0"), 400, "VALIDATION_ERROR")
    for body in ({"format": "CSV"}, {}, {"format": "PDF", "path": "../x"}):
        assert_error(
            env.reviewer.post(f"/batches/{batch}/exports", json=body), 400, "VALIDATION_ERROR"
        )
    assert_error(env.anonymous().get(f"/batches/{batch}/exports"), 401, "NOT_AUTHENTICATED")


def test_a_closed_batch_can_be_exported(env: Env, batch: int) -> None:
    reconciliation_data(env, batch)
    open_exceptions = summary(env.viewer, batch)["exceptions"]["open"]
    assert open_exceptions > 0
    response = env.reviewer.post(
        f"/batches/{batch}/close", json={"acknowledge_open_exceptions": True}
    )
    assert response.status_code == 200, response.text
    _, data = export(env, batch, "PDF")
    with pdfplumber.open(io.BytesIO(data)) as document:
        text = "\n".join(page.extract_text() or "" for page in document.pages)
    assert f"This batch was closed with {open_exceptions} open exceptions." in text
    assert env.viewer.get(f"/batches/{batch}").json()["status"] == "CLOSED"


# --- Independence from matching ---


def test_exports_and_matching_do_not_wait_for_each_other(env: Env, batch: int) -> None:
    seed(env.services.db, batch, [NewInvoice()], [NewLine(reference="INV-1001")])
    request(env, batch)
    assert env.viewer.get(f"/batches/{batch}").json()["status"] == "OPEN"
    started = env.reviewer.post(f"/batches/{batch}/matching-runs")
    assert started.status_code == 202, started.text
    # Matching is queued and has not run: the export goes ahead all the same.
    request(env, batch, "PDF")
    assert run_exports(env) == 2
    assert {item["status"] for item in listed(env.viewer, f"/batches/{batch}/exports")} == {"READY"}
    assert env.run_jobs() == 1
    assert matches(env.viewer, batch)[0]["status"] == "AUTO_MATCHED"
    assert env.viewer.get(f"/batches/{batch}").json()["status"] == "READY_FOR_REVIEW"


def test_export_changes_are_announced(env: Env, batch: int) -> None:
    published: list[Change] = []
    env.services.events.publish = published.append  # type: ignore[method-assign]
    request(env, batch)
    assert Change(batch) in published
    published.clear()
    run_exports(env)
    assert Change(batch) in published


# --- Content ---


def test_the_workbook_lists_what_the_api_reports(env: Env, batch: int) -> None:
    reconciliation_data(env, batch)
    suggested = next(item for item in matches(env.viewer, batch) if item["status"] == "SUGGESTED")
    approved = env.reviewer.post(
        f"/matches/{suggested['id']}/approve", json={"note": "Bank fee deducted"}
    )
    assert approved.status_code == 200, approved.text
    _, data = export(env, batch)
    book = load_workbook(io.BytesIO(data))

    figures = summary(env.viewer, batch)
    found = {(row["Section"], row["Item"]): row["Value"] for row in rows(book, "Summary")}
    assert found["Report", "Generated by"] == "Reviewer User"
    assert found["Report", "Batch"] == "January =1+1"
    assert found["Report", "Batch ID"] == batch
    assert found["Invoices", "Total"] == figures["invoices"]["total"]
    assert found["Invoices", "Reconciled"] == figures["invoices"]["reconciled"]
    assert found["Invoices", "Unmatched"] == figures["invoices"]["unmatched"]
    assert found["Invoices", "Total amount"] == amount(figures["invoices"]["total_minor"])
    assert found["Invoices", "Reconciled amount"] == amount(figures["invoices"]["reconciled_minor"])
    assert found["Transactions", "Unmatched debits"] == figures["transactions"]["unmatched_debits"]
    assert found["Matches", "Automatic"] == figures["matches"]["auto_matched"]
    assert found["Matches", "Approved"] == figures["matches"]["approved"] == 1
    assert found["Exceptions", "Open"] == figures["exceptions"]["open"]

    allocating = matches(env.viewer, batch, status=["AUTO_MATCHED", "APPROVED"])
    assert len(allocating) == 2
    assert [
        (
            row["Match ID"],
            row["Status"],
            row["Invoice number"],
            row["Payment date"].date().isoformat(),
            row["Amount allocated"],
        )
        for row in rows(book, "Matched")
    ] == [
        (
            item["id"],
            item["status"],
            item["invoices"][0]["invoice_number"],
            item["transactions"][0]["txn_date"],
            amount(item["transactions"][0]["allocated_here_minor"]),
        )
        for item in allocating
    ]

    invoices = listed(env.viewer, f"/batches/{batch}/invoices", **UNMATCHED)
    assert invoices
    assert [
        (row["Invoice ID"], row["Status"], row["Total"], row["Outstanding"])
        for row in rows(book, "Unmatched Invoices")
    ] == [
        (
            item["id"],
            item["reconciliation_status"],
            amount(item["total_minor"]),
            amount(item["outstanding_minor"]),
        )
        for item in invoices
    ]
    lines = listed(env.viewer, f"/batches/{batch}/transactions", **UNMATCHED)
    assert lines
    assert [
        (row["Transaction ID"], row["Status"], row["Amount"])
        for row in rows(book, "Unmatched Transactions")
    ] == [
        (item["id"], item["reconciliation_status"], amount(item["amount_minor"])) for item in lines
    ]
    exceptions = listed(env.viewer, f"/batches/{batch}/exceptions")
    assert [(row["Exception ID"], row["Status"]) for row in rows(book, "Exceptions")] == [
        (item["id"], item["status"]) for item in exceptions
    ]
    # The audit trail is the batch's log at the moment of the export, oldest first.
    trail = [row["Entry ID"] for row in rows(book, "Audit Trail")]
    logged = listed(env.viewer, "/audit", batch_id=batch)[::-1]
    assert trail == [entry["id"] for entry in logged[: len(trail)]]
    assert [entry["action"] for entry in logged[len(trail) :]] == ["EXPORT_GENERATED"]

    # Text that a spreadsheet would run stays text; amounts stay numbers.
    formula_invoice = next(
        row for row in rows(book, "Unmatched Invoices") if row["Invoice number"] == "'=1+1"
    )
    assert formula_invoice["Supplier"] == "'@SUM(A1)"
    assert formula_invoice["Total"] == amount(1_234_56)
    assert any(
        row["Description"] == '\'=HYPERLINK("http://x","y")'
        for row in rows(book, "Unmatched Transactions")
    )
    for sheet in book.worksheets:
        assert all(cell.data_type != "f" for row in sheet.iter_rows() for cell in row)


def test_the_pdf_shows_the_dashboard_figures(env: Env, batch: int) -> None:
    reconciliation_data(env, batch)
    _, data = export(env, batch, "PDF")
    figures = summary(env.viewer, batch)
    with pdfplumber.open(io.BytesIO(data)) as document:
        pages = [page.extract_text() or "" for page in document.pages]
        tiles = {
            " ".join((cell or "").split())
            for row in document.pages[0].extract_tables()[0]
            for cell in row
        }
    text = "\n".join(pages)
    assert "Reconciliation report: January =1+1" in text
    assert "Currency MYR" in text
    total = Decimal(figures["invoices"]["total_minor"]) / 100
    assert f"{total:,.2f}" in text
    invoices = listed(env.viewer, f"/batches/{batch}/invoices", **UNMATCHED)
    assert f"Invoices not reconciled ({len(invoices)})" in text
    # The tiles count as the dashboard does: unmatched or partly paid.
    open_invoices = figures["invoices"]["unmatched"] + figures["invoices"]["partially_matched"]
    assert open_invoices == sum(
        item["reconciliation_status"] in {"UNMATCHED", "PARTIALLY_MATCHED"} for item in invoices
    )
    assert f"Invoices unmatched or partly paid {open_invoices}" in tiles
    lines = figures["transactions"]
    open_lines = lines["unmatched_debits"] + lines["partially_matched"]
    assert f"Payments unmatched or partly used {open_lines}" in tiles
    exceptions = listed(env.viewer, f"/batches/{batch}/exceptions")
    assert f"Exceptions ({figures['exceptions']['open']} open, 0 decided)" in text
    assert all(item["rule_code"] in text for item in exceptions)
    assert "by Reviewer User" in text
    assert "Generated by DocuMatch AI on" in pages[-1]
    assert f"Page {len(pages)}" in pages[-1]


# --- Failures (E22) ---


def test_a_failed_build_leaves_no_file_and_can_be_retried(
    env: Env, batch: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_: Any) -> bytes:
        raise RuntimeError("layout exploded")

    monkeypatch.setitem(export_service.BUILDERS, ExportFormat.XLSX, broken)
    created = request(env, batch)
    run_exports(env)
    failed = env.viewer.get(f"/exports/{created['id']}").json()
    assert failed["status"] == "FAILED"
    assert failed["error_message"].startswith("The report could not be generated. Try again")
    assert failed["finished_at"] is not None
    assert failed["file_size_bytes"] is None
    error = assert_error(
        env.viewer.get(f"/exports/{created['id']}/download"), 409, "INVALID_STATE_TRANSITION"
    )
    assert "failed" in error["message"]
    assert files_under(env.data_dir / "exports") == []
    assert files_under(env.data_dir / "tmp") == []
    entry = [item for item in audit_entries(env.services.db) if item.action == "EXPORT_FAILED"]
    assert [(item.actor_type, item.entity_id) for item in entry] == [("SYSTEM", created["id"])]
    job = env.viewer.get(f"/batches/{batch}").json()
    assert job["status"] == "OPEN"

    monkeypatch.undo()
    retried, data = export(env, batch)
    assert retried["id"] != created["id"]
    assert load_workbook(io.BytesIO(data)).sheetnames[0] == "Summary"
    assert chain_status(env.services.db).valid


def test_a_full_disk_fails_the_export_cleanly(
    env: Env, batch: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(FileStore, "place_export", full)
    created = request(env, batch, "PDF")
    run_exports(env)
    failed = env.viewer.get(f"/exports/{created['id']}").json()
    assert failed["status"] == "FAILED"
    assert "free disk space" in failed["error_message"]
    assert files_under(env.data_dir / "exports") == []
    assert files_under(env.data_dir / "tmp") == []


def test_a_cancelled_export_job_fails_the_export(env: Env, batch: int) -> None:
    created = request(env, batch)
    [job] = [
        entry
        for entry in audit_entries(env.services.db)
        if entry.action == "EXPORT_REQUESTED" and entry.entity_id == created["id"]
    ]
    job_id = json.loads(job.metadata_json or "{}")["job_id"]
    assert env.reviewer.post(f"/jobs/{job_id}/cancel").status_code == 200
    assert run_exports(env) == 0
    failed = env.viewer.get(f"/exports/{created['id']}").json()
    assert failed["status"] == "FAILED"
    assert "cancelled" in failed["error_message"]


# --- Deleting the batch ---


def test_deleting_the_batch_removes_its_exports(env: Env, batch: int) -> None:
    ready, _ = export(env, batch)
    waiting = request(env, batch, "PDF")
    assert files_under(env.data_dir / "exports")
    assert env.admin.delete(f"/batches/{batch}").status_code == 204
    assert not (env.data_dir / "exports" / str(batch)).exists()
    assert_error(env.viewer.get(f"/exports/{ready['id']}"), 404, "NOT_FOUND")
    # The job of the export that was still waiting finds nothing to do.
    assert run_exports(env) == 0
    assert_error(env.viewer.get(f"/exports/{waiting['id']}"), 404, "NOT_FOUND")
    assert files_under(env.data_dir / "exports") == []
    assert chain_status(env.services.db).valid


# --- Restarts ---


def test_an_export_interrupted_by_a_restart_is_made_again(env: Env, batch: int) -> None:
    created = request(env, batch)
    claimed = env.services.queue.claim(EXPORT_JOBS)
    assert claimed is not None
    # The application stopped here; at the next start the job is queued again.
    env.services.queue.recover()
    assert env.viewer.get(f"/exports/{created['id']}").json()["status"] == "PENDING"
    assert run_exports(env) == 1
    assert env.viewer.get(f"/exports/{created['id']}").json()["status"] == "READY"


def test_leftover_files_are_removed_at_start(env: Env, batch: int) -> None:
    ready, _ = export(env, batch)
    stray = env.data_dir / "exports" / "999" / "1.pdf"
    stray.parent.mkdir(parents=True)
    stray.write_bytes(b"from a deleted batch")
    half = env.data_dir / "tmp" / "export-0123"
    half.write_bytes(b"half written")
    env.services.exports.recover_files()
    assert not stray.parent.exists()
    assert not half.exists()
    assert env.viewer.get(f"/exports/{ready['id']}/download").status_code == 200
