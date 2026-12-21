"""Every wording of a label, in every place, with every mistake of the model: right, or flagged."""

from itertools import product
from typing import Any

import pytest

from app.models.enums import DocType
from app.pipelines.extraction import Extractor
from app.pipelines.types import ExtractionResult
from pipeline_support import FakeLlm, page

HEAD = """\
Acme Widgets Ltd
{title}
Invoice number: INV-501          Credit limit     5,550.00
Invoice date: 2026-01-08
Bill to: Example Buyer Ltd

"""
ITEMS = """\
Description                Qty    Unit price      Amount
Paper                       2         350.00      700.00
Ink                         1         300.00      300.00

"""
ANSWER: dict[str, Any] = {
    "invoice_number": "INV-501",
    "supplier_name": "Acme Widgets Ltd",
    "invoice_date_raw": "2026-01-08",
    "invoice_date": "2026-01-08",
    "due_date_raw": None,
    "due_date": None,
    "po_number": None,
    "supplier_tax_id": None,
    "supplier_address": None,
    "currency": "USD",
    "line_items": [],
    "subtotal": None,
    "tax": None,
    "evidence": {},
}
RECEIPT: dict[str, Any] = {
    "receipt_number": None,
    "payee_name": "Acme Widgets Ltd",
    "payment_date_raw": "2026-01-08",
    "payment_date": "2026-01-08",
    "payment_method": None,
    "reference_text": None,
    "referenced_invoice_number": None,
    "currency": "USD",
    "evidence": {},
}
# Labels that say what the amount is.
CLEAR = [
    "Total",
    "TOTAL",
    "Total due",
    "Total amount due",
    "Total payable",
    "Total to be paid",
    "Total incl. VAT",
    "Total (incl. tax)",
    "Total USD",
    "Grand total",
    "Invoice total",
    "Amount due",
    "Amount payable",
    "Net amount payable",
    "Net payable",
    "Balance due",
    "Sum due",
    "Please pay",
    "Invoice amount",
    "Final amount",
    "Gross amount",
    "Total charges",
]
# Labels that leave it open, or that nobody has thought of.
UNCLEAR = ["Amount", "Balance", "Comes to", "Kindly settle", "Net", "Payment terms", "Sum", "Due"]
ANSWERS = {"total": 1080, "subtotal": 1000, "tax": 80, "line": 300, "elsewhere": 5550}
PARTS = [("Subtotal", "1,000.00"), ("Tax 8%", "80.00")]
LAYOUTS = ["left", "above", "heading row", "none"]


def written(layout: str, label: str, parts: list[tuple[str, str]], total: str = "1,080.00") -> str:
    if layout == "heading row":
        columns = [*parts, (label, total)]
        names = "".join(f"{name:<26}" for name, _ in columns)
        return f"{names}\n" + "".join(f"{amount:<26}" for _, amount in columns)
    lines = [f"{name:<26}{amount:>24}" for name, amount in parts]
    if layout == "left":
        lines.append(f"{label:<26}{total:>24}")
    else:
        lines += [f"{label:>50}"] if layout == "above" else []
        lines.append(f"{total:>50}")
    return "\n".join(lines)


def read(text: str, kind: DocType, answer: dict[str, Any]) -> tuple[ExtractionResult, bool]:
    extractor = Extractor(FakeLlm(answer))
    result, _ = extractor.extract(kind, [page(text)], "USD", None)
    return result, extractor.needs_review(kind, result)


def value(result: ExtractionResult, name: str) -> str | None:
    return next(field.value for field in result.fields if field.name == name)


@pytest.mark.parametrize("layout", LAYOUTS)
def test_total_is_right_or_flagged(layout: str) -> None:
    unflagged, needless, count = [], [], 0
    head = HEAD.format(title="INVOICE")
    given: list[dict[str, Any]] = [{}, {"subtotal": 1000, "tax": 80}]
    cases = product(CLEAR + UNCLEAR, ("", ITEMS), (PARTS, []), given, ANSWERS)
    for label, items, parts, extra, answer in cases:
        count += 1
        text = head + items + written(layout, label, parts)
        changes = {"total": ANSWERS[answer], **extra}
        result, review = read(text, DocType.INVOICE, ANSWER | changes)
        if value(result, "total") != "1080.00" and not review:
            unflagged.append((label, bool(items), bool(parts), extra, answer))
        # Without a label, only the printed subtotal and tax confirm it.
        is_clear = bool(parts) if layout == "none" else label in CLEAR
        if answer == "total" and is_clear and review and (parts or not extra):
            needless.append((label, bool(items), bool(parts), extra, result.issues))
    assert count == 30 * 2 * 2 * 2 * 5
    assert (unflagged, needless) == ([], [])


