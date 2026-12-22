"""Stand-ins for OCR and the language model, which CI does not have."""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from PIL import Image

from app.engines.types import AiHint
from app.models import DocType
from app.pipelines.assist import MatchQuestion
from app.pipelines.types import (
    DateOrder,
    ExtractedField,
    ExtractionAttempt,
    ExtractionResult,
    LineItem,
    OcrEngine,
    PageText,
    PipelineError,
    RunStatus,
    TextSource,
    Token,
)
from app.services.processing import Engines

INVOICE_TEXT = "TAX INVOICE\nInvoice number INV-2026/0042\nBill to Example\nTotal due 1080.00"
RECEIPT_TEXT = "OFFICIAL RECEIPT\nReceipt number R-7\nPayment received with thanks\n50.00"

INVOICE = {
    "invoice_number": "INV-2026/0042",
    "supplier_name": "Northwind Supplies Ltd.",
    "supplier_tax_id": "T-1",
    "supplier_address": None,
    "invoice_date": "2026-01-08",
    "due_date": None,
    "currency": "MYR",
    "subtotal": "1000.00",
    "tax": "80.00",
    "total": "1080.00",
    "po_number": None,
}
RECEIPT = {
    "receipt_number": "R-7",
    "payee_name": "Northwind Supplies Ltd.",
    "payment_date": "2026-01-20",
    "amount": "50.00",
    "currency": "MYR",
    "payment_method": "Cash",
    "reference_text": None,
    "referenced_invoice_number": "INV-2026/0042",
}
LINES = (LineItem("Paper", 10, 5000, 50000), LineItem("Ink", 5, 10000, 50000))


def attempt(number: int = 1, status: RunStatus = RunStatus.SUCCESS) -> ExtractionAttempt:
    is_ok = status is RunStatus.SUCCESS
    return ExtractionAttempt(
        model_name="fake:1b",
        prompt_version="invoice-v1",
        schema_version="1.0",
        attempt=number,
        status=status,
        raw_response='{"total": "1080.00"}' if is_ok else "<script>not json",
        parsed={"total": "1080.00"} if is_ok else None,
        error=None if is_ok else "Expecting value",
        duration_ms=5,
    )


def record(
    values: dict[str, str | None],
    line_items: tuple[LineItem, ...] = (),
    issues: tuple[str, ...] = (),
    field_issues: dict[str, str] | None = None,
) -> ExtractionResult:
    return ExtractionResult(
        fields=tuple(
            ExtractedField(
                name=name,
                value=value,
                is_grounded=value is not None,
                page=1 if value else None,
                box=(0.1, 0.2, 0.3, 0.4) if value else None,
                issue=(field_issues or {}).get(name),
            )
            for name, value in values.items()
        ),
        line_items=line_items,
        issues=issues,
    )


class FakeReader:
    """Every file has ``pages`` pages of ``text``."""

    def __init__(self) -> None:
        self.text = INVOICE_TEXT
        self.pages = 1
        self.calls = 0
        # Called instead of returning at once, e.g. to fail or to wait.
        self.before: Callable[[], None] = lambda: None

    def read(
        self, path: Path, mime_type: str, image_dir: Path, on_page: Callable[[int, int], None]
    ) -> tuple[PageText, ...]:
        self.calls += 1
        assert path.is_file()
        self.before()
        for number in range(1, self.pages + 1):
            Image.new("RGB", (8, 8), "white").save(image_dir / f"{number}.png")
            on_page(number, self.pages)
        return tuple(
            PageText(
                number=number,
                source=TextSource.OCR,
                engine=OcrEngine.TESSERACT,
                text=self.text,
                tokens=(Token("INV-2026/0042", 0.9, (0.1, 0.2, 0.3, 0.4)),),
                mean_confidence=0.9,
            )
            for number in range(1, self.pages + 1)
        )


class FakeExtractor:
    """Returns ``results`` by document type. Items of ``failures`` are raised first, one a call."""

    def __init__(self) -> None:
        self.results = {
            DocType.INVOICE: record(INVOICE, LINES),
            DocType.RECEIPT: record(RECEIPT),
        }
        self.attempts: tuple[ExtractionAttempt, ...] = (attempt(),)
        self.failures: list[Exception] = []
        self.calls: list[tuple[DocType, str, DateOrder | None]] = []
        self.pages: tuple[PageText, ...] = ()
        self.before: Callable[[], None] = lambda: None
        self.thresholds: list[float] = []

    def extract(
        self,
        doc_type: DocType,
        pages: tuple[PageText, ...],
        batch_currency: str,
        date_order: DateOrder | None,
    ) -> tuple[ExtractionResult, tuple[ExtractionAttempt, ...]]:
        self.calls.append((doc_type, batch_currency, date_order))
        self.pages = pages
        self.before()
        if self.failures:
            raise self.failures.pop(0)
        return self.results[doc_type], self.attempts

    def needs_review(
        self, doc_type: DocType, result: ExtractionResult, threshold: float = 0.8
    ) -> bool:
        self.thresholds.append(threshold)
        return bool(result.issues) or any(field.issue for field in result.fields)

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"The test did not expect the model to be used for {name}")


class FakeAssistant:
    """Answers like the model would. ``down`` makes every question fail like an unreachable
    Ollama.
    """

    def __init__(self) -> None:
        self.hints: dict[int, AiHint] = {}
        self.explanation: str | None = "Option A names the invoice number; the others do not."
        self.down = False
        self.read: list[list[tuple[int, str]]] = []
        self.questions: list[MatchQuestion] = []
        self.before: Callable[[], None] = lambda: None

    @property
    def model(self) -> str:
        return "fake:1b"

    def read_descriptions(self, lines: Sequence[tuple[int, str]]) -> dict[int, AiHint]:
        self.read.append(list(lines))
        self.before()
        if self.down:
            raise PipelineError("LLM_UNAVAILABLE", "The model cannot be reached.")
        return {number: hint for number, hint in self.hints.items() if number in dict(lines)}

    def explain(self, question: MatchQuestion) -> str | None:
        self.questions.append(question)
        if self.down:
            raise PipelineError("LLM_UNAVAILABLE", "The model cannot be reached.")
        return self.explanation


def fake_engines() -> Engines:
    return Engines(FakeReader(), FakeExtractor())
