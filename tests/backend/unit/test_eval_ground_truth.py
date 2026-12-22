"""Reading a dataset version, and the messages for one that cannot be used."""

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from app.evaluation.ground_truth import DatasetError, dataset_folder, list_datasets, load_dataset


def write_dataset(
    root: Path, truth: dict[str, Any] | None = None, files: dict[str, bytes] | None = None
) -> Path:
    content = truth if truth is not None else valid_truth()
    for name, data in (files or {"invoices/inv-1.pdf": b"%PDF one", "bank.csv": b"a,b"}).items():
        path = root / "documents" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    root.mkdir(parents=True, exist_ok=True)
    (root / "ground_truth.json").write_text(json.dumps(content), "utf-8")
    return root


def valid_truth(**changes: Any) -> dict[str, Any]:
    content: dict[str, Any] = {
        "dataset_name": "documatch-synthetic",
        "dataset_version": "v1",
        "batch": {
            "currency": "GBP",
            "period_start": "2026-03-01",
            "period_end": "2026-04-30",
            "date_order": "DMY",
        },
        "documents": [
            {
                "file": "invoices/inv-1.pdf",
                "doc_type": "INVOICE",
                "template": "classic",
                "invoice": {
                    "invoice_number": "NW-1",
                    "supplier_name": "Northwind",
                    "invoice_date": "2026-03-02",
                    "total_minor": 12000,
                },
            },
            {
                "file": "bank.csv",
                "doc_type": "TRANSACTION_LISTING",
                "transactions": [
                    {
                        "key": "L-1",
                        "txn_date": "2026-03-05",
                        "direction": "DEBIT",
                        "amount_minor": 12000,
                        "description": "NORTHWIND",
                    }
                ],
            },
        ],
        "duplicate_pairs": [],
        "payments": [
            {
                "key": "P-1",
                "transactions": ["L-1"],
                "kind": "EXACT",
                "allocations": [{"invoice": "invoices/inv-1.pdf", "amount_minor": 12000}],
            }
        ],
    }
    return content | changes


def test_a_valid_dataset(tmp_path: Path) -> None:
    dataset = load_dataset(write_dataset(tmp_path / "v1"))
    truth = dataset.truth
    assert dataset.version == "v1"
    assert list(truth.invoices()) == ["invoices/inv-1.pdf"]
    assert truth.payments_of_invoice() == {"invoices/inv-1.pdf": frozenset({"P-1"})}
    assert truth.payment_of_transaction() == {"L-1": "P-1"}
    assert dataset.path_of("bank.csv").read_bytes() == b"a,b"


def test_missing_and_unreadable_ground_truth(tmp_path: Path) -> None:
    with pytest.raises(DatasetError, match=r"ground_truth\.json is missing"):
        load_dataset(tmp_path)
    (tmp_path / "ground_truth.json").write_text("{not json", "utf-8")
    with pytest.raises(DatasetError, match="cannot be read"):
        load_dataset(tmp_path)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"batch": {"currency": "pounds"}}, r"batch\.currency"),
        ({"documents": []}, "documents"),
        ({"payments": [{"key": "P-1"}]}, r"payments\.0\.transactions"),
    ],
)
def test_wrong_shapes_name_the_field(tmp_path: Path, changes: dict[str, Any], message: str) -> None:
    write_dataset(tmp_path, valid_truth(**changes))
    with pytest.raises(DatasetError, match=message):
        load_dataset(tmp_path)


def test_wrong_values_name_the_field(tmp_path: Path) -> None:
    truth = valid_truth()
    truth["documents"][0]["invoice"]["total_minor"] = "120.00"
    truth["documents"][1]["transactions"][0]["direction"] = "OUT"
    write_dataset(tmp_path, truth)
    with pytest.raises(DatasetError) as raised:
        load_dataset(tmp_path)
    assert "documents.0.invoice.total_minor" in str(raised.value)
    assert "documents.1.transactions.0.direction" in str(raised.value)


def test_references_are_checked(tmp_path: Path) -> None:
    truth = valid_truth(
        duplicate_pairs=[{"files": ["invoices/inv-1.pdf", "bank.csv"], "kind": "EXACT"}],
        payments=[
            {
                "key": "P-1",
                "transactions": ["L-1", "S-9"],
                "kind": "EXACT",
                "allocations": [{"invoice": "invoices/inv-2.pdf", "amount_minor": 1}],
            }
        ],
    )
    truth["documents"].append({"file": "../outside.pdf", "doc_type": "RECEIPT"})
    truth["documents"].append({"file": "bank.csv", "doc_type": "BANK_STATEMENT"})
    truth["documents"].append({"file": "invoices/no-values.pdf", "doc_type": "INVOICE"})
    write_dataset(tmp_path, truth)
    with pytest.raises(DatasetError) as raised:
        load_dataset(tmp_path)
    message = str(raised.value)
    for expected in (
        '"../outside.pdf" is not a path inside documents/',
        '"bank.csv" is listed 2 times',
        '"invoices/no-values.pdf" is an invoice without "invoice" values',
        'duplicate pair names "bank.csv", which is not an invoice',
    ):
        assert expected in message
    assert message.endswith("; and 2 more")


