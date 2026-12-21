"""Matching spreadsheet columns and saved profiles (specification 13.3, scenario 6)."""

import io
import json
from typing import Any

import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import text

from conftest import Env
from support import (
    CLEAR_CSV,
    UNCLEAR_CSV,
    assert_error,
    audit_entries,
    detail,
    files_under,
    new_batch,
    pdf,
    reprocess,
    row_counts,
    table,
    upload,
    verify,
)

COLUMNS = {"txn_date": "Col A", "description": "Col B", "amount": "Col C"}


@pytest.fixture
def batch(env: Env) -> int:
    return new_batch(env.reviewer)


@pytest.fixture
def unclear(env: Env, batch: int) -> int:
    """Document 1 waits for its columns. Returns its version."""
    upload(env.reviewer, batch, ("bank.csv", UNCLEAR_CSV), doc_type="BANK_STATEMENT")
    env.run_jobs()
    body = detail(env.viewer)
    assert body["status"] == "MAPPING_REQUIRED"
    return int(body["version"])


def confirm(env: Env, version: int, document: int = 1, **changes: Any) -> Any:
    sheet = env.viewer.get(f"/documents/{document}/mapping").json()["sheet"]
    body = {
        "version": version,
        "sheet": sheet,
        "columns": COLUMNS,
        "date_format": "%Y-%m-%d",
        "amount_style": "SIGNED",
        "negative_is_debit": True,
    }
    return env.reviewer.put(f"/documents/{document}/mapping", json=body | changes)


def workbook(**sheets: list[list[Any]]) -> bytes:
    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()


def test_what_the_mapping_page_needs(env: Env, unclear: int) -> None:
    body = env.viewer.get("/documents/1/mapping").json()
    assert body["headers"] == ["Col A", "Col B", "Col C"]
    assert (body["sheets"], body["header_row"]) == ([body["sheet"]], 1)
    assert body["preview"][0] == {"row": 2, "cells": ["2026-01-05", "Northwind", "100.00"]}
    assert body["profile_name"] is None
    assert body["unclear"]
    error = assert_error(
        env.viewer.get("/documents/1/mapping", params={"sheet": "Nope"}), 400, "VALIDATION_ERROR"
    )
    assert error["details"][0]["field"] == "sheet"


def test_confirming_imports_the_rows(env: Env, unclear: int) -> None:
    response = confirm(env, unclear)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["status"], body["version"]) == ("EXTRACTED", unclear + 1)
    assert (body["transaction_count"], body["import_report"]["imported"]) == (2, 2)
    rows = env.viewer.get("/documents/1/transactions").json()["items"]
    assert [(row["direction"], row["amount"]) for row in rows] == [
        ("CREDIT", "100.00"),
        ("DEBIT", "2.50"),
    ]
    assert {row["source_type"] for row in rows} == {"BANK_STATEMENT"}
    entry = audit_entries(env.services.db)[-1]
    assert (entry.action, entry.actor_user_id) == ("MAPPING_CONFIRMED", 2)
    assert json.loads(entry.after_json or "")["columns"] == COLUMNS

    # The page shows what is in use, and importing again replaces the rows.
    assert env.viewer.get("/documents/1/mapping").json()["columns"] == COLUMNS
    verified = verify(env.reviewer, body["version"]).json()
    again = confirm(env, verified["version"], negative_is_debit=False).json()
    assert (again["status"], again["verified_by"]) == ("EXTRACTED", None)
    rows = env.viewer.get("/documents/1/transactions").json()["items"]
    assert [row["direction"] for row in rows] == ["DEBIT", "CREDIT"]
    assert row_counts(env.services.db)["bank_transactions"] == 2


