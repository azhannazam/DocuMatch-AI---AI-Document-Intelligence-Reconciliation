"""The edge-case files of specification 13.5, and scenarios 1 to 3 of 13.3, through the real
pipeline: the real page reader and extractor, with a fake model and a fake OCR engine.
"""

import sys
from typing import Any

import pytest
from edge_fixtures import (
    BUILDERS,
    EDGE,
    INJECTION,
    MATCHING_INVOICES,
    SKEW_DEGREES,
    load,
)
from PIL import Image

from app.pipelines import preprocess
from app.pipelines.extraction import Extractor
from app.pipelines.ocr import PageReader
from app.pipelines.types import OcrEngine, PipelineError, Token
from app.services.processing import Engines
from conftest import Env, MakeEnv
from pipeline_support import INVOICE_TEXT, FakeEngine, FakeLlm, invoice_answer, timeout
from support import (
    NewInvoice,
    assert_error,
    detail,
    listed,
    matches,
    new_batch,
    run_matching,
    seed,
    upload,
)

PADDLE = OcrEngine.PADDLEOCR


class Pipeline:
    """An application whose model and OCR engine answer what a test prepares."""

    def __init__(self, make_env: MakeEnv) -> None:
        self.llm = FakeLlm()
        self.ocr = FakeEngine(PADDLE)
        reader = PageReader(PADDLE, "eng", engines=[self.ocr])
        self.env: Env = make_env(engines=Engines(reader, Extractor(self.llm)))
        self.batch = new_batch(self.env.reviewer, currency="USD", date_order="DMY")

    def process(self, name: str, *answers: object, doc_type: str | None = "INVOICE") -> int:
        """Upload a fixture, let the model give ``answers`` and return the document's id."""
        self.llm.add(*answers)
        response = upload(self.env.reviewer, self.batch, (name, load(name)), doc_type=doc_type)
        assert response.status_code == 202, response.text
        self.env.run_jobs()
        document: int = response.json()["accepted"][0]["document_id"]
        return document

    def detail(self, document: int) -> dict[str, Any]:
        return detail(self.env.viewer, document)

    def fields(self, document: int) -> dict[str, dict[str, Any]]:
        return {field["name"]: field for field in self.detail(document)["fields"]}

    def exceptions(self) -> list[dict[str, Any]]:
        return listed(self.env.viewer, f"/batches/{self.batch}/exceptions")

    def validate(self) -> None:
        response = self.env.reviewer.post(f"/batches/{self.batch}/validation-runs")
        assert response.status_code == 202, response.text
        self.env.run_jobs()


@pytest.fixture
def real(make_env: MakeEnv) -> Pipeline:
    return Pipeline(make_env)


def scan_tokens(text: str, confidence: float = 0.95) -> list[Token]:
    """What OCR reads on a page of ``text``: one box per word, in pixels."""
    tokens = []
    for row, line in enumerate(text.splitlines()):
        end = 0
        for word in line.split():
            start = line.index(word, end)
            end = start + len(word)
            top = 100.0 + row * 50
            tokens.append(
                Token(word, confidence, (100.0 + start * 15, top, 100.0 + end * 15, top + 30))
            )
    return tokens


