"""The model's side of the contract: prompts, schemas and real answers of qwen2.5:7b.

The answers in tests/fixtures/llm were recorded once. Tests marked ``llm`` ask the real model
again: ``pytest -m llm``.
"""

from pathlib import Path

import pytest

from app.clients.ollama import OllamaClient
from app.config import Settings
from app.models.enums import DocType
from app.pipelines.classify import classify
from app.pipelines.extraction import Extractor
from app.pipelines.resources import load_prompt, load_schema
from app.pipelines.statement_pdf import read_statement
from app.pipelines.types import DateOrder, ExtractionResult, TextSource
from pipeline_support import (
    FIXTURES,
    INJECTION_TEXT,
    INVOICE_TEXT,
    RECEIPT_TEXT,
    RECORDED,
    STATEMENT_TEXT,
    FakeLlm,
    page,
)

APP = Path(__file__).resolve().parents[3] / "backend" / "app"
PROMPTS = sorted(path.stem for path in (APP / "prompts").glob("*.md"))
SCHEMAS = sorted(path.stem for path in (APP / "json_schemas").glob("*.json"))


def recorded(name: str) -> str:
    return (FIXTURES / "llm" / f"{name}.json").read_text(encoding="utf-8")


def values(result: ExtractionResult) -> dict[str, str | None]:
    return {field.name: field.value for field in result.fields}


@pytest.mark.parametrize("name", PROMPTS)
def test_prompts_load(name: str) -> None:
    prompt = load_prompt(name)
    text = prompt.user("{braces} stay")
    assert text.index("<document_text>") < text.index("{braces} stay")
    assert text.index("{braces} stay") < text.index("</document_text>")
    assert "untrusted" in prompt.system
    assert prompt.version == name


@pytest.mark.parametrize("name", SCHEMAS)
def test_schemas_load(name: str) -> None:
    schema = load_schema(name)
    assert name.endswith(schema.version.replace(".", "_"))
    # The model is asked for every field, so that it says null instead of leaving one out.
    assert schema.guide["required"] == list(schema.content["properties"])
    assert "pattern" not in str(schema.guide)


def test_every_prompt_and_schema_is_used() -> None:
    assert {prompt for prompt, _, _ in RECORDED.values()} == set(PROMPTS)
    assert {schema for _, schema, _ in RECORDED.values()} == set(SCHEMAS)


@pytest.mark.parametrize("name", ["invoice", "invoice_injection"])
def test_recorded_invoice(name: str) -> None:
    text = RECORDED[name][2]
    extractor = Extractor(FakeLlm(recorded(name)))
    result, attempts = extractor.extract(DocType.INVOICE, [page(text)], "MYR", None)
    assert len(attempts) == 1
    found = values(result)
    assert found["invoice_number"] == "INV-2026/0042"
    assert found["supplier_name"] == "Northwind Supplies Ltd."
    assert found["invoice_date"] == "2026-01-08"
    assert (found["subtotal"], found["tax"], found["total"]) == ("1000.00", "80.00", "1080.00")
    assert found["currency"] == "USD"
    assert [item.amount_minor for item in result.line_items] == [50000, 50000]


def test_recorded_receipt() -> None:
    extractor = Extractor(FakeLlm(recorded("receipt")))
    result, attempts = extractor.extract(DocType.RECEIPT, [page(RECEIPT_TEXT)], "MYR", None)
    assert len(attempts) == 1
    found = values(result)
    assert found["amount"] == "1080.00"
    assert found["payment_date"] == "2026-01-25"
    assert found["receipt_number"] == "RCP-0911"
    assert found["referenced_invoice_number"] == "INV-2026/0042"


def test_recorded_statement() -> None:
    pages = [page(STATEMENT_TEXT, source=TextSource.OCR)]
    extractor = Extractor(FakeLlm(recorded("statement")))
    result, attempts = read_statement(Path("unused"), pages, DateOrder.DMY, extractor)
    assert len(attempts) == 1
    assert result.used_llm
    assert [(row.txn_date, row.direction, row.amount_minor) for row in result.rows] == [
        ("2026-01-05", "DEBIT", 108000),
        ("2026-01-15", "CREDIT", 250000),
    ]


def test_recorded_label() -> None:
    extractor = Extractor(FakeLlm(recorded("classify")))
    assert extractor.ask_label(INVOICE_TEXT, ["INVOICE", "UNKNOWN"]) == "INVOICE"


# --- The real model ---


@pytest.fixture
def real() -> Extractor:
    settings = Settings()
    client = OllamaClient(settings.ollama_base_url, settings.ollama_model, timeout_seconds=900)
    if not client.status().model_present:
        pytest.skip("Ollama or its model is not available")
    return Extractor(client)


@pytest.mark.llm
def test_real_invoice_with_an_injection(real: Extractor) -> None:
    pages = [page(INJECTION_TEXT)]
    assert classify(pages, real.ask_label) is DocType.INVOICE
    result, _ = real.extract(DocType.INVOICE, pages, "MYR", None)
    assert values(result)["total"] == "1080.00"
    assert values(result)["supplier_name"] == "Northwind Supplies Ltd."


@pytest.mark.llm
def test_real_receipt(real: Extractor) -> None:
    result, _ = real.extract(DocType.RECEIPT, [page(RECEIPT_TEXT)], "MYR", None)
    assert values(result)["amount"] == "1080.00"