def test_files_must_exist_and_match_the_manifest(tmp_path: Path) -> None:
    root = write_dataset(tmp_path, files={"invoices/inv-1.pdf": b"%PDF one"})
    with pytest.raises(DatasetError, match=r'"bank\.csv" is missing from documents/'):
        load_dataset(root)

    (root / "documents" / "bank.csv").write_bytes(b"a,b")
    manifest = {
        "dataset_version": "v1",
        "files": {
            "documents/invoices/inv-1.pdf": hashlib.sha256(b"%PDF one").hexdigest(),
            "bank.csv": hashlib.sha256(b"something else").hexdigest(),
        },
    }
    (root / "manifest.json").write_text(json.dumps(manifest), "utf-8")
    with pytest.raises(DatasetError, match=r"differ from manifest\.json: bank\.csv\."):
        load_dataset(root)
    # Listing does not read every file.
    assert load_dataset(root, verify_files=False).truth.dataset_version == "v1"

    manifest["files"]["bank.csv"] = hashlib.sha256(b"a,b").hexdigest()
    (root / "manifest.json").write_text(json.dumps(manifest), "utf-8")
    assert load_dataset(root).version == root.name


def test_list_datasets(tmp_path: Path) -> None:
    assert list_datasets(tmp_path / "nowhere") == []
    for version in ("v2", "v10"):
        write_dataset(tmp_path / version)
    (tmp_path / "v3").mkdir()
    (tmp_path / "notes.txt").write_text("not a version", "utf-8")
    found = list_datasets(tmp_path)
    assert [(info.version, info.documents, info.available) for info in found] == [
        ("v10", 2, True),
        ("v3", 0, False),
        ("v2", 2, True),
    ]
    assert found[1].problem is not None
    assert "missing" in found[1].problem


def test_the_committed_dataset() -> None:
    """The generator's extra keys are ignored; the counts are those of the specification."""
    from collections import Counter

    from app.config import REPO_ROOT

    root = REPO_ROOT / "evaluation" / "dataset" / "v1"
    if not (root / "ground_truth.json").is_file():
        pytest.skip("The dataset has not been generated.")
    truth = load_dataset(root).truth
    types = Counter(doc.doc_type for doc in truth.documents)
    lines = {doc.doc_type: len(doc.transactions) for doc in truth.documents if doc.transactions}
    assert len(truth.invoices()) == 100
    assert types["RECEIPT"] == 20
    assert len(truth.duplicate_pairs) == 10
    assert len(truth.payments) == 79
    assert lines == {"BANK_STATEMENT": 111, "TRANSACTION_LISTING": 94}


@pytest.mark.parametrize("version", ["../x", "..", "C:/x", "C:x", "v1/../../x", ".hidden"])
def test_versions_that_could_lead_elsewhere_are_refused(tmp_path: Path, version: str) -> None:
    with pytest.raises(DatasetError, match="is not a dataset version"):
        dataset_folder(tmp_path, version)


def test_an_absolute_path_is_refused(tmp_path: Path) -> None:
    with pytest.raises(DatasetError, match="is not a dataset version"):
        dataset_folder(tmp_path / "datasets", str(tmp_path))
    assert dataset_folder(tmp_path, "v1.2_final") == tmp_path / "v1.2_final"


def test_messages_name_paths_relative_to_the_dataset_directory(tmp_path: Path) -> None:
    """Messages reach the browser: never the server's absolute paths."""
    base = tmp_path / "datasets"
    root = base / "v8"
    root.mkdir(parents=True)
    with pytest.raises(DatasetError) as raised:
        load_dataset(root)
    assert str(raised.value) == "v8/ground_truth.json is missing. Generate the dataset first."
    (root / "ground_truth.json").write_text("{not json", "utf-8")
    with pytest.raises(DatasetError) as raised:
        load_dataset(root)
    assert str(raised.value).startswith("v8/ground_truth.json cannot be read: ")
    write_dataset(root, valid_truth(batch={"currency": "pounds"}))
    with pytest.raises(DatasetError) as raised:
        load_dataset(root)
    assert str(raised.value).startswith("v8/ground_truth.json is not valid: ")
    write_dataset(root)
    (root / "manifest.json").write_text("[]", "utf-8")
    with pytest.raises(DatasetError) as raised:
        load_dataset(root)
    assert str(raised.value).startswith("v8/manifest.json cannot be read: ")
    with pytest.raises(DatasetError) as raised:
        dataset_folder(base, "../x")
    problems = [str(raised.value)] + [info.problem or "" for info in list_datasets(base)]
    for message in problems:
        assert str(tmp_path) not in message
        assert str(tmp_path.as_posix()) not in message


def test_results_do_not_make_the_commit_dirty(tmp_path: Path) -> None:
    import shutil
    import subprocess

    from app.evaluation.environment import RESULTS_PATH, git_commit

    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not installed")

    def run(*arguments: str) -> None:
        subprocess.run([git, "-C", str(tmp_path), *arguments], check=True, capture_output=True)

    run("init", "-q")
    run(
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.com",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "x",
    )
    commit = git_commit(tmp_path)
    assert commit is not None
    assert not commit.endswith("-dirty")
    results = tmp_path / RESULTS_PATH
    results.mkdir(parents=True)
    (results / "20261222-101010-model.md").write_text("earlier run", "utf-8")
    assert git_commit(tmp_path) == commit
    (tmp_path / "changed.py").write_text("x = 1", "utf-8")
    assert git_commit(tmp_path) == f"{commit}-dirty"
