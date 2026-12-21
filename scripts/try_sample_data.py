"""Send ``sample-data/`` through the real application and compare the results with the answer key.

Usage, from the repository root:  backend\\.venv\\Scripts\\python scripts\\try_sample_data.py

Needs Ollama with the configured model. Uses a temporary database, never your own data. This is a
check that the pipeline works on the demo set, not an evaluation: twenty tidy invoices made for the
purpose say little about accuracy on other documents.
"""

import json
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLES = REPO_ROOT / "sample-data"
API = "/api/v1"
WORKING = {"UPLOADED", "QUEUED", "OCR_RUNNING", "EXTRACTING"}
TIME_LIMIT_SECONDS = 1800


def _check(response: Any) -> Any:
    if response.is_error:
        raise SystemExit(f"{response.request.method} {response.request.url}: {response.text}")
    return response.json()


def _documents(client: TestClient, batch_id: int) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = _check(
        client.get(f"/batches/{batch_id}/documents?page_size=200")
    )["items"]
    return items


def _wait(client: TestClient, batch_id: int) -> None:
    deadline = time.monotonic() + TIME_LIMIT_SECONDS
    last = -1
    while time.monotonic() < deadline:
        documents = _documents(client, batch_id)
        left = sum(document["status"] in WORKING for document in documents)
        if left != last:
            print(f"  {len(documents) - left} of {len(documents)} finished", flush=True)
            last = left
        if left == 0:
            return
        time.sleep(1)
    raise SystemExit("Processing did not finish in time.")


def _confirm_mapping(client: TestClient, document: dict[str, Any]) -> None:
    """Accept the suggested columns, as a user would after checking them."""
    mapping = _check(client.get(f"/documents/{document['id']}/mapping"))
    print(f"  {document['original_filename']}: confirming columns; unclear: {mapping['unclear']}")
    keys = ("sheet", "columns", "date_format", "amount_style", "negative_is_debit")
    body = {key: mapping[key] for key in keys} | {"version": document["version"]}
    _check(client.put(f"/documents/{document['id']}/mapping", json=body))


def _rows(client: TestClient, document_id: int) -> list[list[str]]:
    page = _check(client.get(f"/documents/{document_id}/transactions?page_size=200"))
    return [[row["txn_date"], row["direction"], row["amount"]] for row in page["items"]]


def _compare(
    client: TestClient, documents: list[dict[str, Any]], expected: dict[str, Any]
) -> tuple[Counter[str], Counter[str], list[str]]:
    right: Counter[str] = Counter()
    total: Counter[str] = Counter()
    problems: list[str] = []

    def record(name: str, filename: str, wanted: Any, actual: Any, flagged: bool) -> None:
        total[name] += 1
        if wanted == actual:
            right[name] += 1
        else:
            note = "flagged for review" if flagged else "NOT FLAGGED"
            problems.append(f"{filename}  {name}: expected {wanted!r}, read {actual!r}  [{note}]")

    for document in documents:
        filename = document["original_filename"]
        answer = expected[filename]
        detail = _check(client.get(f"/documents/{document['id']}"))
        flagged = detail["status"] in {"NEEDS_REVIEW", "FAILED", "MAPPING_REQUIRED"}
        record("doc_type", filename, answer["doc_type"], detail["doc_type"], flagged)
        if "rows" in answer:
            actual = _rows(client, document["id"])
            record("transaction rows", filename, answer["rows"], actual, flagged)
            continue
        fields = {field["name"]: field["final_value"] for field in detail["fields"]}
        for name, wanted in answer["fields"].items():
            record(name, filename, wanted, fields.get(name), flagged)
    return right, total, problems


def main() -> int:
    # Imported late so that --help style mistakes fail fast; loading the app takes a moment.
    from app.config import Settings
    from app.main import create_app

    expected = json.loads((SAMPLES / "expected.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="documatch-", ignore_cleanup_errors=True) as folder:
        app = create_app(Settings(data_dir=Path(folder), log_level="ERROR"))
        with TestClient(
            app, base_url="http://localhost" + API, headers={"X-Requested-With": "documatch"}
        ) as client:
            health = _check(client.get("/health"))
            print(
                f"Model {health['model']}, present: {health['model_present']}, OCR: {health['ocr']}"
            )
            if not health["model_present"]:
                return 1
            account = {
                "username": "sample",
                "display_name": "Sample",
                "password": "sample password",
            }
            _check(client.post("/setup/admin", json=account))
            batch = {"name": "Sample data", "currency": "USD", "date_order": "DMY"}
            batch_id = _check(client.post("/batches", json=batch))["id"]

            started = time.monotonic()
            for filename in expected:
                content = (SAMPLES / filename).read_bytes()
                _check(
                    client.post(
                        f"/batches/{batch_id}/documents", files={"files": (filename, content)}
                    )
                )
            _wait(client, batch_id)
            for document in _documents(client, batch_id):
                if document["status"] == "MAPPING_REQUIRED":
                    _confirm_mapping(client, document)
            _wait(client, batch_id)
            seconds = time.monotonic() - started

            documents = _documents(client, batch_id)
            right, total, problems = _compare(client, documents, expected)

    print(f"\n{len(documents)} documents in {seconds:.0f} s")
    print("Status:", dict(Counter(document["status"] for document in documents)))
    for name in total:
        print(f"  {name:<26} {right[name]} of {total[name]} correct")
    if problems:
        print("\nDifferences:")
        print("\n".join(f"  {problem}" for problem in problems))
    # A wrong value that nobody is asked to check is the failure that matters.
    return 1 if any("NOT FLAGGED" in problem for problem in problems) else 0


if __name__ == "__main__":
    sys.exit(main())
