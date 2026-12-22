"""Shared builders. Every document here is generated, so no binary fixtures are needed."""

import io
import itertools
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select, text

from app.config import Settings
from app.db import Database
from app.models import AuditEntry, BankTransaction, Document, Invoice
from app.pipelines.normalise import identifier, party_name
from app.services.audit import ChainStatus, verify_chain

API = "/api/v1"
CSRF = {"X-Requested-With": "documatch"}
PASSWORD = "correct horse battery"

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
WORKBOOK_TYPE = f"{XLSX_MIME}.main+xml"
CONTENT_TYPES = (
    '<?xml version="1.0"?><Types><Override PartName="/xl/workbook.xml" '
    f'ContentType="{WORKBOOK_TYPE}"/></Types>'
)

Upload = tuple[str, bytes]


def make_settings(data_dir: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "data_dir": data_dir,
        "session_secret": "test-secret-" * 4,
        "ollama_base_url": "http://127.0.0.1:9",
        "log_level": "WARNING",
        # Tests run jobs step by step with Env.run_jobs.
        "job_workers": 0,
    }
    return Settings(_env_file=None, **(values | overrides))


def new_client(app: FastAPI) -> TestClient:
    """A separate browser: its own cookies, on an application that is already running."""
    return TestClient(app, headers=CSRF, base_url="http://testserver" + API)


def pdf(pages: int = 1, width: int = 200) -> bytes:
    """Vary ``width`` to get different content."""
    document = pdfium.PdfDocument.new()
    for _ in range(pages):
        document.new_page(width, 200)
    output = io.BytesIO()
    document.save(output)
    document.close()
    return output.getvalue()


