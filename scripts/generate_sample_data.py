"""Create the synthetic demo documents in ``sample-data/``. All names and numbers are invented.

Usage, from the repository root:  backend\\.venv\\Scripts\\python scripts\\generate_sample_data.py [folder]

The output is the same on every run. ``expected.json`` records what each document says, and is the
answer key for ``try_sample_data.py``.
"""

import io
import json
import random
import re
import sys
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import openpyxl
import pypdfium2 as pdfium
from openpyxl.styles import Font
from PIL import Image, ImageChops, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

REPO_ROOT = Path(__file__).resolve().parents[1]
WIDTH, HEIGHT = A4
LEFT, RIGHT = 50.0, WIDTH - 50


@dataclass(frozen=True)
class Supplier:
    name: str
    address: tuple[str, ...]
    tax_id: str
    prefix: str
    items: tuple[tuple[str, int], ...]
    date_format: str


SUPPLIERS = (
    Supplier(
        "Northwind Supplies Ltd.",
        ("14 Harbour Road", "Bristol BS1 6QF"),
        "GB 482 1190 37",
        "INV-2026/",
        (
            ("A4 copier paper, box", 2450),
            ("Toner cartridge, black", 7900),
            ("Desk organiser", 1575),
        ),
        "%d %b %Y",
    ),
    Supplier(
        "Brightwater Cleaning Services",
        ("7 Mill Lane", "Reading RG1 2AB"),
        "GB 771 0452 18",
        "BCS-",
        (("Office cleaning, weekly", 18500), ("Window cleaning", 9500)),
        "%Y-%m-%d",
    ),
    Supplier(
        "Kestrel IT Solutions Inc.",
        ("220 Orchard Street", "Portland, OR 97205"),
        "US 93-4410275",
        "K",
        (("Support retainer", 65000), ("SSD 1 TB", 11250), ("On-site engineer, hour", 9500)),
        "%B %d, %Y",
    ),
    Supplier(
        "Oakfield Catering Co.",
        ("3 Market Square", "Oxford OX1 3HA"),
        "GB 905 3321 64",
        "OC/26/",
        (("Working lunch, per person", 1295), ("Coffee service", 4800)),
        "%d/%m/%Y",
    ),
    Supplier(
        "Meridian Freight GmbH",
        ("Hafenstrasse 41", "20457 Hamburg"),
        "DE 298 113 407",
        "MF",
        (("Pallet delivery", 14800), ("Customs handling", 6200), ("Storage, per day", 2150)),
        "%d.%m.%Y",
    ),
)
BUYER = ("Lakeside Trading Ltd.", "Unit 5, Quay Business Park", "Cardiff CF10 4UW")


@dataclass(frozen=True)
class Invoice:
    file: str
    supplier: Supplier
    number: str
    issued: date
    due: date
    lines: tuple[tuple[str, int, int], ...]
    tax_percent: int
    po_number: str | None
    layout: int
    scanned: bool = False
    note: str | None = None

    @property
    def subtotal(self) -> int:
        return sum(quantity * price for _, quantity, price in self.lines)

    @property
    def tax(self) -> int:
        return self.subtotal * self.tax_percent // 100

    @property
    def total(self) -> int:
        return self.subtotal + self.tax

    def show_date(self, value: date) -> str:
        return value.strftime(self.supplier.date_format)


@dataclass(frozen=True)
class Payment:
    paid: date
    description: str
    reference: str
    out: int = 0
    into: int = 0
    in_listing: bool = True


@dataclass
class Demo:
    invoices: list[Invoice] = field(default_factory=list)
    payments: list[Payment] = field(default_factory=list)


def money(minor: int) -> str:
    return f"{minor // 100:,}.{minor % 100:02d}"


def plain(minor: int) -> str:
    return f"{minor // 100}.{minor % 100:02d}"


def build_demo() -> Demo:
    rng = random.Random(2026)  # noqa: S311 - reproducible demo data
    demo = Demo()
    for index in range(20):
        supplier = SUPPLIERS[index % len(SUPPLIERS)]
        chosen = rng.sample(supplier.items, k=rng.randint(1, len(supplier.items)))
        issued = date(2026, 1, 2) + timedelta(days=index)
        demo.invoices.append(
            Invoice(
                file=f"invoice-{index + 1:02d}.pdf",
                supplier=supplier,
                number=f"{supplier.prefix}{(41 + index * 3):04d}",
                issued=issued,
                due=issued + timedelta(days=30),
                lines=tuple((text, rng.randint(1, 12), price) for text, price in chosen),
                tax_percent=rng.choice((0, 8, 20)),
                po_number=f"PO-{7000 + index}" if index % 3 == 0 else None,
                layout=index % 4,
                scanned=index in {3, 8, 13, 17},
            )
        )
    # The last invoice is an earlier one sent again as a differently laid out copy.
    original = demo.invoices[5]
    demo.invoices[19] = Invoice(
        **{
            **{name: getattr(original, name) for name in original.__dataclass_fields__},
            "file": "invoice-20.pdf",
            "layout": 3,
            "note": "Copy",
        }
    )
    _pay(demo)
    return demo


