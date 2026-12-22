import hashlib
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest

from app.db import Database
from app.services import documents as documents_module
from app.services.file_store import FileStore
from conftest import Env, MakeEnv
from support import (
    XLSX_MIME,
    assert_error,
    audit_entries,
    chain_status,
    encrypted_pdf,
    files_under,
    image,
    new_batch,
    new_client,
    pdf,
    upload,
    xlsx,
)

MB = 1024 * 1024


@pytest.fixture
def batch(env: Env) -> int:
    return new_batch(env.reviewer)


def assert_nothing_stored(env: Env, batch: int) -> None:
    assert env.viewer.get(f"/batches/{batch}/documents").json()["total"] == 0
    assert files_under(env.data_dir / "files") == []
    assert files_under(env.data_dir / "tmp") == []


@pytest.mark.parametrize(
    ("name", "content", "mime", "extension", "pages"),
    [
        ("inv.pdf", pdf(2), "application/pdf", "pdf", 2),
        ("scan.png", image("PNG"), "image/png", "png", 1),
        ("photo.jpg", image("JPEG"), "image/jpeg", "jpg", 1),
        ("photo.JPEG", image("JPEG"), "image/jpeg", "jpg", 1),
        ("list.xlsx", xlsx(), XLSX_MIME, "xlsx", None),
        ("bank.csv", b"a,b\n1,2\n", "text/csv", "csv", None),
    ],
)
def test_each_type_is_stored_and_served(
    env: Env, batch: int, name: str, content: bytes, mime: str, extension: str, pages: int | None
) -> None:
    response = upload(env.reviewer, batch, (name, content))
    assert response.status_code == 202, response.text
    assert response.json() == {
        "accepted": [{"document_id": 1, "filename": name, "status": "QUEUED", "job_id": 1}],
        "rejected": [],
    }
    document = env.viewer.get(f"/batches/{batch}/documents").json()["items"][0]
    assert document.pop("uploaded_at").endswith("Z")
    assert document["job"].pop("run_after").endswith("Z")
    assert document == {
        "id": 1,
        "batch_id": batch,
        "doc_type": "UNKNOWN",
        "doc_type_source": "AUTO",
        "original_filename": name,
        "mime_type": mime,
        "file_size_bytes": len(content),
        "page_count": pages,
        "status": "QUEUED",
        "error_code": None,
        "error_message": None,
        "uploaded_by": {"id": 2, "display_name": "Reviewer User"},
        "version": 1,
        "job": {"id": 1, "status": "QUEUED", "progress": 0, "attempts": 0, "last_error": None},
        "overall_confidence": None,
    }
    sha256 = hashlib.sha256(content).hexdigest()
    stored = env.data_dir / "files" / str(batch) / "1" / f"{sha256}.{extension}"
    assert stored.read_bytes() == content
    assert files_under(env.data_dir / "tmp") == []

    served = env.viewer.get("/documents/1/file")
    assert served.status_code == 200
    assert served.content == content
    assert served.headers["content-type"] == mime
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.headers["x-frame-options"] == "DENY"
    policy = served.headers["content-security-policy"]
    assert "default-src 'none'" in policy
    assert "script-src" not in policy
    assert ("sandbox" in policy) == (extension != "pdf")
    inline = extension in {"pdf", "png", "jpg"}
    assert served.headers["content-disposition"].startswith("inline" if inline else "attachment")
    forced = env.viewer.get("/documents/1/file", params={"download": 1})
    assert forced.headers["content-disposition"].startswith("attachment")


@pytest.mark.parametrize(
    ("name", "content", "code"),
    [
        ("notes.docx", b"PK\x03\x04", "UNSUPPORTED_FILE_TYPE"),
        ("macro.xlsm", xlsx(), "UNSUPPORTED_FILE_TYPE"),
        ("fake.pdf", image(), "UNSUPPORTED_FILE_TYPE"),
        ("page.csv", pdf(), "UNSUPPORTED_FILE_TYPE"),
        ("locked.pdf", encrypted_pdf(), "CORRUPT_FILE"),
        ("broken.pdf", b"%PDF-1.4 broken", "CORRUPT_FILE"),
        ("empty.pdf", b"", "CORRUPT_FILE"),
        ("long.pdf", pdf(51), "TOO_MANY_PAGES"),
    ],
)
def test_rejections(env: Env, batch: int, name: str, content: bytes, code: str) -> None:
    error = assert_error(upload(env.reviewer, batch, (name, content)), 400, code)
    assert error["details"] == [{"field": name, "issue": error["message"]}]
    assert_nothing_stored(env, batch)