def test_importing_again_discards_corrections(env: Env, unclear: int) -> None:
    version = confirm(env, unclear).json()["version"]
    row = env.viewer.get("/documents/1/transactions").json()["items"][0]
    change = {"version": version, "transactions": [{"id": row["id"], "description": "x"}]}
    env.reviewer.patch("/documents/1/fields", json=change)
    confirm(env, version + 1)
    rows = env.viewer.get("/documents/1/transactions").json()["items"]
    assert not any(row["was_corrected"] for row in rows)
    assert row_counts(env.services.db)["field_values"] == 0


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"columns": {"txn_date": "Col A", "description": "Col B"}}, "columns.amount"),
        ({"columns": COLUMNS | {"amount": ""}}, "columns.amount"),
        ({"columns": COLUMNS | {"amount": "Col Z"}}, "columns.amount"),
        ({"columns": COLUMNS | {"amount": "Col B"}}, "columns.amount"),
        ({"columns": COLUMNS | {"nonsense": "Col A"}}, "columns.nonsense"),
        ({"amount_style": "AMOUNT_PLUS_TYPE"}, "columns.type"),
        ({"date_format": "%c"}, "date_format"),
        ({"amount_style": "OTHER"}, "amount_style"),
        ({"sheet": "Other"}, "sheet"),
        ({"columns": COLUMNS | {"txn_date": "Col B", "description": "Col A"}}, "columns"),
        ({"save_as_profile": " "}, "save_as_profile"),
    ],
)
def test_invalid_mappings_import_nothing(
    env: Env, unclear: int, changes: dict[str, Any], field: str
) -> None:
    error = assert_error(confirm(env, unclear, **changes), 400, "VALIDATION_ERROR")
    assert field in [item["field"] for item in error["details"]]
    assert detail(env.viewer)["status"] == "MAPPING_REQUIRED"


def test_choices_for_another_amount_style_are_ignored(env: Env, unclear: int) -> None:
    columns = COLUMNS | {"debit": "Col C", "credit": "Col Z", "reference": ""}
    assert confirm(env, unclear, columns=columns).status_code == 200


def test_saved_profile_is_applied_without_asking(env: Env, batch: int, unclear: int) -> None:
    assert confirm(env, unclear, save_as_profile="My bank").status_code == 200
    # The same columns, in another order and spelling.
    february = table("COL C,col a,Col B", "-7.00,2026-02-01,Rent")
    upload(env.reviewer, batch, ("feb.csv", february))
    env.run_jobs()
    body = detail(env.viewer, 2)
    assert (body["status"], body["transaction_count"]) == ("EXTRACTED", 1)
    row = env.viewer.get("/documents/2/transactions").json()["items"][0]
    assert (row["txn_date"], row["description"], row["amount"]) == ("2026-02-01", "Rent", "7.00")
    assert row["direction"] == "DEBIT"
    assert '"profile_name":"My bank"' in str(audit_entries(env.services.db)[-1].metadata_json)
    mapping = env.viewer.get("/documents/2/mapping").json()
    assert (mapping["profile_name"], mapping["columns"]["amount"]) == ("My bank", "COL C")

    version = body["version"]
    for name in ("My bank", "MY BANK"):
        error = assert_error(
            confirm(env, version, 2, columns=mapping["columns"], save_as_profile=name),
            400,
            "VALIDATION_ERROR",
        )
        assert error["details"][0]["field"] == "save_as_profile"
    assert detail(env.viewer, 2)["version"] == version, "nothing was imported either"


def test_confirmed_columns_survive_processing_again(env: Env, unclear: int) -> None:
    version = confirm(env, unclear).json()["version"]
    reprocess(env.reviewer, version)
    env.run_jobs()
    body = detail(env.viewer)
    assert (body["status"], body["transaction_count"]) == ("EXTRACTED", 2)
    response = env.reviewer.patch(
        "/documents/1", json={"version": body["version"], "doc_type": "TRANSACTION_LISTING"}
    )
    assert response.status_code == 200
    env.run_jobs()
    rows = env.viewer.get("/documents/1/transactions").json()["items"]
    assert {row["source_type"] for row in rows} == {"TRANSACTION_LISTING"}
    refused = env.reviewer.patch(
        "/documents/1", json={"version": body["version"] + 2, "doc_type": "INVOICE"}
    )
    assert_error(refused, 400, "VALIDATION_ERROR")