def _pay(demo: Demo) -> None:
    """Most invoices are paid; the exceptions give the reconciliation something to find."""
    unpaid = {11, 16, 19}
    for index, invoice in enumerate(demo.invoices):
        if index in unpaid or index in {7, 12}:
            continue
        amount = invoice.total
        if index == 9:
            amount -= 1500  # The bank kept a fee.
        named = index % 4 != 2
        demo.payments.append(
            Payment(
                paid=invoice.issued + timedelta(days=5 + index % 4),
                description=f"TRF {invoice.supplier.name.upper().rstrip('.')}",
                reference=invoice.number if named else "",
                out=amount,
                in_listing=index != 14,
            )
        )
    first, second = demo.invoices[7], demo.invoices[12]
    demo.payments += [
        Payment(date(2026, 1, 22), f"TRF {first.supplier.name.upper()}", f"{first.number} {second.number}",
                out=first.total + second.total),
        Payment(date(2026, 1, 9), "CARD PAYMENT CITY PARKING", "", out=1850),
        Payment(date(2026, 1, 19), "TRF QUICKPRINT STUDIO", "QP-118", out=200000),
        Payment(date(2026, 1, 15), "CUSTOMER RECEIPT HOLLIS AND SONS", "LT-5521", into=845000),
        Payment(date(2026, 1, 27), "CUSTOMER RECEIPT AMBERLEY RETAIL", "LT-5530", into=1260050),
        Payment(date(2026, 1, 30), "MONTHLY ACCOUNT FEE", "", out=1200, in_listing=False),
    ]  # fmt: skip
    demo.payments.sort(key=lambda payment: payment.paid)


# --- Drawing ---


class Page:
    """Thin helper so that layouts read as a list of text placements."""

    def __init__(self, canvas: Canvas) -> None:
        self.canvas = canvas

    def text(
        self,
        x: float,
        y: float,
        value: str,
        size: float = 10,
        bold: bool = False,
        right: bool = False,
    ) -> None:
        self.canvas.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        (self.canvas.drawRightString if right else self.canvas.drawString)(x, y, value)

    def rule(self, y: float, x0: float = LEFT, x1: float = RIGHT) -> None:
        self.canvas.line(x0, y, x1, y)


def new_canvas(target: io.BytesIO) -> Canvas:
    # "invariant" leaves out timestamps and random ids, so the files do not change between runs.
    return Canvas(target, pagesize=A4, invariant=1)


def _table(page: Page, invoice: Invoice, y: float, headings: tuple[str, str, str, str]) -> float:
    for x, heading, right in zip(
        (LEFT, 355, 450, RIGHT), headings, (False, True, True, True), strict=True
    ):
        page.text(x, y, heading, bold=True, right=right)
    page.rule(y - 6)
    for description, quantity, price in invoice.lines:
        y -= 22
        page.text(LEFT, y, description)
        page.text(355, y, str(quantity), right=True)
        page.text(450, y, money(price), right=True)
        page.text(RIGHT, y, money(quantity * price), right=True)
    page.rule(y - 10)
    return y - 32


def _totals(page: Page, y: float, rows: list[tuple[str, str]], label_x: float = 360) -> None:
    for index, (label, value) in enumerate(rows):
        last = index == len(rows) - 1
        page.text(label_x, y, label, 12 if last else 10, bold=last)
        page.text(RIGHT, y, value, 12 if last else 10, bold=last, right=True)
        y -= 20