def test_unsupported_type_names_the_allowed_ones(env: Env, batch: int) -> None:
    error = upload(env.reviewer, batch, ("a.docx", b"x")).json()["error"]
    assert error["message"] == "Allowed: PDF, PNG, JPG, XLSX, CSV."


def test_size_limit_is_exact(make_env: MakeEnv) -> None:
    env = make_env(max_upload_mb=1)
    batch = new_batch(env.reviewer)
    exact = b"a," * (MB // 2)
    assert upload(env.reviewer, batch, ("exact.csv", exact)).status_code == 202
    over = upload(env.reviewer, batch, ("over.csv", exact + b"b"))
    assert "1 MB" in assert_error(over, 400, "FILE_TOO_LARGE")["message"]
    assert files_under(env.data_dir / "tmp") == []


def test_file_after_an_oversized_one_is_still_accepted(make_env: MakeEnv) -> None:
    env = make_env(max_upload_mb=1)
    batch = new_batch(env.reviewer)
    response = upload(
        env.reviewer, batch, ("big.csv", b"a" * (3 * MB)), ("good.csv", b"a,b"), ("x.exe", b"MZ")
    )
    assert response.status_code == 202
    body = response.json()
    assert [file["filename"] for file in body["accepted"]] == ["good.csv"]
    assert [(file["filename"], file["code"]) for file in body["rejected"]] == [
        ("big.csv", "FILE_TOO_LARGE"),
        ("x.exe", "UNSUPPORTED_FILE_TYPE"),
    ]
    assert len(files_under(env.data_dir / "files")) == 1
    assert env.viewer.get("/documents/1/file").content == b"a,b"


def test_whole_request_is_limited(make_env: MakeEnv) -> None:
    env = make_env(max_upload_mb=1)
    batch = new_batch(env.reviewer)
    url = f"/batches/{batch}/documents"
    headers = {"Content-Type": "multipart/form-data; boundary=x"}
    declared = env.reviewer.post(url, content=b"x" * (22 * MB), headers=headers)
    assert_error(declared, 400, "FILE_TOO_LARGE")

    def endless() -> Iterator[bytes]:  # Chunked: no Content-Length to check beforehand.
        yield b'--x\r\nContent-Disposition: form-data; name="files"; filename="a.csv"\r\n\r\n'
        for _ in range(30):
            yield b"a" * MB

    assert_error(env.reviewer.post(url, content=endless(), headers=headers), 400, "FILE_TOO_LARGE")
    assert_nothing_stored(env, batch)


def test_json_bodies_are_limited(env: Env) -> None:
    def chunked() -> Iterator[bytes]:
        yield b'{"name": "'
        for _ in range(3):
            yield b"a" * MB

    headers = {"Content-Type": "application/json"}
    for content in (b"x" * (MB + 1), chunked()):
        response = env.reviewer.post("/batches", content=content, headers=headers)
        assert_error(response, 400, "VALIDATION_ERROR")


def test_duplicates_name_the_existing_document(env: Env, batch: int) -> None:
    content = pdf()
    both = upload(env.reviewer, batch, ("first.pdf", content), ("copy.pdf", content))
    assert both.status_code == 202
    assert both.json()["rejected"][0]["code"] == "DUPLICATE_UPLOAD"
    again = upload(env.reviewer, batch, ("again.pdf", content))
    error = assert_error(again, 409, "DUPLICATE_UPLOAD")
    assert "first.pdf" in error["message"]
    assert "document 1" in error["message"]
    assert len(files_under(env.data_dir / "files")) == 1

    other = new_batch(env.reviewer)
    assert upload(env.reviewer, other, ("first.pdf", content)).status_code == 202


def test_first_rejection_decides_the_status(env: Env, batch: int) -> None:
    content = pdf()
    upload(env.reviewer, batch, ("a.pdf", content))
    mixed = [("a.pdf", content), ("b.docx", b"x")]
    error = assert_error(upload(env.reviewer, batch, *mixed), 409, "DUPLICATE_UPLOAD")
    assert [detail["field"] for detail in error["details"]] == ["a.pdf", "b.docx"]
    assert_error(upload(env.reviewer, batch, *mixed[::-1]), 400, "UNSUPPORTED_FILE_TYPE")


def test_batch_file_limit(make_env: MakeEnv) -> None:
    env = make_env(max_files_per_batch=2)
    batch = new_batch(env.reviewer)
    files = [(f"{number}.csv", f"{number},x".encode()) for number in range(3)]
    assert_error(upload(env.reviewer, batch, *files), 400, "TOO_MANY_FILES")
    assert_nothing_stored(env, batch)
    assert upload(env.reviewer, batch, *files[:2]).status_code == 202
    assert_error(upload(env.reviewer, batch, files[2]), 400, "TOO_MANY_FILES")
    env.reviewer.delete("/documents/1")
    assert upload(env.reviewer, batch, files[2]).status_code == 202


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("../../../evil.csv", "evil.csv"),
        ("..\\..\\evil.csv", "evil.csv"),
        ("/etc/evil.csv", "evil.csv"),
        ("C:\\temp\\evil.csv", "evil.csv"),
        ("发票 №7 é.csv", "发票 №7 é.csv"),
        ('say "hi"; x=y.csv', None),
        ("percent%41.csv", "percent%41.csv"),
    ],
)
def test_hostile_and_unicode_names(env: Env, batch: int, raw: str, shown: str | None) -> None:
    response = upload(env.reviewer, batch, (raw, b"a,b"))
    assert response.status_code == 202
    name = response.json()["accepted"][0]["filename"]
    if shown is not None:
        assert name == shown
    stored = files_under(env.data_dir / "files")
    assert len(stored) == 1
    assert stored[0].parent == env.data_dir / "files" / str(batch) / "1"
    disposition = env.viewer.get("/documents/1/file").headers["content-disposition"]
    assert disposition.endswith(f"filename*=UTF-8''{quote(name, safe='')}")
    assert disposition.count('"') == 2


