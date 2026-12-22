"""Lists of invoices, receipts and transactions, and how many queries they need."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from sqlalchemy import event, text

from app.models import DocType
from conftest import Env
from fakes import INVOICE, RECEIPT_TEXT, record
from support import CLEAR_CSV, assert_error, detail, new_batch, pdf, table, upload


@pytest.fixture
def batch(env: Env) -> int:
    return new_batch(env.reviewer)


def add_invoice(env: Env, batch: int, width: int, **values: Any) -> None:
    env.extractor.results[DocType.INVOICE] = record(INVOICE | values)
    upload(env.reviewer, batch, (f"inv{width}.pdf", pdf(width=width)), doc_type="INVOICE")
    env.run_jobs()


def items(env: Env, path: str, **params: Any) -> list[dict[str, Any]]:
    response = env.viewer.get(path, params=params)
    assert response.status_code == 200, response.text
    found: list[dict[str, Any]] = response.json()["items"]
    return found


def test_invoices(env: Env, batch: int) -> None:
    add_invoice(env, batch, 201, invoice_number="INV_1", supplier_name="50% Off Ltd")
    add_invoice(env, batch, 202, invoice_number="INVX1", supplier_name="Contoso", total=None)
    add_invoice(env, new_batch(env.reviewer), 203)
    url = f"/batches/{batch}/invoices"
    assert items(env, url)[1] == {
        "id": 1,
        "document_id": 1,
        "filename": "inv201.pdf",
        "document_status": "EXTRACTED",
        "invoice_number": "INV_1",
        "supplier_name": "50% Off Ltd",
        "invoice_date": "2026-01-08",
        "due_date": None,
        "currency": "MYR",
        "total_minor": 108000,
        "total": "1080.00",
        "reconciliation_status": "UNMATCHED",
        "allocated_minor": 0,
        "allocated": "0.00",
        "outstanding_minor": 108000,
        "outstanding": "1080.00",
        "confidence": None,
    }

    def numbers(**params: Any) -> list[str]:
        return [item["invoice_number"] for item in items(env, url, **params)]

    assert numbers() == ["INVX1", "INV_1"]
    assert numbers(q="inv_") == ["INV_1"]
    assert numbers(q="%") == ["INV_1"]
    assert numbers(q="contoso") == ["INVX1"]
    assert numbers(page=2, page_size=1) == ["INV_1"]
    assert items(env, url)[0]["total"] is None
    assert env.viewer.get(url).json()["total"] == 2


def test_receipts(env: Env, batch: int) -> None:
    env.reader.text = RECEIPT_TEXT
    upload(env.reviewer, batch, ("r.pdf", pdf()))
    env.run_jobs()
    url = f"/batches/{batch}/receipts"
    assert items(env, url) == [
        {
            "id": 1,
            "document_id": 1,
            "filename": "r.pdf",
            "document_status": "EXTRACTED",
            "receipt_number": "R-7",
            "payee_name": "Northwind Supplies Ltd.",
            "payment_date": "2026-01-20",
            "currency": "MYR",
            "amount_minor": 5000,
            "amount": "50.00",
            "reconciliation_status": "UNMATCHED",
            "confidence": None,
        }
    ]
    assert len(items(env, url, q="northwind")) == len(items(env, url, q="r-7")) == 1
    assert items(env, url, q="_") == []


def test_transactions(env: Env, batch: int) -> None:
    later = table("Date,Description,Debit,Credit,Balance", "2026-01-01,100% cotton,5.00,,1.00")
    upload(env.reviewer, batch, ("a.csv", CLEAR_CSV), doc_type="BANK_STATEMENT")
    upload(env.reviewer, batch, ("b.csv", later))
    env.run_jobs()
    url = f"/batches/{batch}/transactions"

    def descriptions(**params: Any) -> list[str]:
        return [item["description"] for item in items(env, url, **params)]

    everything = ["100% cotton", "Northwind INV-1", "Customer deposit", "Bank fee"]
    assert descriptions() == everything, "by date, not by file"
    assert items(env, url)[0]["filename"] == "b.csv"
    paged = [descriptions(page=page, page_size=1)[0] for page in range(1, 5)]
    assert paged == everything
    assert descriptions(direction="CREDIT") == ["Customer deposit"]
    assert descriptions(source_type="TRANSACTION_LISTING") == ["100% cotton"]
    assert descriptions(q="%") == ["100% cotton"]
    assert descriptions(q="NORTHWIND", direction="DEBIT") == ["Northwind INV-1"]
    for bad in ({"direction": "UP"}, {"source_type": "INVOICE"}):
        assert_error(env.viewer.get(url, params=bad), 400, "VALIDATION_ERROR")

    number = items(env, url)[1]["id"]
    env.reviewer.patch(
        "/documents/1/fields",
        json={"version": 2, "transactions": [{"id": number, "reference": "A1"}]},
    )
    assert [item["was_corrected"] for item in items(env, url)] == [False, True, False, False]
    assert descriptions(q="a1") == ["Northwind INV-1"]


@pytest.mark.parametrize("kind", ["invoices", "receipts", "transactions", "documents"])
def test_lists_of_an_unknown_batch(env: Env, kind: str) -> None:
    assert_error(env.viewer.get(f"/batches/99/{kind}"), 404, "NOT_FOUND")
    assert_error(env.viewer.get("/documents/99/transactions"), 404, "NOT_FOUND")


@contextmanager
def counted(env: Env) -> Iterator[list[str]]:
    statements: list[str] = []

    def note(_c: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    engine = env.services.db._engine
    event.listen(engine, "before_cursor_execute", note)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", note)


def test_number_of_queries_does_not_depend_on_the_number_of_rows(env: Env, batch: int) -> None:
    def queries() -> dict[str, int]:
        paths = [f"/batches/{batch}/{kind}" for kind in ("invoices", "transactions", "documents")]
        result = {}
        for path in ["/batches", "/documents/1", "/documents/2/transactions", *paths]:
            with counted(env) as statements:
                assert env.viewer.get(path, params={"page_size": 200}).status_code == 200
            result[path] = len(statements)
        return result

    add_invoice(env, batch, 201)
    upload(env.reviewer, batch, ("a.csv", CLEAR_CSV))
    env.run_jobs()
    few = queries()
    for width in range(210, 218):
        add_invoice(env, batch, width)
    rows = [f"2026-01-05,Row {number},1.00,," for number in range(150)]
    upload(env.reviewer, batch, ("b.csv", table("Date,Description,Debit,Credit,Balance", *rows)))
    env.run_jobs()
    with env.services.db.write() as session:  # Give every document in the list a job as well.
        session.execute(text("UPDATE jobs SET status = 'QUEUED'"))
    assert queries() == few
    assert max(few.values()) <= 15
    assert detail(env.viewer)["job"]["status"] == "QUEUED"