def layout_classic(page: Page, inv: Invoice) -> None:
    page.text(LEFT, 780, inv.supplier.name, 16, bold=True)
    for index, line in enumerate((*inv.supplier.address, f"VAT no. {inv.supplier.tax_id}")):
        page.text(LEFT, 762 - index * 13, line, 9)
    page.text(RIGHT, 780, "INVOICE", 20, bold=True, right=True)
    facts = [
        ("Invoice number", inv.number),
        ("Invoice date", inv.show_date(inv.issued)),
        ("Due date", inv.show_date(inv.due)),
    ]
    if inv.po_number:
        facts.append(("PO number", inv.po_number))
    for index, (label, value) in enumerate(facts):
        page.text(360, 745 - index * 15, f"{label}:")
        page.text(RIGHT, 745 - index * 15, value, right=True)
    page.text(LEFT, 670, "Bill to", bold=True)
    for index, line in enumerate(BUYER):
        page.text(LEFT, 655 - index * 13, line)
    y = _table(page, inv, 580, ("Description", "Qty", "Unit price", "Amount"))
    _totals(
        page,
        y,
        [
            ("Subtotal", money(inv.subtotal)),
            (f"VAT {inv.tax_percent}%", money(inv.tax)),
            ("Total USD", money(inv.total)),
        ],
    )


def layout_banner(page: Page, inv: Invoice) -> None:
    page.canvas.setFillColor(colors.HexColor("#1f3a5f"))
    page.canvas.rect(0, 770, WIDTH, 72, stroke=0, fill=1)
    page.canvas.setFillColor(colors.white)
    page.text(LEFT, 798, inv.supplier.name, 18, bold=True)
    page.canvas.setFillColor(colors.black)
    page.text(LEFT, 742, "Tax Invoice", 14, bold=True)
    page.text(LEFT, 722, f"No. {inv.number}")
    page.text(LEFT, 707, f"Issued {inv.show_date(inv.issued)}")
    page.text(LEFT, 692, f"Payable by {inv.show_date(inv.due)}")
    if inv.po_number:
        page.text(LEFT, 677, f"Your order {inv.po_number}")
    page.text(360, 742, "Customer", bold=True)
    for index, line in enumerate(BUYER):
        page.text(360, 727 - index * 13, line)
    y = _table(page, inv, 630, ("Item", "Quantity", "Price", "Total"))
    _totals(
        page,
        y,
        [
            ("Net amount", money(inv.subtotal)),
            ("Tax", money(inv.tax)),
            ("Amount due", f"USD {money(inv.total)}"),
        ],
    )
    page.text(LEFT, 60, " | ".join((*inv.supplier.address, f"Tax ID {inv.supplier.tax_id}")), 8)


def layout_compact(page: Page, inv: Invoice) -> None:
    page.text(WIDTH / 2 - 60, 790, "I N V O I C E", 14, bold=True)
    page.rule(778)
    page.text(LEFT, 760, f"From: {inv.supplier.name}, {', '.join(inv.supplier.address)}", 9)
    page.text(LEFT, 746, f"Tax registration: {inv.supplier.tax_id}", 9)
    page.text(LEFT, 732, f"To: {', '.join(BUYER)}", 9)
    page.text(
        LEFT,
        706,
        f"Invoice # {inv.number}     Date {inv.show_date(inv.issued)}     Due {inv.show_date(inv.due)}",
    )
    if inv.po_number:
        page.text(LEFT, 690, f"Purchase order {inv.po_number}")
    y = _table(page, inv, 660, ("Details", "Units", "Rate", "Line total"))
    _totals(
        page,
        y,
        [
            ("Sub-total", f"${money(inv.subtotal)}"),
            ("Sales tax", f"${money(inv.tax)}"),
            ("TOTAL", f"${money(inv.total)}"),
        ],
    )


def layout_letter(page: Page, inv: Invoice) -> None:
    page.text(RIGHT, 785, inv.supplier.name, 13, bold=True, right=True)
    for index, line in enumerate((*inv.supplier.address, inv.supplier.tax_id)):
        page.text(RIGHT, 769 - index * 13, line, 9, right=True)
    for index, line in enumerate(BUYER):
        page.text(LEFT, 720 - index * 13, line)
    title = f"Invoice {inv.number}" + (f" ({inv.note})" if inv.note else "")
    page.text(LEFT, 655, title, 15, bold=True)
    page.text(LEFT, 636, f"Date: {inv.show_date(inv.issued)}")
    page.text(LEFT, 621, f"Please pay by: {inv.show_date(inv.due)}")
    if inv.po_number:
        page.text(LEFT, 606, f"PO: {inv.po_number}")
    y = _table(page, inv, 570, ("Description", "Qty", "Each", "Amount"))
    _totals(
        page,
        y,
        [
            ("Subtotal", money(inv.subtotal)),
            (f"VAT ({inv.tax_percent}%)", money(inv.tax)),
            ("Grand total (USD)", money(inv.total)),
        ],
        330,
    )


LAYOUTS: tuple[Callable[[Page, Invoice], None], ...] = (
    layout_classic,
    layout_banner,
    layout_compact,
    layout_letter,
)