def test_chosen_type_is_kept(env: Env, batch: int) -> None:
    upload(env.reviewer, batch, ("a.pdf", pdf()), doc_type="INVOICE")
    document = env.viewer.get("/documents/1").json()
    assert (document["doc_type"], document["doc_type_source"]) == ("INVOICE", "USER")
    for value in ("UNKNOWN", "invoice", "x" * 2000):
        response = upload(env.reviewer, batch, ("b.png", image()), doc_type=value)
        error = assert_error(response, 400, "VALIDATION_ERROR")
        assert error["details"][0]["field"] == "doc_type"


def test_spreadsheets_cannot_be_invoices(env: Env, batch: int) -> None:
    for doc_type in ("INVOICE", "RECEIPT"):
        response = upload(env.reviewer, batch, ("a.csv", b"a,b"), doc_type=doc_type)
        assert_error(response, 400, "UNSUPPORTED_FILE_TYPE")
    assert_nothing_stored(env, batch)


def part(disposition: str, content: str = "a,b") -> bytes:
    return f"--x\r\nContent-Disposition: form-data; {disposition}\r\n\r\n{content}\r\n".encode()


FORM = "multipart/form-data; boundary=x"
END = b"--x--\r\n"
FILE_PART = part('name="files"; filename="a.csv"')


@pytest.mark.parametrize(
    ("content_type", "body", "field"),
    [
        ("application/json", b"{}", "body"),
        ("multipart/form-data", b"", "body"),
        (FORM, b"", "body"),
        (FORM, b"not multipart", "body"),
        (FORM, FILE_PART, "body"),
        (FORM, part('name="doc_type"') + END, "files"),
        (FORM, part('name="files"') + END, "files"),
        (FORM, part('name="files"; filename=""') + END, "files"),
        (FORM, FILE_PART + part('name="x"') + END, "x"),
        (FORM, FILE_PART + part('name="other"; filename="b.csv"') + END, "other"),
    ],
)
def test_malformed_forms(env: Env, batch: int, content_type: str, body: bytes, field: str) -> None:
    response = env.reviewer.post(
        f"/batches/{batch}/documents", content=body, headers={"Content-Type": content_type}
    )
    error = assert_error(response, 400, "VALIDATION_ERROR")
    assert error["details"][0]["field"] == field
    assert_nothing_stored(env, batch)


def test_upload_to_unknown_batch(env: Env) -> None:
    assert_error(upload(env.reviewer, 999, ("a.pdf", pdf())), 404, "NOT_FOUND")
    assert_error(env.viewer.get("/batches/999/documents"), 404, "NOT_FOUND")


# --- Consistency between the database and the disk ---


def fail(*_: Any, **__: Any) -> None:
    raise OSError("disk full")


