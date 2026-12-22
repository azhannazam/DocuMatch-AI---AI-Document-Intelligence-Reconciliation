"""Send ``sample-data/`` through the real application and compare the results with the answer key.

Usage, from the repository root:  backend\\.venv\\Scripts\\python scripts\\try_sample_data.py

Needs Ollama with the configured model. Uses a temporary database, never your own data. This is a
check that the pipeline and the matching work on the demo set, not an evaluation: twenty tidy
invoices made for the purpose say little about accuracy on other documents.
"""

import json
import sys
import tempfile
import time
from collections import Counter
from datetime import date, timedelta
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
    client: TestClient,
    documents: list[dict[str, Any]],
    expected: dict[str, Any],
    confidences: dict[str, list[float]],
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
        for field in detail["fields"]:
            wanted = answer["fields"].get(field["name"])
            if field["confidence"] is not None and wanted is not None:
                is_right = wanted == field["final_value"]
                confidences["right" if is_right else "wrong"].append(field["confidence"])
    return right, total, problems


# How scripts/generate_sample_data.py pays the invoices: by their index in the set.
_UNPAID = {11, 16, 19}
_PAID_TOGETHER = {7, 12}
_FEE_KEPT = {9: 1500}
# The default confidence below which a field needs review (Settings, spec 9.4.5).
_REVIEW_BELOW = 0.80


def _true_payment(index: int, answer: dict[str, Any]) -> tuple[str, int] | None:
    """Date and amount of the payment of one invoice, or None when it is not paid alone."""
    if index in _UNPAID or index in _PAID_TOGETHER:
        return None
    issued = date.fromisoformat(answer["fields"]["invoice_date"])
    total = round(float(answer["fields"]["total"]) * 100)
    paid = issued + timedelta(days=5 + index % 4)
    return paid.isoformat(), total - _FEE_KEPT.get(index, 0)


def _run_matching(client: TestClient, batch_id: int) -> None:
    _check(client.post(f"/batches/{batch_id}/matching-runs"))
    deadline = time.monotonic() + TIME_LIMIT_SECONDS
    while time.monotonic() < deadline:
        matching = _check(client.get(f"/batches/{batch_id}/summary"))["matching"]
        if matching["job"] is None and matching["last_run"] is not None:
            return
        time.sleep(1)
    raise SystemExit("Matching did not finish in time.")


def _matches(client: TestClient, batch_id: int) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = _check(client.get(f"/batches/{batch_id}/matches?page_size=200"))[
        "items"
    ]
    return items


def _check_matches(
    client: TestClient, batch_id: int, expected: dict[str, Any]
) -> tuple[list[str], list[str]]:
    """Every match as a line, and the automatic ones that pair the wrong payment."""
    invoices = [name for name in expected if name.startswith("invoice-")]
    truth = {name: _true_payment(index, expected[name]) for index, name in enumerate(invoices)}
    lines, wrong = [], []
    for match in _matches(client, batch_id):
        names = sorted(item["filename"] for item in match["invoices"])
        payments = [(item["txn_date"], item["amount_minor"]) for item in match["transactions"]]
        line = (
            f"{match['status']:<13} {match['score'] or 0:>5.1f}  {', '.join(names)}  <-  "
            + ", ".join(f"{day} {amount / 100:.2f}" for day, amount in payments)
        )
        lines.append(line)
        if match["status"] == "AUTO_MATCHED" and [truth.get(names[0])] != payments:
            wrong.append(line)
    return lines, wrong


def _open_exceptions(client: TestClient, batch_id: int) -> list[str]:
    page = _check(client.get(f"/batches/{batch_id}/exceptions?status=OPEN&page_size=200"))
    return [f"{item['rule_code']:<6} {item['message']}" for item in page["items"]]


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
            confidences: dict[str, list[float]] = {"right": [], "wrong": []}
            right, total, problems = _compare(client, documents, expected, confidences)

            started = time.monotonic()
            _run_matching(client, batch_id)
            matching_seconds = time.monotonic() - started
            matches, wrong = _check_matches(client, batch_id, expected)
            exceptions = _open_exceptions(client, batch_id)
            run = _check(client.get(f"/batches/{batch_id}/summary"))["matching"]["last_run"]

    print(f"\n{len(documents)} documents in {seconds:.0f} s")
    print("Status:", dict(Counter(document["status"] for document in documents)))
    for name in total:
        print(f"  {name:<26} {right[name]} of {total[name]} correct")
    for kind, values in confidences.items():
        if values:
            below = sum(value < _REVIEW_BELOW for value in values)
            print(
                f"  Confidence of {len(values)} {kind} values: lowest {min(values):.2f}, "
                f"highest {max(values):.2f}, below {_REVIEW_BELOW}: {below}"
            )
    if problems:
        print("\nDifferences:")
        print("\n".join(f"  {problem}" for problem in problems))
    print(
        f"\nMatching took {matching_seconds:.0f} s; {run['status']}, AI available: "
        f"{run['stats']['ai_available']}"
    )
    print("\n".join(f"  {line}" for line in matches))
    print(f"\n{len(exceptions)} open exceptions:")
    print("\n".join(f"  {line}" for line in exceptions))
    if wrong:
        print("\nWRONG AUTOMATIC MATCHES:")
        print("\n".join(f"  {line}" for line in wrong))
    # A wrong value that nobody is asked to check, or a wrong automatic match, is the failure
    # that matters.
    return 1 if wrong or any("NOT FLAGGED" in problem for problem in problems) else 0


if __name__ == "__main__":
    sys.exit(main())