def test_skipped_rows_are_reported(env: Env, batch: int) -> None:
    content = CLEAR_CSV + b"not a date,Oops,1.00,,1.00\n"
    upload(env.reviewer, batch, ("bank.csv", content))
    env.run_jobs()
    report = detail(env.viewer)["import_report"]
    assert report["imported"] == 3
    assert [row["row"] for row in report["skipped"]] == [5]
    assert report["skipped"][0]["reason"]


def test_workbook_with_several_sheets(env: Env, batch: int) -> None:
    header = ["Date", "Description", "Debit", "Credit", "Balance"]
    content = workbook(
        January=[header, ["2026-01-05", "Rent", "10.00", None, "90.00"]],
        February=[header, ["2026-02-05", "Rent", "10.00", None, "80.00"]],
    )
    upload(env.reviewer, batch, ("year.xlsx", content))
    env.run_jobs()
    body = detail(env.viewer)
    assert (body["status"], body["transaction_count"]) == ("NEEDS_REVIEW", 1)
    assert any("February" in issue for issue in body["issues"])
    mapping = env.viewer.get("/documents/1/mapping", params={"sheet": "February"}).json()
    assert mapping["sheets"] == ["January", "February"]
    assert mapping["preview"][0]["cells"][0] == "2026-02-05"


def test_only_spreadsheets_have_columns(env: Env, batch: int) -> None:
    upload(env.reviewer, batch, ("a.pdf", pdf()))
    env.run_jobs()
    assert_error(env.viewer.get("/documents/1/mapping"), 409, "INVALID_STATE_TRANSITION")
    body = {
        "version": 2,
        "sheet": "x",
        "columns": COLUMNS,
        "date_format": "%Y-%m-%d",
        "amount_style": "SIGNED",
    }
    response = env.reviewer.put("/documents/1/mapping", json=body)
    assert_error(response, 409, "INVALID_STATE_TRANSITION")


def test_mapping_needs_a_fresh_version_and_the_file(env: Env, unclear: int) -> None:
    assert_error(confirm(env, unclear + 1), 409, "INVALID_STATE_TRANSITION")
    assert confirm(env, unclear).status_code == 200
    assert_error(confirm(env, unclear), 409, "INVALID_STATE_TRANSITION")
    files_under(env.data_dir / "files")[0].unlink()
    assert_error(env.viewer.get("/documents/1/mapping"), 404, "NOT_FOUND")


def test_file_without_a_table_has_no_mapping(env: Env, batch: int) -> None:
    upload(env.reviewer, batch, ("notes.csv", table("just", "some", "words")))
    env.run_jobs()
    assert_error(env.viewer.get("/documents/1/mapping"), 409, "INVALID_STATE_TRANSITION")


def test_damaged_profile_is_ignored(env: Env, batch: int, unclear: int) -> None:
    confirm(env, unclear, save_as_profile="My bank")
    with env.services.db.write() as session:
        session.execute(
            text('UPDATE column_mapping_profiles SET mapping_json = \'{"txn_date": "Gone"}\'')
        )
    upload(env.reviewer, batch, ("feb.csv", UNCLEAR_CSV + b"2026-01-09,More,1.00\n"))
    env.run_jobs()
    assert detail(env.viewer, 2)["status"] == "MAPPING_REQUIRED"


def test_hidden_sheets_are_mentioned(env: Env) -> None:
    rows = [["Date", "Description", "Debit", "Credit"], ["2026-01-05", "Payment", 60.5, None]]
    book = load_workbook(io.BytesIO(workbook(Main=rows, Secret=rows)))
    book["Secret"].sheet_state = "hidden"
    content = io.BytesIO()
    book.save(content)
    upload(env.reviewer, new_batch(env.reviewer), ("bank.xlsx", content.getvalue()))
    env.run_jobs()
    body = env.viewer.get("/documents/1").json()
    assert body["status"] == "NEEDS_REVIEW"
    assert body["issues"] == ["Hidden sheets were not imported: Secret."]