def invoice_pdf(invoice: Invoice) -> bytes:
    target = io.BytesIO()
    canvas = new_canvas(target)
    LAYOUTS[invoice.layout](Page(canvas), invoice)
    canvas.save()
    return target.getvalue()


def scan(pdf: bytes, seed: int) -> Image.Image:
    """What a slightly crooked, noisy office scan of the page would look like."""
    document = pdfium.PdfDocument(pdf)
    page = document[0].render(scale=200 / 72).to_pil().convert("L")
    document.close()
    rng = random.Random(seed)  # noqa: S311
    page = page.rotate(rng.uniform(-1.6, 1.6), resample=Image.Resampling.BICUBIC, fillcolor=255)
    page = page.filter(ImageFilter.GaussianBlur(0.7))
    noise = Image.frombytes("L", page.size, rng.randbytes(page.width * page.height))
    return ImageChops.multiply(page, noise.point([225 + value * 30 // 255 for value in range(256)]))


def scanned_pdf(pdf: bytes, seed: int) -> bytes:
    image = io.BytesIO()
    scan(pdf, seed).save(image, "JPEG", quality=55)
    image.seek(0)
    target = io.BytesIO()
    canvas = new_canvas(target)
    canvas.drawImage(ImageReader(image), 0, 0, WIDTH, HEIGHT)
    canvas.save()
    return target.getvalue()


def receipt_pdf(number: str, invoice: Invoice, paid: date, method: str) -> bytes:
    target = io.BytesIO()
    canvas = new_canvas(target)
    page = Page(canvas)
    page.text(LEFT, 780, invoice.supplier.name, 15, bold=True)
    page.text(LEFT, 750, "PAYMENT RECEIPT", 13, bold=True)
    rows = [
        ("Receipt no.", number),
        ("Date received", invoice.show_date(paid)),
        ("Received from", BUYER[0]),
        ("For invoice", invoice.number),
        ("Payment method", method),
        ("Amount received", f"USD {money(invoice.total)}"),
    ]
    for index, (label, value) in enumerate(rows):
        page.text(LEFT, 715 - index * 20, label)
        page.text(190, 715 - index * 20, value, bold=label == "Amount received")
    page.text(LEFT, 570, "Thank you for your payment.", 9)
    canvas.save()
    return target.getvalue()


PHOTOGRAPHED_RECEIPT = 5
OPENING_BALANCE = 2_500_000
STATEMENT_COLUMNS = (
    (LEFT, "Date", False),
    (112, "Description", False),
    (330, "Reference", False),
    (425, "Money out", True),
    (485, "Money in", True),
    (RIGHT, "Balance", True),
)


def statement_pdf(payments: list[Payment], rows_per_page: int = 14) -> bytes:
    target = io.BytesIO()
    canvas = new_canvas(target)
    page = Page(canvas)
    balance = OPENING_BALANCE
    pages = [
        payments[start : start + rows_per_page] for start in range(0, len(payments), rows_per_page)
    ]
    for number, rows in enumerate(pages, 1):
        page.text(LEFT, 790, "Severn Valley Bank", 15, bold=True)
        page.text(
            LEFT,
            772,
            "Statement of account: Lakeside Trading Ltd.   Account 40-22-17 88120034   USD",
        )
        page.text(LEFT, 758, "Period 01 Jan 2026 to 31 Jan 2026")
        page.text(RIGHT, 790, f"Page {number} of {len(pages)}", 9, right=True)
        y = 725.0
        for x, heading, right in STATEMENT_COLUMNS:
            page.text(x, y, heading, 9, bold=True, right=right)
        page.rule(y - 5)
        if number == 1:
            y -= 20
            page.text(112, y, "Opening balance", 9)
            page.text(RIGHT, y, money(balance), 9, right=True)
        for payment in rows:
            y -= 20
            balance += payment.into - payment.out
            page.text(LEFT, y, payment.paid.strftime("%d %b %Y"), 9)
            page.text(112, y, payment.description, 9)
            page.text(330, y, payment.reference, 9)
            if payment.out:
                page.text(425, y, money(payment.out), 9, right=True)
            else:
                page.text(485, y, money(payment.into), 9, right=True)
            page.text(RIGHT, y, money(balance), 9, right=True)
        if number == len(pages):
            y -= 24
            page.text(112, y, "Closing balance", 9, bold=True)
            page.text(RIGHT, y, money(balance), 9, bold=True, right=True)
        canvas.showPage()
    canvas.save()
    return target.getvalue()


def write_listing(path: Path, payments: list[Payment]) -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.create_sheet("Payments", 0)
    del workbook[workbook.sheetnames[1]]
    sheet.append(["Lakeside Trading Ltd. - payment run export"])
    sheet.append(["January 2026"])
    sheet.append([])
    sheet.append(["Posting Date", "Details", "Reference", "Amount"])
    for cell in sheet[4]:
        cell.font = Font(bold=True)
    for payment in payments:
        sheet.append(
            [
                payment.paid,
                payment.description,
                payment.reference or None,
                (payment.into - payment.out) / 100,
            ]
        )
        sheet.cell(sheet.max_row, 1).number_format = "yyyy-mm-dd"
        sheet.cell(sheet.max_row, 4).number_format = "#,##0.00"
    sheet.append([None, "Total", None, sum(p.into - p.out for p in payments) / 100])
    for column, width in zip("ABCD", (14, 46, 22, 14), strict=True):
        sheet.column_dimensions[column].width = width
    target = io.BytesIO()
    workbook.save(target)
    # A workbook records when it was saved, in its properties and in the zip entries.
    with zipfile.ZipFile(target) as source, zipfile.ZipFile(path, "w") as output:
        for name in source.namelist():
            content = re.sub(
                rb"\d{4}-\d\d-\d\dT[\d:]+Z", b"2026-02-01T09:00:00Z", source.read(name)
            )
            entry = zipfile.ZipInfo(name, (2026, 2, 1, 9, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            output.writestr(entry, content)


# --- Answer key ---


def expected_invoice(invoice: Invoice) -> dict[str, Any]:
    return {
        "doc_type": "INVOICE",
        "scanned": invoice.scanned,
        "fields": {
            "invoice_number": invoice.number,
            "supplier_name": invoice.supplier.name,
            "invoice_date": invoice.issued.isoformat(),
            "due_date": invoice.due.isoformat(),
            "currency": "USD",
            "subtotal": plain(invoice.subtotal),
            "tax": plain(invoice.tax),
            "total": plain(invoice.total),
            "po_number": invoice.po_number,
        },
    }


def expected_rows(payments: list[Payment]) -> list[list[str]]:
    return [
        [p.paid.isoformat(), "DEBIT" if p.out else "CREDIT", plain(p.out or p.into)]
        for p in payments
    ]


def generate(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    demo = build_demo()
    expected: dict[str, Any] = {}
    for index, invoice in enumerate(demo.invoices):
        content = invoice_pdf(invoice)
        (folder / invoice.file).write_bytes(
            scanned_pdf(content, index) if invoice.scanned else content
        )
        expected[invoice.file] = expected_invoice(invoice)

    for order, index in enumerate((0, 1, 3, 4, 9), 1):
        invoice = demo.invoices[index]
        number = f"R-{300 + order}"
        paid = invoice.issued + timedelta(days=5 + index % 4)
        content = receipt_pdf(number, invoice, paid, "Bank transfer")
        name = f"receipt-{order:02d}.pdf"
        if order == PHOTOGRAPHED_RECEIPT:
            name = f"receipt-{order:02d}.jpg"
            scan(content, 99).save(folder / name, "JPEG", quality=55)
        else:
            (folder / name).write_bytes(content)
        expected[name] = {
            "doc_type": "RECEIPT",
            "scanned": order == PHOTOGRAPHED_RECEIPT,
            "fields": {
                "receipt_number": number,
                "payee_name": invoice.supplier.name,
                "payment_date": paid.isoformat(),
                "amount": plain(invoice.total),
                "currency": "USD",
                "referenced_invoice_number": invoice.number,
            },
        }

    (folder / "bank-statement-2026-01.pdf").write_bytes(statement_pdf(demo.payments))
    expected["bank-statement-2026-01.pdf"] = {
        "doc_type": "BANK_STATEMENT",
        "scanned": False,
        "rows": expected_rows(demo.payments),
    }
    listed = [payment for payment in demo.payments if payment.in_listing]
    write_listing(folder / "transaction-listing-2026-01.xlsx", listed)
    expected["transaction-listing-2026-01.xlsx"] = {
        "doc_type": "TRANSACTION_LISTING",
        "scanned": False,
        "rows": expected_rows(listed),
    }
    (folder / "expected.json").write_text(
        json.dumps(expected, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(f"Wrote {len(expected)} documents and expected.json to {folder}")


if __name__ == "__main__":
    generate(Path(sys.argv[1]) if len(sys.argv) > 1 else REPO_ROOT / "sample-data")
