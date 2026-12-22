"""The synthetic evaluation dataset (docs/phase-4-contract.md 5.1): committed files, ground truth,
reproducibility, and that the app's deterministic parsers read the statement and the listing.
"""

import hashlib
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path
from types import ModuleType
from typing import Any

import pypdfium2 as pdfium
import pytest

from app.pipelines.extraction import Extractor
from app.pipelines.ocr import PageReader
from app.pipelines.statement_pdf import read_statement
from app.pipelines.tabular import import_rows, read_sheets, suggest_mapping
from app.pipelines.types import DateOrder, OcrEngine
from pipeline_support import PDF_MIME, FakeLlm

REPO = Path(__file__).resolve().parents[3]
DATASET = REPO / "evaluation" / "dataset" / "v1"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PERIOD = ("2026-03-01", "2026-04-30")


def load_generator() -> ModuleType:
    name = "generate_dataset"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            name, REPO / "evaluation" / "generate_dataset.py"
        )
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        # Dataclasses look their module up while the module is executed.
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


@pytest.fixture(scope="module")
def truth() -> dict[str, Any]:
    return json.loads((DATASET / "ground_truth.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def manifest() -> dict[str, Any]:
    return json.loads((DATASET / "manifest.json").read_text(encoding="utf-8"))


def of_type(truth: dict[str, Any], doc_type: str) -> list[dict[str, Any]]:
    return [document for document in truth["documents"] if document["doc_type"] == doc_type]


def one(truth: dict[str, Any], doc_type: str) -> dict[str, Any]:
    (document,) = of_type(truth, doc_type)
    return document


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- Committed files ---


def test_manifest_lists_every_file_with_its_hash(manifest: dict[str, Any]) -> None:
    assert manifest["dataset_name"] == "documatch-synthetic"
    assert manifest["dataset_version"] == "v1"
    assert manifest["generator"] == "evaluation/generate_dataset.py"
    on_disk = {
        path.relative_to(DATASET).as_posix()
        for path in DATASET.rglob("*")
        if path.is_file() and path.name != "manifest.json"
    }
    assert set(manifest["files"]) == on_disk
    wrong = [name for name, digest in manifest["files"].items() if sha256(DATASET / name) != digest]
    assert wrong == []


def test_every_document_is_in_the_manifest(truth: dict[str, Any], manifest: dict[str, Any]) -> None:
    listed = {f"documents/{document['file']}" for document in truth["documents"]}
    assert listed == {name for name in manifest["files"] if name.startswith("documents/")}


# --- Contents as the contract asks ---


def test_counts(truth: dict[str, Any]) -> None:
    invoices = of_type(truth, "INVOICE")
    assert len(invoices) == 100
    templates = Counter(document["template"] for document in invoices)
    assert len(templates) >= 5
    scanned = sum(document["scanned"] for document in invoices)
    assert 25 <= scanned <= 35
    assert any(document["pages"] > 1 for document in invoices)
    kinds = Counter(pair["kind"] for pair in truth["duplicate_pairs"])
    assert kinds == {"EXACT_RERENDER": 5, "NEAR_DUPLICATE": 5}
    receipts = of_type(truth, "RECEIPT")
    assert 18 <= len(receipts) <= 22
    suffixes = Counter(Path(document["file"]).suffix for document in receipts)
    assert suffixes[".pdf"] > 0
    assert suffixes[".jpg"] > 0
    assert one(truth, "BANK_STATEMENT")["file"].endswith(".pdf")
    assert one(truth, "TRANSACTION_LISTING")["file"].endswith(".xlsx")
    payments = Counter(payment["kind"] for payment in truth["payments"])
    assert payments["FEE_REDUCED"] == 5
    assert payments["MULTI_INVOICE"] == 3
    split = Counter(
        allocation["invoice"]
        for payment in truth["payments"]
        if payment["kind"] == "SPLIT"
        for allocation in payment["allocations"]
    )
    assert len(split) == 3
    assert set(split.values()) == {2}
    paid = {a["invoice"] for payment in truth["payments"] for a in payment["allocations"]}
    assert 75 <= len(paid) <= 85
    in_payments = {key for payment in truth["payments"] for key in payment["transactions"]}
    lines = one(truth, "BANK_STATEMENT")["transactions"]
    assert sum(line["key"] not in in_payments for line in lines) >= 10
    assert any(line["direction"] == "CREDIT" for line in lines)


def test_batch_and_currency(truth: dict[str, Any]) -> None:
    assert truth["batch"] == {
        "currency": "GBP",
        "period_start": PERIOD[0],
        "period_end": PERIOD[1],
        "date_order": "DMY",
    }
    for document in of_type(truth, "INVOICE"):
        assert document["invoice"]["currency"] == "GBP"
    for document in of_type(truth, "RECEIPT"):
        assert document["receipt"]["currency"] == "GBP"


def test_invoice_amounts_add_up(truth: dict[str, Any]) -> None:
    for document in of_type(truth, "INVOICE"):
        invoice = document["invoice"]
        assert invoice["subtotal_minor"] + invoice["tax_minor"] == invoice["total_minor"]
        assert invoice["total_minor"] > 0


def test_scans_have_no_text_layer(truth: dict[str, Any]) -> None:
    for document in of_type(truth, "INVOICE"):
        pdf = pdfium.PdfDocument(DATASET / "documents" / document["file"])
        try:
            assert len(pdf) == document["pages"]
            text = "".join(pdf[index].get_textpage().get_text_range() for index in range(len(pdf)))
        finally:
            pdf.close()
        assert bool(text.strip()) is not document["scanned"], document["file"]


# --- The ground truth holds together ---


def test_payments_point_to_existing_lines_and_invoices(truth: dict[str, Any]) -> None:
    statement = {line["key"]: line for line in one(truth, "BANK_STATEMENT")["transactions"]}
    listing = {line["key"]: line for line in one(truth, "TRANSACTION_LISTING")["transactions"]}
    lines = statement | listing
    invoices = {document["file"]: document for document in of_type(truth, "INVOICE")}
    used: list[str] = []
    for payment in truth["payments"]:
        keys = payment["transactions"]
        assert keys
        assert all(key in lines for key in keys)
        assert sum(key in statement for key in keys) <= 1
        assert sum(key in listing for key in keys) <= 1
        for key in keys:
            assert lines[key]["amount_minor"] == payment["amount_minor"]
            assert lines[key]["direction"] == "DEBIT"
            assert PERIOD[0] <= lines[key]["txn_date"] <= PERIOD[1]
        twins = [listing[key] for key in keys if key in listing]
        statement_keys = [key for key in keys if key in statement]
        for twin in twins:
            assert twin["same_payment_as"] == (statement_keys[0] if statement_keys else None)
        allocated = sum(allocation["amount_minor"] for allocation in payment["allocations"])
        assert allocated == payment["amount_minor"] + payment["fee_minor"]
        assert (payment["fee_minor"] > 0) is (payment["kind"] == "FEE_REDUCED")
        for allocation in payment["allocations"]:
            assert allocation["invoice"] in invoices
        used += keys
    assert len(used) == len(set(used)), "a line belongs to one payment at most"


def test_allocations_settle_each_paid_invoice(truth: dict[str, Any]) -> None:
    totals = {
        document["file"]: document["invoice"]["total_minor"]
        for document in of_type(truth, "INVOICE")
    }
    paid: Counter[str] = Counter()
    for payment in truth["payments"]:
        for allocation in payment["allocations"]:
            paid[allocation["invoice"]] += allocation["amount_minor"]
        if payment["kind"] == "MULTI_INVOICE":
            assert len(payment["allocations"]) >= 2
        else:
            assert len(payment["allocations"]) == 1
    assert all(paid[file] == totals[file] for file in paid)


def test_listing_twins_are_the_same_money(truth: dict[str, Any]) -> None:
    statement = {line["key"]: line for line in one(truth, "BANK_STATEMENT")["transactions"]}
    twins = [
        line
        for line in one(truth, "TRANSACTION_LISTING")["transactions"]
        if line["same_payment_as"] is not None
    ]
    assert twins
    for line in twins:
        other = statement[line["same_payment_as"]]
        assert (other["amount_minor"], other["direction"]) == (
            line["amount_minor"],
            line["direction"],
        )
    assert len({line["same_payment_as"] for line in twins}) == len(twins)


def test_duplicate_pairs(truth: dict[str, Any]) -> None:
    invoices = {document["file"]: document["invoice"] for document in of_type(truth, "INVOICE")}
    paid = {a["invoice"] for payment in truth["payments"] for a in payment["allocations"]}
    copies = []
    for pair in truth["duplicate_pairs"]:
        original, copy = pair["files"]
        assert original in invoices
        assert copy in invoices
        assert original != copy
        assert (DATASET / "documents" / copy).read_bytes() != (
            DATASET / "documents" / original
        ).read_bytes()
        first, second = invoices[original], invoices[copy]
        assert first["total_minor"] == second["total_minor"]
        if pair["kind"] == "EXACT_RERENDER":
            assert first == second
        else:
            assert first != second
        copies.append(copy)
    assert len(set(copies)) == len(copies)
    assert not paid & set(copies), "a duplicate copy has no payment of its own"


def test_duplicate_cases_are_varied(truth: dict[str, Any]) -> None:
    cases = Counter(pair["case"] for pair in truth["duplicate_pairs"])
    near = {p["case"] for p in truth["duplicate_pairs"] if p["kind"] == "NEAR_DUPLICATE"}
    assert len(near) == 5
    assert {"REISSUED_NEW_NUMBER", "NUMBER_SUFFIX"} <= near
    assert sum(cases.values()) == 10


def test_hard_negatives(truth: dict[str, Any]) -> None:
    invoices = {document["file"]: document["invoice"] for document in of_type(truth, "INVOICE")}
    duplicates = {frozenset(pair["files"]) for pair in truth["duplicate_pairs"]}
    in_pairs = {file for pair in truth["duplicate_pairs"] for file in pair["files"]}
    paid = {a["invoice"] for payment in truth["payments"] for a in payment["allocations"]}
    groups = truth["hard_negatives"]
    assert sum(len(group["files"]) for group in groups) >= 6
    kinds = Counter(group["kind"] for group in groups)
    assert kinds["RECURRING_SAME_TOTAL"] >= 3
    assert kinds["SAME_TOTAL_OTHER_SUPPLIER"] >= 1
    for group in groups:
        files = group["files"]
        found = [invoices[file] for file in files]
        assert len({invoice["total_minor"] for invoice in found}) == 1
        assert len({invoice["invoice_number"] for invoice in found}) == len(files)
        assert not set(files) & in_pairs, "look-alikes are neither originals nor copies"
        assert not any(frozenset((a, b)) in duplicates for a in files for b in files if a < b)
        assert set(files) & paid, "look-alikes are paid like other invoices"
        suppliers = {invoice["supplier_name"] for invoice in found}
        dates = sorted(invoice["invoice_date"] for invoice in found)
        if group["kind"] == "RECURRING_SAME_TOTAL":
            assert len(suppliers) == 1
            assert len(files) >= 2
            assert [day[5:7] for day in dates] == sorted({day[5:7] for day in dates})
        else:
            assert len(suppliers) == len(files)
            assert len(set(dates)) == 1


def test_receipt_card_lines_exist(truth: dict[str, Any]) -> None:
    statement = {line["key"]: line for line in one(truth, "BANK_STATEMENT")["transactions"]}
    in_payments = {key for payment in truth["payments"] for key in payment["transactions"]}
    for document in of_type(truth, "RECEIPT"):
        key = document["card_payment_line"]
        if key is not None:
            assert statement[key]["amount_minor"] == document["receipt"]["total_minor"]
            assert key not in in_payments


# --- The generator ---

SAMPLE = (
    "bank-statement.pdf",
    "transaction-listing.xlsx",
)


def sample_files(truth: dict[str, Any]) -> list[str]:
    """A few documents of each kind, so that the test stays quick."""
    invoices = of_type(truth, "INVOICE")
    receipts = of_type(truth, "RECEIPT")
    chosen = [
        next(d for d in invoices if not d["scanned"])["file"],
        next(d for d in invoices if d["scanned"])["file"],
        next(d for d in invoices if d["pages"] > 1)["file"],
        *truth["duplicate_pairs"][4]["files"],
        *(next(d for d in receipts if d["capture"] == kind)["file"] for kind in ("pdf", "photo")),
        next(d for d in receipts if d["capture"] == "scan")["file"],
    ]
    return [*chosen, *SAMPLE]


def test_generator_is_reproducible(
    truth: dict[str, Any], manifest: dict[str, Any], tmp_path: Path
) -> None:
    generator = load_generator()
    files = sample_files(truth)
    runs = []
    for name in ("first", "second"):
        generator.generate(tmp_path / name, only=files)
        runs.append(tmp_path / name)
    for file in files:
        first = runs[0] / "documents" / file
        assert first.read_bytes() == (runs[1] / "documents" / file).read_bytes(), file
        # The committed files were made on Windows. Elsewhere the compression libraries write other
        # bytes for the same content, so only the run-to-run check above applies there.
        if sys.platform == "win32":
            assert sha256(first) == manifest["files"][f"documents/{file}"], file
    for run in runs:
        assert sha256(run / "ground_truth.json") == manifest["files"]["ground_truth.json"]


# --- The app's deterministic parsers ---


def test_statement_reads_as_the_ground_truth(truth: dict[str, Any], tmp_path: Path) -> None:
    document = one(truth, "BANK_STATEMENT")
    path = DATASET / "documents" / document["file"]
    reader = PageReader(OcrEngine.PADDLEOCR, "en", engines=[])
    pages = reader.read(path, PDF_MIME, tmp_path / "pages", lambda *_: None)
    llm = FakeLlm()
    result, attempts = read_statement(path, pages, DateOrder.DMY, Extractor(llm))
    assert (result.used_llm, attempts, llm.calls) == (False, (), [])
    assert result.skipped == ()
    assert result.issues == ()
    assert (result.opening_minor, result.closing_minor) == (
        document["opening_balance_minor"],
        document["closing_balance_minor"],
    )
    read = [
        (row.txn_date, row.direction, row.amount_minor, row.description, row.balance_minor)
        for row in result.rows
    ]
    expected = [
        (t["txn_date"], t["direction"], t["amount_minor"], t["description"], t["balance_minor"])
        for t in document["transactions"]
    ]
    assert read == expected


def test_listing_imports_as_the_ground_truth(truth: dict[str, Any]) -> None:
    document = one(truth, "TRANSACTION_LISTING")
    sheets = read_sheets(DATASET / "documents" / document["file"], XLSX_MIME)
    mapping, unclear = suggest_mapping(sheets[0], DateOrder.DMY)
    assert unclear == []
    assert mapping is not None
    result = import_rows(sheets[0], mapping)
    assert result.issues == ()
    read = [
        (row.txn_date, row.direction, row.amount_minor, row.description, row.reference)
        for row in result.rows
    ]
    expected = [
        (t["txn_date"], t["direction"], t["amount_minor"], t["description"], t["reference"])
        for t in document["transactions"]
    ]
    assert read == expected
    assert [row.balance_minor for row in result.rows] == [
        t["balance_minor"] for t in document["transactions"]
    ]