def encrypted_pdf() -> bytes:
    """Keys that no password matches, which PDFium reports as "password required"."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>",
        b"<< /Filter /Standard /V 1 /R 2 /P -4 /O <%s> /U <%s> >>" % (b"41" * 32, b"42" * 32),
    ]
    output = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(output))
        output += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(output)
    output += b"xref\n0 5\n0000000000 65535 f \n"
    output += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    output += b"trailer << /Size 5 /Root 1 0 R /Encrypt 4 0 R /ID [<00> <00>] >>\n"
    return output + b"startxref\n%d\n%%%%EOF\n" % xref


def image(kind: str = "PNG", size: tuple[int, int] = (20, 10), color: str = "red") -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, color).save(output, kind)
    return output.getvalue()


def zip_of(entries: Iterable[tuple[str, str | bytes]]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries:
            archive.writestr(name, content)
    return output.getvalue()


def xlsx(*extra: tuple[str, str | bytes], content_types: str = CONTENT_TYPES) -> bytes:
    return zip_of(
        [("[Content_Types].xml", content_types), ("xl/workbook.xml", "<workbook/>"), *extra]
    )


def upload(client: TestClient, batch_id: int, *files: Upload, doc_type: str | None = None) -> Any:
    return client.post(
        f"/batches/{batch_id}/documents",
        files=[("files", file) for file in files],
        data={"doc_type": doc_type} if doc_type else None,
    )


def new_batch(client: TestClient, **fields: Any) -> int:
    response = client.post("/batches", json={"name": "January", "currency": "MYR"} | fields)
    assert response.status_code == 201, response.text
    return int(response.json()["id"])


def assert_error(response: Any, status: int, code: str) -> dict[str, Any]:
    """Check the envelope completely and return its content."""
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}
    error: dict[str, Any] = body["error"]
    assert set(error) == {"code", "message", "details", "request_id"}
    assert error["code"] == code
    assert error["message"]
    assert error["request_id"] == response.headers["x-request-id"]
    assert all(set(detail) == {"field", "issue"} for detail in error["details"])
    return error


def audit_entries(db: Database) -> list[AuditEntry]:
    with db.read() as session:
        return list(session.scalars(select(AuditEntry).order_by(AuditEntry.id)))


def chain_status(db: Database) -> ChainStatus:
    with db.read() as session:
        return verify_chain(session)


def table(*rows: str) -> bytes:
    return "\n".join(rows).encode() + b"\n"


# Every column is recognisable and no date is ambiguous.
CLEAR_CSV = table(
    "Date,Description,Debit,Credit,Balance",
    "2026-01-05,Northwind INV-1,100.00,,900.00",
    "2026-01-06,Customer deposit,,50.00,950.00",
    "2026-01-07,Bank fee,2.50,,947.50",
)
# Nobody can tell what these columns mean.
UNCLEAR_CSV = table("Col A,Col B,Col C", "2026-01-05,Northwind,100.00", "2026-01-06,Fee,-2.50")


def files_under(directory: Path) -> list[Path]:
    return [path for path in directory.rglob("*") if path.is_file()]


def detail(client: TestClient, document_id: int = 1) -> dict[str, Any]:
    response = client.get(f"/documents/{document_id}")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def batch_status(client: TestClient, batch_id: int) -> str:
    return str(client.get(f"/batches/{batch_id}").json()["status"])


def verify(client: TestClient, version: int, document_id: int = 1) -> Any:
    return client.post(f"/documents/{document_id}/verify", json={"version": version})


def reprocess(client: TestClient, version: int, document_id: int = 1) -> Any:
    return client.post(f"/documents/{document_id}/reprocess", json={"version": version})


RESULT_TABLES = (
    "document_pages",
    "extraction_runs",
    "invoices",
    "invoice_line_items",
    "receipts",
    "bank_transactions",
    "field_values",
)


def row_counts(db: Database) -> dict[str, int]:
    with db.read() as session:
        return {
            name: session.scalar(text(f"SELECT count(*) FROM {name}")) or 0
            for name in RESULT_TABLES
        }


# --- Reconciliation ---

SUPPLIER = "Northwind Supplies Ltd."


@dataclass(frozen=True, slots=True)
class NewInvoice:
    number: str | None = "INV-1001"
    total: int | None = 100_000
    supplier: str | None = SUPPLIER
    day: str | None = "2026-01-05"
    due: str | None = "2026-01-20"
    currency: str | None = "MYR"
    status: str = "EXTRACTED"


@dataclass(frozen=True, slots=True)
class NewLine:
    amount: int = 100_000
    description: str = "TRF NORTHWIND SUPPLIES"
    reference: str | None = None
    day: str = "2026-01-10"
    direction: str = "DEBIT"
    currency: str = "MYR"


@dataclass(frozen=True, slots=True)
class Seeded:
    invoices: list[int]
    lines: list[int]
    statement: int | None


def seed(
    db: Database,
    batch_id: int,
    invoices: Iterable[NewInvoice] = (),
    lines: Iterable[NewLine] = (),
    *,
    source: str = "BANK_STATEMENT",
    statement_status: str = "EXTRACTED",
) -> Seeded:
    """Documents with their data, as if they had been processed. Faster than uploading."""
    wanted_invoices = list(invoices)
    wanted_lines = list(lines)
    with db.write() as session:
        numbers = itertools.count((session.scalar(text("SELECT max(id) FROM documents")) or 0) + 1)

        def document(name: str, doc_type: str, status: str) -> Document:
            number = next(numbers)
            row = Document(
                batch_id=batch_id,
                doc_type=doc_type,
                original_filename=name,
                stored_path=f"files/{batch_id}/{number}/x",
                mime_type="application/pdf",
                file_size_bytes=1,
                sha256=f"{number:064d}",
                status=status,
                uploaded_by=1,
                uploaded_at="2026-01-31T00:00:00Z",
            )
            session.add(row)
            session.flush()
            return row

        invoice_rows = []
        for item in wanted_invoices:
            doc = document(f"{item.number}.pdf", "INVOICE", item.status)
            row = Invoice(
                document_id=doc.id,
                batch_id=batch_id,
                invoice_number=item.number,
                invoice_number_norm=identifier(item.number),
                supplier_name=item.supplier,
                supplier_name_norm=party_name(item.supplier),
                invoice_date=item.day,
                due_date=item.due,
                currency=item.currency,
                total_minor=item.total,
            )
            session.add(row)
            invoice_rows.append(row)
        statement = None
        line_rows = []
        if wanted_lines:
            statement = document("statement.csv", source, statement_status)
            for number, item in enumerate(wanted_lines, 1):
                line = BankTransaction(
                    document_id=statement.id,
                    batch_id=batch_id,
                    source_type=source,
                    line_no=number,
                    txn_date=item.day,
                    description=item.description,
                    reference=item.reference,
                    reference_norm=identifier(item.reference),
                    direction=item.direction,
                    amount_minor=item.amount,
                    currency=item.currency,
                )
                session.add(line)
                line_rows.append(line)
        session.flush()
        return Seeded(
            [row.id for row in invoice_rows],
            [row.id for row in line_rows],
            statement.id if statement else None,
        )


def run_matching(env: Any, batch_id: int, client: TestClient | None = None) -> dict[str, Any]:
    response = (client or env.reviewer).post(f"/batches/{batch_id}/matching-runs")
    assert response.status_code == 202, response.text
    env.run_jobs()
    job: dict[str, Any] = env.viewer.get(f"/jobs/{response.json()['id']}").json()
    return job


def matches(client: TestClient, batch_id: int, **params: Any) -> list[dict[str, Any]]:
    response = client.get(f"/batches/{batch_id}/matches", params={"page_size": 200} | params)
    assert response.status_code == 200, response.text
    found: list[dict[str, Any]] = response.json()["items"]
    return found


def summary(client: TestClient, batch_id: int) -> dict[str, Any]:
    response = client.get(f"/batches/{batch_id}/summary")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def listed(client: TestClient, path: str, **params: Any) -> list[dict[str, Any]]:
    response = client.get(path, params={"page_size": 200} | params)
    assert response.status_code == 200, response.text
    found: list[dict[str, Any]] = response.json()["items"]
    return found