@pytest.mark.parametrize("layout", ["left", "above", "none"])
def test_receipt_is_right_or_flagged(layout: str) -> None:
    clear = ["Total", "Amount paid", "Amount received", "Total paid", "Payment amount", "Amount"]
    clear += ["Received the sum of", "We received your payment of"]
    around = [("Invoice total", "990.00"), ("Cash", "50.00"), ("Change", "5.00")]
    unflagged, needless = [], []
    for label, others, answer in product(
        [*clear, "Settled", "Tendered"], ([], around[1:], around), (45, 990, 50, 5, 5550)
    ):
        body = "\n".join(f"{name:<26}{amount:>24}" for name, amount in others)
        paid = written(layout, label, [], "45.00")
        text = f"{HEAD.format(title='RECEIPT')}{paid}\n{body}"
        result, review = read(text, DocType.RECEIPT, RECEIPT | {"amount": answer})
        if value(result, "amount") != "45.00" and not review:
            unflagged.append((label, others, answer))
        is_clear = label in clear and layout == "left" and others is not around
        if answer == 45 and is_clear and review:
            needless.append((label, others, result.issues))
    assert (unflagged, needless) == ([], [])


@pytest.mark.parametrize(
    "lines",
    [
        # A table of tax rates with its own totals.
        "VAT rate     Net          VAT       Gross\n8%           1,000.00     80.00     1,080.00\n"
        "Total        1,000.00     80.00     1,080.00",
        "Total     1,080.00\nPrevious balance     200.00\nTotal amount due     1,280.00",
        "Subtotal     1,080.00\nTotal     1,080.00\nIncludes GST     80.00",
        "Subtotal     1,000.00\nShipping     20.00\nTax     80.00\nDiscount     20.00\n"
        "Total     1,080.00",
        "Net     1,000.00\nVAT     80.00\n     1,080.00",
        "Total before tax     1,000.00\nVAT     80.00\nTotal     1,080.00",
        "Total     1,080.00\nDeposit paid     500.00\nBalance due     580.00",
        "Total     USD 1,080.00\nEUR account IBAN DE00 1234",
    ],
)
def test_clear_invoices_need_no_review(lines: str) -> None:
    text = HEAD.format(title="INVOICE") + lines
    result, review = read(text, DocType.INVOICE, ANSWER | {"total": 1080})
    assert (result.issues, review) == ((), False)


@pytest.mark.parametrize(
    ("lines", "total", "changes"),
    [
        # The tax is only a part of the total when the document says so.
        ("Subtotal     1,000.00\nTax     80.00\nTotal     1,000.00", 1000, {}),
        ("Total     1,000.00\nVAT     80.00\n     1,080.00", 1000, {}),
        ("Subtotal     1,080.00\nTotal     1,080.00\nVAT     80.00\n     1,160.00", 1080, {}),
        ("Total     1,000.00     80.00     1,080.00", 1000, {}),
        (
            "Total     1,080.00\nPrevious balance     200.00\nTotal amount due     1,280.00",
            1280,
            {},
        ),
    ],
)
def test_doubtful_totals_are_flagged(lines: str, total: int, changes: dict[str, Any]) -> None:
    text = HEAD.format(title="INVOICE") + lines
    given = {"total": total, "subtotal": total, "tax": 80} | changes
    assert read(text, DocType.INVOICE, ANSWER | given)[1]


@pytest.mark.parametrize(
    ("lines", "given", "expected", "flagged"),
    [
        ("Currency: Euro\nTotal     1,080.00", None, "EUR", False),
        ("Total     1,080.00 Euro", None, "EUR", False),
        ("Total     RM 1,080.00", None, "MYR", False),
        ("Total     $1,080.00", "USD", "USD", False),
        ("Total     $1,080.00\nEUR account IBAN DE00", None, "USD", False),
        ("Total     \u00a51,080.00", "JPY", "JPY", True),
        ("Total     1,080.00\nAccounts in USD and EUR", "USD", "USD", True),
        ("Currency: Quatloo\nTotal     1,080.00", None, "USD", True),
        ("Total     Rs. 1,080.00", None, "INR", True),
    ],
)
def test_currency_is_right_or_flagged(
    lines: str, given: str | None, expected: str, flagged: bool
) -> None:
    text = HEAD.format(title="INVOICE") + lines
    result, review = read(text, DocType.INVOICE, ANSWER | {"total": 1080, "currency": given})
    assert (value(result, "currency"), review) == (expected, flagged)


# --- Balances of earlier invoices ---

EARLIER = ["Previous balance", "Balance forward", "Past due amount", "Unpaid balance", "Arrears"]
EARLIER += ["Overdue amount", "Balance brought forward", "Last invoice"]
CURRENT = ["Current charges", "New charges", "Total current charges", "Charges this period"]
CURRENT += ["Total this month", "This invoice", "Invoice amount", "Electricity"]


