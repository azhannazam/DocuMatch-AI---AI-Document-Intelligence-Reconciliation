"""Shared builders. Every document here is generated, so no binary fixtures are needed."""

import io
import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select, text

from app.config import Settings
from app.db import Database
from app.models import AuditEntry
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