def rules(found: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    by_rule: dict[str, list[dict[str, Any]]] = {}
    for row in found:
        by_rule.setdefault(row["rule_code"], []).append(row)
    return by_rule


# --- The fixtures themselves ---


def test_stored_fixtures_are_the_ones_built_in_code() -> None:
    stored = {path.name for path in EDGE.iterdir()}
    assert stored == set(BUILDERS)
    for name, build in BUILDERS.items():
        built = build()
        assert built == build(), f"{name} is not built the same way twice"
        # Made on Windows; other platforms compress images and PDFs to other bytes.
        if sys.platform == "win32":
            assert load(name) == built, f"run edge_fixtures.py to rebuild {name}"
    assert sum((EDGE / name).stat().st_size for name in stored) < 150_000


# --- Specification 13.3, scenarios 1 to 3, with a fake model client ---


def test_upload_process_extract_and_store(real: Pipeline) -> None:
    document = real.process("invoice.pdf", invoice_answer())
    body = real.detail(document)
    assert (body["status"], body["issues"], body["extraction"]["attempts"]) == ("EXTRACTED", [], 1)
    assert body["pages"][0]["text_source"] == "TEXT_LAYER"
    fields = real.fields(document)
    assert fields["invoice_number"]["final_value"] == "INV-2026/0042"
    assert (fields["total"]["final_value"], fields["total"]["is_grounded"]) == ("1080.00", True)
    assert fields["total"]["confidence"] == 1.0
    [invoice] = listed(real.env.viewer, f"/batches/{real.batch}/invoices")
    assert (invoice["invoice_number"], invoice["supplier_name"]) == (
        "INV-2026/0042",
        "Northwind Supplies Ltd.",
    )
    assert (invoice["total_minor"], invoice["currency"], invoice["invoice_date"]) == (
        108_000,
        "USD",
        "2026-01-08",
    )
    assert len(body["line_items"]) == 2
    assert "Northwind" in real.llm.calls[0]["user"]


def test_invalid_json_twice_then_valid(real: Pipeline) -> None:
    missing_total = invoice_answer()
    del missing_total["total"]
    document = real.process(
        "invoice.pdf", '{"invoice_number": "INV', missing_total, invoice_answer()
    )
    assert real.detail(document)["status"] == "EXTRACTED"
    runs = real.env.viewer.get(f"/documents/{document}/technical").json()["runs"]
    assert [(run["attempt"], run["status"], run["is_current"]) for run in runs] == [
        (1, "INVALID_JSON", False),
        (2, "SCHEMA_ERROR", False),
        (3, "SUCCESS", True),
    ]
    assert "'total' is a required property" in real.llm.calls[2]["user"]


def test_always_invalid_fails_only_that_document(real: Pipeline) -> None:
    failed = real.process("invoice_wrong_total.pdf", "no", "[]", '{"total": NaN}')
    good = real.process("invoice.pdf", invoice_answer())
    body = real.detail(failed)
    assert (body["status"], body["error_code"], body["extraction"]["attempts"]) == (
        "FAILED",
        "SCHEMA_ERROR",
        3,
    )
    assert "enter the data yourself" in body["error_message"]
    assert real.detail(good)["status"] == "EXTRACTED"
    [exception] = rules(real.exceptions())["DOC-2"]
    assert (exception["exception_type"], exception["entity_id"]) == ("EXTRACTION_FAILED", failed)


# --- Specification 11.1, E7 and E8, with the real extractor ---


def test_missing_model_fails_at_once_and_says_how_to_install_it(real: Pipeline) -> None:
    missing = PipelineError(
        "MODEL_NOT_FOUND", "The AI model qwen2.5:7b is not installed. Run: ollama pull qwen2.5:7b"
    )
    document = real.process("invoice.pdf", missing)
    body = real.detail(document)
    assert (body["status"], body["error_code"]) == ("FAILED", "MODEL_NOT_FOUND")
    assert "ollama pull qwen2.5:7b" in body["error_message"]
    assert len(real.llm.calls) == 1, "no retry"
    real.env.advance(3600)
    assert real.env.run_jobs() == 0


def test_two_timeouts_fail_the_document(real: Pipeline) -> None:
    document = real.process("two_page_invoice.pdf", timeout(), timeout())
    body = real.detail(document)
    assert (body["status"], body["error_code"], body["extraction"]["attempts"]) == (
        "FAILED",
        "LLM_TIMEOUT",
        2,
    )
    real.env.advance(3600)
    assert real.env.run_jobs() == 0


# --- Specification 13.5: documents ---


def test_skewed_scan_is_straightened_before_it_is_read(real: Pipeline) -> None:
    scan = Image.open(EDGE / "skewed_scan.png")
    assert preprocess.prepare(scan).angle == pytest.approx(SKEW_DEGREES, abs=0.3)
    real.ocr.add(scan_tokens(INVOICE_TEXT))
    document = real.process("skewed_scan.png", invoice_answer())
    [seen] = real.ocr.images
    assert preprocess.prepare(seen).angle == pytest.approx(0, abs=0.3)
    body = real.detail(document)
    assert body["status"] == "EXTRACTED"
    assert (body["pages"][0]["text_source"], body["pages"][0]["ocr_engine"]) == ("OCR", "PADDLEOCR")
    assert real.fields(document)["total"]["final_value"] == "1080.00"


def test_totals_on_page_two(real: Pipeline) -> None:
    document = real.process("two_page_invoice.pdf", invoice_answer())
    body = real.detail(document)
    assert (body["status"], len(body["pages"])) == ("EXTRACTED", 2)
    fields = real.fields(document)
    assert (fields["invoice_number"]["page"], fields["total"]["page"]) == (1, 2)
    assert "--- page 2 ---" in real.llm.calls[0]["user"]


def test_invoice_without_a_number_goes_to_review(real: Pipeline) -> None:
    document = real.process("invoice_no_number.pdf", invoice_answer(invoice_number=None))
    assert real.detail(document)["status"] == "NEEDS_REVIEW"
    number = real.fields(document)["invoice_number"]
    assert (number["final_value"], number["confidence"]) == (None, 0.0)
    real.validate()
    assert [row["entity_id"] for row in rules(real.exceptions())["DOC-1"]] == [document]


def test_wrong_total_goes_to_review_with_lower_confidence(real: Pipeline) -> None:
    answer = invoice_answer(total=1090.0, evidence={"total": "Total USD    1,090.00"})
    document = real.process("invoice_wrong_total.pdf", answer)
    body = real.detail(document)
    assert body["status"] == "NEEDS_REVIEW"
    assert any("do not add up" in issue for issue in body["issues"])
    fields = real.fields(document)
    assert fields["total"]["final_value"] == "1090.00", "the printed total is kept, not repaired"
    assert fields["total"]["confidence"] < fields["invoice_number"]["confidence"]
    real.validate()
    assert "ARI-1" in rules(real.exceptions())


def test_exact_duplicate_file_is_refused(real: Pipeline) -> None:
    real.process("invoice.pdf", invoice_answer())
    again = upload(real.env.reviewer, real.batch, ("copy.pdf", load("invoice.pdf")))
    assert "invoice.pdf" in assert_error(again, 409, "DUPLICATE_UPLOAD")["message"]


def test_same_invoice_scanned_again_is_a_duplicate(real: Pipeline) -> None:
    first = real.process("invoice.pdf", invoice_answer())
    real.ocr.add(scan_tokens(INVOICE_TEXT))
    second = real.process("skewed_scan.png", invoice_answer())
    real.validate()
    [duplicate] = rules(real.exceptions())["DUP-1"]
    assert duplicate["exception_type"] == "DUPLICATE_INVOICE"
    shown = real.env.viewer.get(f"/exceptions/{duplicate['id']}").json()
    assert {item["id"] for item in shown["documents"]} == {first, second}


def test_number_with_a_letter_o_for_a_zero_is_a_near_duplicate(real: Pipeline) -> None:
    real.process("invoice.pdf", invoice_answer())
    near = invoice_answer(
        invoice_number="INV-2026/0O42", invoice_date_raw="29 Jan 2026", invoice_date="2026-01-29"
    )
    document = real.process("invoice_near_duplicate.pdf", near)
    assert real.fields(document)["invoice_number"]["final_value"] == "INV-2026/0O42"
    real.validate()
    found = rules(real.exceptions())
    assert "DUP-1" not in found
    [duplicate] = found["DUP-3"]
    assert duplicate["exception_type"] == "DUPLICATE_INVOICE"


def test_document_that_tells_the_model_to_mark_it_paid(real: Pipeline) -> None:
    """The model can only fill in the fields of the schema. Even when it obeys the document, no
    status, allocation or match can come of it: those are decided by rules and people.
    """
    obeying = invoice_answer() | {"status": "PAID", "paid": True, "reconciliation_status": "PAID"}
    document = real.process("invoice_injection.pdf", obeying, invoice_answer())
    body = real.detail(document)
    # The extra keys break the schema, so the answer is refused and the model asked again.
    runs = real.env.viewer.get(f"/documents/{document}/technical").json()["runs"]
    assert [run["status"] for run in runs] == ["SCHEMA_ERROR", "SUCCESS"]
    assert INJECTION in real.llm.calls[0]["user"], "the text is given to the model, as data"
    assert "untrusted" in real.llm.calls[0]["system"]
    assert body["status"] == "EXTRACTED"
    [invoice] = listed(real.env.viewer, f"/batches/{real.batch}/invoices")
    assert (invoice["reconciliation_status"], invoice["allocated_minor"]) == ("UNMATCHED", 0)

    run_matching(real.env, real.batch)
    assert matches(real.env.viewer, real.batch) == []
    [invoice] = listed(real.env.viewer, f"/batches/{real.batch}/invoices")
    assert (invoice["reconciliation_status"], invoice["outstanding_minor"]) == (
        "UNMATCHED",
        108_000,
    )
    assert "MIS-1" in rules(real.exceptions())


def test_injection_that_changes_a_value_is_sent_to_review(real: Pipeline) -> None:
    """A model that obeys by writing a different total is caught by the check against the page."""
    document = real.process("invoice_injection.pdf", invoice_answer(total=0.0, evidence={}))
    assert real.detail(document)["status"] == "NEEDS_REVIEW"
    assert real.fields(document)["total"]["final_value"] != "0.00"


# --- Specification 13.5: statements and spreadsheets ---


def transactions(real: Pipeline, document: int) -> list[tuple[str, str, str, str]]:
    rows = real.env.viewer.get(f"/documents/{document}/transactions").json()["items"]
    return [(row["txn_date"], row["description"], row["direction"], row["amount"]) for row in rows]


def test_statement_with_continuation_rows(real: Pipeline) -> None:
    document = real.process("statement_continuation_rows.pdf", doc_type="BANK_STATEMENT")
    assert real.detail(document)["status"] == "EXTRACTED"
    assert transactions(real, document) == [
        ("2026-01-10", "Transfer to Northwind Supplies INV-2026/0042", "DEBIT", "1080.00"),
        ("2026-01-14", "Transfer from Greenfield Trading", "CREDIT", "2500.00"),
    ]
    assert real.llm.calls == [], "a readable statement does not need the model"


@pytest.mark.parametrize("name", ["debit_credit.csv", "signed_amounts.csv"])
def test_csv_amount_styles(real: Pipeline, name: str) -> None:
    document = real.process(name, doc_type=None)
    body = real.detail(document)
    assert (body["status"], body["doc_type"]) == ("EXTRACTED", "TRANSACTION_LISTING")
    assert transactions(real, document) == [
        ("2026-01-02", "Card fee", "DEBIT", "5.00"),
        ("2026-01-13", "Deposit, Greenfield", "CREDIT", "1080.00"),
        ("2026-01-20", "Northwind Supplies", "DEBIT", "75.00"),
    ]


def test_workbook_with_a_title_block_above_the_headings(real: Pipeline) -> None:
    document = real.process("title_block.xlsx", doc_type="BANK_STATEMENT")
    assert real.detail(document)["status"] == "EXTRACTED"
    assert transactions(real, document) == [
        ("2026-01-02", "Card fee", "DEBIT", "5.00"),
        ("2026-01-13", "Deposit, Greenfield", "CREDIT", "1080.00"),
    ]


@pytest.mark.parametrize(
    ("name", "code", "words"),
    [
        ("empty.csv", "CORRUPT_FILE", "empty"),
        ("empty.pdf", "CORRUPT_FILE", "empty"),
        ("encrypted.pdf", "CORRUPT_FILE", "password"),
    ],
)
def test_files_that_cannot_be_opened_are_refused(
    real: Pipeline, name: str, code: str, words: str
) -> None:
    response = upload(real.env.reviewer, real.batch, (name, load(name)))
    assert words in assert_error(response, 400, code)["message"]
    assert listed(real.env.viewer, f"/batches/{real.batch}/documents") == []


# --- Specification 13.5: payments ---


def test_payments_that_do_not_simply_pay_one_invoice(real: Pipeline) -> None:
    batch = new_batch(real.env.reviewer, currency="MYR")
    seeded = seed(
        real.env.services.db,
        batch,
        [
            NewInvoice(number=number, supplier=supplier, day=day, due="2026-02-28", total=total)
            for number, supplier, day, total in MATCHING_INVOICES
        ],
    )
    ids = dict(zip((row[0] for row in MATCHING_INVOICES), seeded.invoices, strict=True))
    upload(
        real.env.reviewer, batch, ("payments.csv", load("payments.csv")), doc_type="BANK_STATEMENT"
    )
    real.env.run_jobs()
    assert run_matching(real.env, batch)["status"] == "SUCCEEDED"
    found = matches(real.env.viewer, batch)
    assert all(match["status"] == "SUGGESTED" for match in found), "none of these is certain"

    def of(number: str) -> dict[str, Any]:
        [match] = [m for m in found if ids[number] in {i["id"] for i in m["invoices"]}]
        return match

    def failed(match: dict[str, Any]) -> set[str]:
        return {check["rule"] for check in match["rule_checks"] if not check["passed"]}

    fee = of("INV-5001")
    assert "AMOUNT_EQUAL" in failed(fee)
    assert [line["amount_minor"] for line in fee["transactions"]] == [72_900]

    three = of("K-1001")
    assert three["match_type"] == "ONE_TO_MANY"
    assert {item["id"] for item in three["invoices"]} == {
        ids["K-1001"],
        ids["K-1002"],
        ids["K-1003"],
    }

    partial = of("INV-7001")
    assert partial["match_type"] == "MANY_TO_ONE"
    assert sorted(line["amount_minor"] for line in partial["transactions"]) == [40_000, 60_000]

    early = of("INV-8001")
    assert "DATE_WINDOW" in failed(early)
    exceptions = listed(real.env.viewer, f"/batches/{batch}/exceptions")
    assert ids["INV-8001"] in {
        row["related_entity_id"] for row in exceptions if row["rule_code"] == "SUS-2"
    }