@pytest.mark.parametrize("due", ["Total amount due", "Total", "Amount due"])
def test_earlier_balances(due: str) -> None:
    unflagged, needless, count = [], [], 0
    for earlier, current, (open_before, total), answer in product(
        EARLIER, CURRENT, (("100.00", "244.45"), ("0.00", "144.45")), (144.45, 244.45, 100)
    ):
        count += 1
        lines = [(earlier, open_before), (current, "144.45"), (due, total)]
        text = HEAD.format(title="INVOICE")
        text += "\n".join(f"{name:<30}{amount:>20}" for name, amount in lines)
        result, review = read(text, DocType.INVOICE, ANSWER | {"total": answer})
        if value(result, "total") != "144.45" and not review:
            unflagged.append((earlier, current, open_before, answer))
        if answer == 144.45 and review:
            needless.append((earlier, current, open_before, result.issues))
    assert count == 8 * 8 * 2 * 3
    assert (unflagged, needless) == ([], [])


@pytest.mark.parametrize(
    ("total", "flagged"), [(144.45, False), (244.45, True), (120, True), (100, True)]
)
def test_earlier_balance_that_was_partly_paid(total: float, flagged: bool) -> None:
    text = HEAD.format(title="INVOICE") + (
        "Previous balance     120.00\nPayment received     -20.00\nBalance forward     100.00\n"
        "Current charges     144.45\nTotal amount due     244.45"
    )
    assert read(text, DocType.INVOICE, ANSWER | {"total": total})[1] == flagged


def test_earlier_balance_that_was_paid() -> None:
    text = HEAD.format(title="INVOICE") + (
        "Previous balance     120.00\nPayment received     -120.00\nTotal amount due     144.45"
    )
    assert not read(text, DocType.INVOICE, ANSWER | {"total": 144.45})[1]


# --- Tips, tax rates and sums that go on ---


@pytest.mark.parametrize(
    "label",
    [
        "TOTAL CHARGED",
        "AMOUNT CHARGED",
        "GRAND TOTAL",
        "Total with tip",
        "Total incl. tip",
        "Total incl. gratuity",
        "Total with service",
        "VISA",
        "",
    ],
)
@pytest.mark.parametrize("tip", ["TIP", "Gratuity", "Service charge"])
def test_tips(label: str, tip: str) -> None:
    lines = [("SUBTOTAL", "50.00"), ("TAX", "4.00"), ("TOTAL", "54.00"), (tip, "10.00")]
    lines.append((label, "64.00"))
    text = HEAD.format(title="RECEIPT")
    text += "\n".join(f"{name:<30}{amount:>20}" for name, amount in lines)
    for answer in (54, 50, 10):
        assert read(text, DocType.RECEIPT, RECEIPT | {"amount": answer})[1], answer
    if label not in {"VISA", ""}:
        result, review = read(text, DocType.RECEIPT, RECEIPT | {"amount": 64})
        assert (result.issues, review) == ((), False)


@pytest.mark.parametrize(
    "heading",
    [
        "VAT code     Net     VAT     Gross",
        "Tax rate     Taxable     Tax     Total incl. tax",
        "Rate         Net amount     VAT amount     Total",
    ],
)
@pytest.mark.parametrize("first", [True, False])
def test_several_tax_rates(heading: str, first: bool) -> None:
    names = heading.split("     ")
    widths = [name.strip() for name in names if name.strip()]
    rows = [widths, ["20%", "100.00", "20.00", "120.00"], ["5%", "50.00", "2.50", "52.50"]]
    rates = "\n".join("".join(f"{cell:<20}" for cell in row) for row in rows)
    sums = [("Subtotal", "150.00"), ("VAT", "22.50"), ("Total", "172.50")]
    totals = "\n".join(f"{name:<30}{amount:>65}" for name, amount in sums)
    text = HEAD.format(title="INVOICE") + "\n\n".join((rates, totals) if first else (totals, rates))
    result, review = read(text, DocType.INVOICE, ANSWER | {"total": 172.50})
    assert (result.issues, review) == ((), False)
    for wrong in (150, 120, 52.50, 22.50):
        assert read(text, DocType.INVOICE, ANSWER | {"total": wrong})[1], wrong


@pytest.mark.parametrize(
    ("lines", "total"),
    [
        # The larger amount has no label, and the model gave no subtotal or tax.
        ("Total     1,000.00\nVAT     80.00\n     1,080.00", 1000),
        # Two amounts follow from the subtotal, and neither is called the total.
        ("Subtotal     1,000.00\nTax     80.00\nShipping     20.00\n1,080.00\n1,100.00", 1080),
    ],
)
def test_sums_that_go_on_are_flagged(lines: str, total: int) -> None:
    text = HEAD.format(title="INVOICE") + lines
    result, review = read(text, DocType.INVOICE, ANSWER | {"total": total})
    assert review
    assert "does not call it that" in result.issues[0]