@pytest.fixture
def break_commits(monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """Make transactions fail after all their work is done."""
    write = Database.write

    @contextmanager
    def failing(self: Database) -> Iterator[Any]:
        with write(self) as session:
            yield session
            fail()

    return lambda: monkeypatch.setattr(Database, "write", failing)


def test_failed_commit_leaves_no_file(
    env: Env, batch: int, break_commits: Callable[[], None]
) -> None:
    break_commits()
    error = assert_error(upload(env.reviewer, batch, ("a.pdf", pdf())), 500, "INTERNAL_ERROR")
    assert "disk full" not in str(error)
    assert_nothing_stored(env, batch)


@pytest.mark.parametrize("target", ["place", "audit"])
def test_failed_step_leaves_neither_row_nor_file(
    env: Env, batch: int, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    entries = len(audit_entries(env.services.db))
    if target == "place":
        monkeypatch.setattr(FileStore, "place", fail)
    else:
        monkeypatch.setattr(documents_module.audit, "record", fail)
    assert_error(upload(env.reviewer, batch, ("a.pdf", pdf())), 500, "INTERNAL_ERROR")
    assert_nothing_stored(env, batch)
    assert len(audit_entries(env.services.db)) == entries


def test_storage_failure_does_not_hide_earlier_success(
    env: Env, batch: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    place = FileStore.place
    calls = []

    def fail_second(self: FileStore, temp_path: Path, stored_path: str) -> None:
        calls.append(stored_path)
        if len(calls) == 2:
            fail()
        place(self, temp_path, stored_path)

    monkeypatch.setattr(FileStore, "place", fail_second)
    body = upload(env.reviewer, batch, ("a.csv", b"a"), ("b.csv", b"b")).json()
    assert [file["filename"] for file in body["accepted"]] == ["a.csv"]
    assert [file["code"] for file in body["rejected"]] == ["INTERNAL_ERROR"]


@pytest.mark.parametrize("path", ["/documents/1", "/batches/1"])
def test_failed_deletion_keeps_the_file(
    env: Env, batch: int, break_commits: Callable[[], None], path: str
) -> None:
    upload(env.reviewer, batch, ("a.pdf", pdf()))
    break_commits()
    assert_error(env.admin.delete(path), 500, "INTERNAL_ERROR")
    assert env.viewer.get("/documents/1/file").status_code == 200


def test_delete_document(env: Env, batch: int) -> None:
    content = pdf()
    upload(env.reviewer, batch, ("a.pdf", content))
    assert env.reviewer.delete("/documents/1").status_code == 204
    assert_error(env.viewer.get("/documents/1"), 404, "NOT_FOUND")
    assert_error(env.reviewer.delete("/documents/1"), 404, "NOT_FOUND")
    assert_nothing_stored(env, batch)
    again = upload(env.reviewer, batch, ("a.pdf", content)).json()
    assert again["accepted"][0]["document_id"] == 2, "ids are never reused"


def test_missing_file_is_reported(env: Env, batch: int) -> None:
    upload(env.reviewer, batch, ("a.pdf", pdf()))
    files_under(env.data_dir / "files")[0].unlink()
    assert_error(env.viewer.get("/documents/1/file"), 404, "NOT_FOUND")


def test_parallel_uploads_keep_the_audit_chain_valid(env: Env, batch: int) -> None:
    cookie = env.reviewer.cookies["dm_session"]
    before = len(audit_entries(env.services.db))

    def send(number: int) -> int:
        client = new_client(env.app)
        client.cookies.set("dm_session", cookie)
        # Every content is sent twice, so half of the requests must lose the race.
        content = f"{number // 2},x".encode()
        return int(upload(client, batch, (f"{number}.csv", content)).status_code)

    with ThreadPoolExecutor(8) as pool:
        statuses = sorted(pool.map(send, range(20)))
    assert statuses == [202] * 10 + [409] * 10
    assert len(files_under(env.data_dir / "files")) == 10
    status = chain_status(env.services.db)
    assert status.valid
    assert status.entries == before + 10


# --- Lists ---


def test_list_filters(env: Env, batch: int) -> None:
    upload(env.reviewer, batch, ("inv_1.pdf", pdf()), doc_type="INVOICE")
    upload(env.reviewer, batch, ("invX1.csv", b"a"), doc_type="BANK_STATEMENT")
    upload(env.reviewer, batch, ("scan 50%.png", image()))
    other = new_batch(env.reviewer)
    upload(env.reviewer, other, ("elsewhere.csv", b"a"))

    def names(**params: Any) -> list[str]:
        response = env.viewer.get(f"/batches/{batch}/documents", params=params)
        return [document["original_filename"] for document in response.json()["items"]]

    assert names() == ["scan 50%.png", "invX1.csv", "inv_1.pdf"]
    assert names(q="INV_") == ["inv_1.pdf"]
    assert names(q="%") == ["scan 50%.png"]
    assert names(doc_type="INVOICE") == ["inv_1.pdf"]
    assert names(doc_type="UNKNOWN") == ["scan 50%.png"]
    assert names(status="FAILED") == []
    assert names(status="QUEUED", page=2, page_size=1) == ["invX1.csv"]

    documents = env.viewer.get(f"/batches/{batch}").json()["documents"]
    assert documents == {
        "total": 3,
        "by_type": {"INVOICE": 1, "BANK_STATEMENT": 1, "UNKNOWN": 1},
        "by_status": {"QUEUED": 3},
    }
