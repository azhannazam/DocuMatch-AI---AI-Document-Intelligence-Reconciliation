"""Create the synthetic AI-evaluation dataset in ``evaluation/dataset/v1/`` (specification 13.6).

Usage, from the repository root:
    backend\\.venv\\Scripts\\python evaluation\\generate_dataset.py [--out evaluation/dataset/v1]

Every supplier, person, address, account and number is invented, from the word lists below (no
Faker, so that a new Faker release cannot change the data). The output is byte-for-byte the same on
every run: all randomness comes from one seed, PDFs are written without dates or random ids, JPEGs
with fixed settings, and the workbook's timestamps are fixed.

``ground_truth.json`` is written from the very values that were printed, ``manifest.json`` holds
the SHA-256 of every file, and ``README.md`` gives the counts (docs/phase-4-contract.md 5.1).
"""

import argparse
import hashlib
import io
import json
import random
import re
import time
import zipfile
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import openpyxl
import pypdfium2 as pdfium
from openpyxl.styles import Font
from PIL import Image, ImageChops, ImageFilter, ImageOps
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = REPO_ROOT / "evaluation" / "dataset" / "v1"
GENERATOR = "evaluation/generate_dataset.py"
DATASET_NAME = "documatch-synthetic"
DATASET_VERSION = "v1"
SEED = 4613
CURRENCY = "GBP"
PERIOD_START = date(2026, 3, 1)
PERIOD_END = date(2026, 4, 30)
FIRST_INVOICE_DAY = date(2026, 2, 9)
LAST_INVOICE_DAY = date(2026, 4, 17)

WIDTH, HEIGHT = A4
LEFT, RIGHT = 50.0, WIDTH - 50
BOTTOM = 70.0
STATEMENT_DATE = "%d/%m/%Y"
STATEMENT_OPENING = 18_642_055
LISTING_OPENING = 18_642_055
WEEKEND = 5  # Saturday

BUYER = ("Harrow & Finch Interiors Ltd", "Unit 12, Canal Wharf", "Leeds LS11 5QR")
BANK = "Calder Valley Bank plc"
CARD = "4417"

# --- Suppliers ---


@dataclass(frozen=True)
class Supplier:
    name: str
    address: tuple[str, ...]
    vat_no: str
    template: str
    number_format: str
    first_number: int
    step: int
    date_format: str
    number_label: str
    date_label: str
    # None: the invoice prints only its payment terms, no due date.
    due_label: str | None
    terms_days: int
    money_style: str
    vat_rates: tuple[int, ...]
    items: tuple[tuple[str, int], ...]
    # How the bank prints the payee, and how it usually describes a payment to this supplier.
    bank_name: str
    bank_style: str
    weight: int
    account_ref: str | None = None

    @property
    def short_name(self) -> str:
        return re.sub(r"\s+(?:Ltd|LLP|Co\.|plc)$", "", self.name)


SUPPLIERS: tuple[Supplier, ...] = (
    Supplier(
        name="Northwind Office Supplies Ltd",
        address=("14 Harbour Road", "Bristol BS1 6QF"),
        vat_no="GB 482 1190 37",
        template="classic",
        number_format="NW-2026-{n:04d}",
        first_number=31,
        step=4,
        date_format="%d %b %Y",
        number_label="Invoice No.",
        date_label="Invoice date",
        due_label="Due date",
        terms_days=30,
        money_style="pound",
        vat_rates=(20,),
        items=(
            ("A4 copier paper, 5 reams", 2450),
            ("Toner cartridge, black\nHigh yield, 10,000 pages", 7900),
            ("Desk organiser, oak", 1575),
            ("Ballpoint pens, box of 50", 899),
            ("Archive boxes, pack of 10", 2195),
            ("Whiteboard markers, assorted", 650),
        ),
        bank_name="NORTHWIND OFFICE SU",
        bank_style="fp_ref",
        weight=8,
        account_ref="HAR001",
    ),
    Supplier(
        name="Brightwater Cleaning Services",
        address=("7 Mill Lane", "Reading RG1 2AB"),
        vat_no="GB 771 0452 18",
        template="banner",
        number_format="BCS{n:05d}",
        first_number=1184,
        step=9,
        date_format="%d/%m/%Y",
        number_label="Inv #",
        date_label="Date",
        due_label="Payment due",
        terms_days=14,
        money_style="plain",
        vat_rates=(20,),
        items=(
            ("Office cleaning, weekly visit", 18500),
            ("Window cleaning, external", 9500),
            ("Carpet deep clean\nShowroom floor, 140 m2", 32000),
            ("Washroom consumables", 4275),
        ),
        bank_name="BRIGHTWATER CLEANIN",
        bank_style="bacs_name",
        weight=3,
    ),
    Supplier(
        name="Kestrel IT Solutions Ltd",
        address=("220 Orchard Street", "Sheffield S1 4GH"),
        vat_no="GB 934 4102 75",
        template="compact",
        number_format="K-{n}",
        first_number=3302,
        step=6,
        date_format="%d.%m.%Y",
        number_label="Invoice number",
        date_label="Date",
        due_label="Due",
        terms_days=30,
        money_style="gbp",
        vat_rates=(20,),
        items=(
            ("Managed support retainer", 65000),
            ("SSD 1 TB, installed", 11250),
            ("On-site engineer, per hour", 9500),
            ("Microsoft-compatible licence renewal\nAnnual, per seat", 4200),
            ("Network switch, 24 port", 28900),
        ),
        bank_name="KESTREL IT SOLUTION",
        bank_style="fp_compact",
        weight=9,
    ),
    Supplier(
        name="Oakfield Catering Co.",
        address=("3 Market Square", "York YO1 8RS"),
        vat_no="GB 905 3321 64",
        template="letter",
        number_format="OC/26/{n:04d}",
        first_number=50,
        step=7,
        date_format="%-d %B %Y",
        number_label="Bill number",
        date_label="Date of issue",
        due_label="Please pay by",
        terms_days=21,
        money_style="pound",
        vat_rates=(20, 0),
        items=(
            ("Working lunch, per person", 1295),
            ("Coffee and pastries service", 4800),
            ("Canape reception, per head\nIncl. staff and glassware", 2250),
            ("Fruit platter", 3500),
        ),
        bank_name="OAKFIELD CATERING",
        bank_style="tfr_trunc",
        weight=5,
    ),
    Supplier(
        name="Meridian Freight Ltd",
        address=("Dock Road 41", "Hull HU9 1TA"),
        vat_no="GB 298 1134 07",
        template="boxed",
        number_format="MF{n:06d}",
        first_number=118230,
        step=40,
        date_format="%Y-%m-%d",
        number_label="Document No.",
        date_label="Document date",
        due_label="Due date",
        terms_days=30,
        money_style="gbp",
        vat_rates=(20, 0),
        items=(
            ("Pallet delivery, Hull - Leeds", 14800),
            ("Customs handling fee", 6200),
            ("Storage, per pallet per week", 2150),
            ("Tail-lift surcharge", 3500),
            ("Fuel surcharge", 1875),
        ),
        bank_name="MERIDIAN FREIGHT",
        bank_style="two_line",
        weight=6,
    ),
    Supplier(
        name="Larkspur Print & Design",
        address=("Studio 4, The Old Tannery", "Kendal LA9 4QE"),
        vat_no="GB 611 8823 40",
        template="modern",
        number_format="{n:05d}",
        first_number=20417,
        step=12,
        date_format="%d/%m/%Y",
        number_label="Invoice no:",
        date_label="Issued",
        due_label="Due",
        terms_days=14,
        money_style="pound",
        vat_rates=(20,),
        items=(
            ("Brochure design, 12 pages", 85000),
            ("Business cards, 500, matt", 4500),
            ("Exhibition banner 2 x 1 m", 17900),
            ("Print run, A5 flyers x 2,000", 23800),
        ),
        bank_name="LARKSPUR PRINT",
        bank_style="fp_ref",
        weight=4,
    ),
    Supplier(
        name="Hollowbrook Electrical Contractors Ltd",
        address=("Unit 9, Riverside Estate", "Wakefield WF1 5PL"),
        vat_no="GB 317 5520 91",
        template="classic",
        number_format="HEC-{n:04d}",
        first_number=1408,
        step=11,
        date_format="%d/%m/%Y",
        number_label="Tax invoice no.",
        date_label="Tax point",
        due_label=None,
        terms_days=30,
        money_style="plain",
        vat_rates=(20,),
        items=(
            ("Electrician, per hour", 5200),
            ("Emergency call-out", 12000),
            ("LED panel 600 x 600, supplied and fitted", 8650),
            ("Fixed wire testing (EICR)\nShowroom and two offices", 39500),
        ),
        bank_name="HOLLOWBROOK ELECTRI",
        bank_style="mixed",
        weight=4,
    ),
    Supplier(
        name="Pemberton & Sayle Solicitors LLP",
        address=("2 Cathedral Close", "Lincoln LN2 1PX"),
        vat_no="GB 120 7745 33",
        template="letter",
        number_format="PS/{n:05d}",
        first_number=7713,
        step=23,
        date_format="%-d %B %Y",
        number_label="Our invoice",
        date_label="Date",
        due_label=None,
        terms_days=30,
        money_style="pound",
        vat_rates=(20,),
        items=(
            ("Professional services: review of lease\nUnit 12, Canal Wharf", 120000),
            ("Disbursement: Land Registry search", 700),
            ("Professional services: employment advice", 45000),
        ),
        bank_name="PEMBERTON & SAYLE",
        bank_style="bacs_name",
        weight=3,
    ),
    Supplier(
        name="Greystone Facilities Management Ltd",
        address=("Greystone House, 8 Park Row", "Leeds LS1 5HD"),
        vat_no="GB 556 0981 22",
        template="boxed",
        number_format="GFM{n:05d}",
        first_number=40211,
        step=31,
        date_format="%d-%m-%Y",
        number_label="Invoice No.",
        date_label="Invoice date",
        due_label="Due date",
        terms_days=30,
        money_style="plain",
        vat_rates=(20,),
        items=(
            ("Planned maintenance, monthly", 64000),
            ("Reactive repair: door closer", 18400),
            ("Fire alarm service visit", 27500),
            ("Gutter clearance", 21000),
        ),
        bank_name="GREYSTONE FACILITIE",
        bank_style="fp_compact",
        weight=5,
        account_ref="HFI-0093",
    ),
    Supplier(
        name="Quayside Couriers Ltd",
        address=("Wharf Street", "Newcastle NE1 3JT"),
        vat_no="GB 701 2290 58",
        template="compact",
        number_format="QC-26-{n:04d}",
        first_number=310,
        step=17,
        date_format="%d/%m/%y",
        number_label="Inv #",
        date_label="Date",
        due_label="Due",
        terms_days=14,
        money_style="pound",
        vat_rates=(20,),
        items=(
            ("Same-day courier, Leeds local", 1850),
            ("Next-day parcel, up to 10 kg", 1295),
            ("Same-day courier, Leeds - Manchester", 6400),
            ("Waiting time, per 15 min", 750),
        ),
        bank_name="QUAYSIDE COURIERS",
        bank_style="tfr_trunc",
        weight=6,
    ),
    Supplier(
        name="Ashcombe Timber Merchants",
        address=("Station Yard", "Skipton BD23 1EX"),
        vat_no="GB 448 3371 05",
        template="banner",
        number_format="AT{n:05d}",
        first_number=88120,
        step=55,
        date_format="%d %b %Y",
        number_label="Invoice",
        date_label="Date",
        due_label="Payment due",
        terms_days=30,
        money_style="gbp",
        vat_rates=(20,),
        items=(
            ("Oak board 20 x 200 mm, per m", 1840),
            ("Plywood sheet 18 mm, 2440 x 1220", 4675),
            ("Pine batten 47 x 50 mm, per m", 245),
            ("Delivery, flatbed", 4500),
        ),
        bank_name="ASHCOMBE TIMBER",
        bank_style="fp_ref",
        weight=4,
    ),
    Supplier(
        name="Fernhill Software Ltd",
        address=("Innovation Centre, Science Park", "Cambridge CB4 0WS"),
        vat_no="GB 840 1167 92",
        template="modern",
        number_format="FS-2026-{n:05d}",
        first_number=118,
        step=60,
        date_format="%-d %B %Y",
        number_label="Invoice number",
        date_label="Invoice date",
        due_label="Due date",
        terms_days=30,
        money_style="pound",
        vat_rates=(20,),
        items=(
            ("Design-studio software, 12 seats\nSubscription, 1 Mar 2026 - 28 Feb 2027", 286800),
            ("Onboarding workshop (remote)", 45000),
            ("Additional seat, pro rata", 9550),
        ),
        bank_name="FERNHILL SOFTWARE",
        bank_style="mixed",
        weight=3,
    ),
    Supplier(
        name="Wexford Water Coolers Ltd",
        address=("16 Ings Lane", "Harrogate HG1 4BA"),
        vat_no="GB 213 9007 64",
        template="classic",
        number_format="WWC{n:06d}",
        first_number=50318,
        step=90,
        date_format="%d.%m.%Y",
        number_label="Bill no.",
        date_label="Bill date",
        due_label="Due date",
        terms_days=14,
        money_style="pound",
        vat_rates=(20, 0),
        items=(
            ("Water cooler rental, monthly", 2400),
            ("Spring water 18.9 l bottle", 875),
            ("Cups, 1,000", 1450),
            ("Sanitisation service", 3900),
        ),
        bank_name="WEXFORD WATER",
        bank_style="dd",
        weight=4,
    ),
    Supplier(
        name="Ridgeway Security Systems Ltd",
        address=("Ridgeway Court, 5 Mercia Way", "Derby DE1 2QQ"),
        vat_no="GB 377 6612 08",
        template="boxed",
        number_format="RS{n:04d}/26",
        first_number=212,
        step=8,
        date_format="%d/%m/%Y",
        number_label="Invoice No.",
        date_label="Date",
        due_label="Due by",
        terms_days=30,
        money_style="gbp",
        vat_rates=(20,),
        items=(
            ("CCTV maintenance contract, quarterly", 42000),
            ("Alarm monitoring, monthly", 3800),
            ("Key fob, programmed", 1200),
            ("Engineer visit, fault on zone 3", 9800),
        ),
        bank_name="RIDGEWAY SECURITY",
        bank_style="fp_ref",
        weight=4,
    ),
    Supplier(
        name="Tamsin Clarke Interiors",
        address=("Flat 2, 19 Clarendon Road", "Leeds LS2 9NZ"),
        vat_no="GB 902 4418 11",
        template="letter",
        number_format="TC{n:03d}",
        first_number=41,
        step=2,
        date_format="%d/%m/%Y",
        number_label="Invoice #",
        date_label="Date",
        due_label="Due",
        terms_days=7,
        money_style="pound",
        vat_rates=(20,),
        items=(
            ("Showroom styling, day rate", 42000),
            ("Soft furnishings sourcing", 15000),
            ("Mileage, 84 miles at 0.45", 3780),
        ),
        bank_name="T CLARKE",
        bank_style="mixed",
        weight=3,
    ),
    Supplier(
        name="Brackenbury Marketing Ltd",
        address=("Third Floor, 27 Albion Street", "Leeds LS1 6HX"),
        vat_no="GB 664 2059 87",
        template="modern",
        number_format="BM-{n:04d}",
        first_number=905,
        step=13,
        date_format="%d %b %Y",
        number_label="Invoice ref.",
        date_label="Date",
        due_label="Due date",
        terms_days=30,
        money_style="pound",
        vat_rates=(20,),
        items=(
            ("Social media management, monthly", 120000),
            ("Paid search management", 55000),
            ("Photography, half day", 38000),
            ("Newsletter design and send", 22500),
        ),
        bank_name="BRACKENBURY MARKETI",
        bank_style="fp_ref",
        weight=4,
    ),
    Supplier(
        name="Cotswold Packaging Supplies Ltd",
        address=("Unit 3, Bourton Road", "Cirencester GL7 1XB"),
        vat_no="GB 391 7744 56",
        template="compact",
        number_format="CPS/{n:05d}",
        first_number=22104,
        step=37,
        date_format="%d/%m/%Y",
        number_label="Invoice No",
        date_label="Date",
        due_label=None,
        terms_days=30,
        money_style="plain",
        vat_rates=(20,),
        items=(
            ("Double-wall carton 600 x 400 x 400, pack 25", 3875),
            ("Bubble wrap 750 mm x 100 m", 2290),
            ("Packing tape, brown, 36 rolls", 3240),
            ("Corner protectors, box 500", 4410),
            ("Pallet wrap, 6 rolls", 5580),
            ("Void fill paper, 2 boxes", 3160),
        ),
        bank_name="COTSWOLD PACKAGING",
        bank_style="two_line",
        weight=5,
    ),
    Supplier(
        name="Harlow Vehicle Leasing Ltd",
        address=("Harlow House, Ring Road", "Bradford BD1 2JP"),
        vat_no="GB 507 3308 29",
        template="banner",
        number_format="HVL{n:07d}",
        first_number=4410082,
        step=310,
        date_format="%d/%m/%Y",
        number_label="Invoice number",
        date_label="Invoice date",
        due_label="Due date",
        terms_days=14,
        money_style="plain",
        vat_rates=(20,),
        items=(
            ("Van lease, monthly rental\nReg. YK24 HFL", 38900),
            ("Maintenance package", 4500),
            ("Excess mileage, 312 miles", 3744),
        ),
        bank_name="HARLOW VEHICLE LEAS",
        bank_style="dd",
        weight=3,
    ),
    Supplier(
        name="Saltmarsh Recruitment Ltd",
        address=("40 Quay Street", "Manchester M3 3HN"),
        vat_no="GB 618 0044 73",
        template="classic",
        number_format="SR-{n:05d}",
        first_number=33190,
        step=21,
        date_format="%Y-%m-%d",
        number_label="Inv. no.",
        date_label="Date",
        due_label="Due date",
        terms_days=14,
        money_style="pound",
        vat_rates=(20,),
        items=(
            ("Temporary showroom assistant\nWeek ending timesheet, 37.5 h", 61875),
            ("Permanent placement fee, 15%", 412500),
            ("Holiday pay accrual", 7425),
        ),
        bank_name="SALTMARSH RECRUITME",
        bank_style="fp_compact",
        weight=4,
    ),
    Supplier(
        name="Penrose Telecom Ltd",
        address=("Penrose Point, 1 Exchange Square", "Leeds LS1 4EX"),
        vat_no="GB 288 1150 06",
        template="boxed",
        number_format="{n:08d}",
        first_number=60142257,
        step=1450,
        date_format="%d %b %Y",
        number_label="Bill number",
        date_label="Bill date",
        due_label="Collected on",
        terms_days=10,
        money_style="pound",
        vat_rates=(20,),
        items=(
            ("Business broadband, fibre 900", 6500),
            ("Mobile lines x 6", 9000),
            ("Hosted telephony, 8 seats", 7200),
            ("Call charges", 1263),
        ),
        bank_name="PENROSE TELECOM",
        bank_style="dd",
        weight=3,
    ),
)

TEMPLATES = ("classic", "banner", "compact", "letter", "boxed", "modern")

# --- Invoices ---


@dataclass(frozen=True)
class Line:
    text: str
    quantity: int
    unit_minor: int

    @property
    def amount(self) -> int:
        return self.quantity * self.unit_minor


@dataclass(frozen=True)
class Invoice:
    supplier: Supplier
    number: str
    issued: date
    lines: tuple[Line, ...]
    vat_rate: int
    discount_percent: int = 0
    po_number: str | None = None
    printed_name: str | None = None
    note: str | None = None
    compress: bool = True
    scanned: bool = False
    key: int = 0
    file: str = ""

    @property
    def supplier_name(self) -> str:
        return self.printed_name or self.supplier.name

    @property
    def due(self) -> date | None:
        if self.supplier.due_label is None:
            return None
        return self.issued + timedelta(days=self.supplier.terms_days)

    @property
    def gross(self) -> int:
        return sum(line.amount for line in self.lines)

    @property
    def discount(self) -> int:
        return (self.gross * self.discount_percent + 50) // 100

    @property
    def net(self) -> int:
        return self.gross - self.discount

    @property
    def tax(self) -> int:
        return (self.net * self.vat_rate + 50) // 100

    @property
    def total(self) -> int:
        return self.net + self.tax

    def show_date(self, value: date) -> str:
        return show_date(value, self.supplier.date_format)


def show_date(value: date, pattern: str) -> str:
    return value.strftime(pattern.replace("%-d", str(value.day)))


def money(minor: int) -> str:
    sign = "-" if minor < 0 else ""
    minor = abs(minor)
    return f"{sign}{minor // 100:,}.{minor % 100:02d}"


def styled(minor: int, style: str) -> str:
    text = money(minor)
    if style == "pound":
        return f"-£{text[1:]}" if minor < 0 else f"£{text}"
    if style == "gbp":
        return f"GBP {text}"
    return text


def weekday(day: date) -> date:
    """The next working day."""
    while day.weekday() >= WEEKEND:
        day += timedelta(days=1)
    return day


@dataclass(frozen=True)
class DuplicatePair:
    original: Invoice
    copy: Invoice
    kind: str
    case: str
    detail: str


@dataclass(frozen=True)
class HardNegative:
    """Invoices that look alike but are different invoices, each to be paid."""

    invoices: tuple[Invoice, ...]
    kind: str
    detail: str


def _invoice_lines(rng: random.Random, supplier: Supplier, long: bool) -> tuple[Line, ...]:
    if long:
        lines = []
        for index in range(rng.randint(33, 38)):
            text, price = supplier.items[index % len(supplier.items)]
            first = text.split("\n")[0]
            lines.append(Line(f"{first} (order {7100 + index * 3})", rng.randint(1, 6), price))
        return tuple(lines)
    chosen = rng.sample(supplier.items, k=rng.randint(1, min(4, len(supplier.items))))
    big = 30000
    return tuple(
        Line(text, 1 if price >= big else rng.randint(1, 12), price) for text, price in chosen
    )


# Fixed monthly charges: the day of the month they are billed, and the lines ({month} is filled in).
RECURRING: dict[str, tuple[int, tuple[tuple[str, int], ...], str]] = {
    "Harlow Vehicle Leasing Ltd": (
        1,
        (
            ("Van lease, monthly rental, {month}\nReg. YK24 HFL", 38900),
            ("Maintenance package", 4500),
        ),
        "a monthly van lease",
    ),
    "Brightwater Cleaning Services": (
        24,
        (
            ("Office cleaning contract, {month}\n5 visits a week, showroom and offices", 74000),
            ("Washroom consumables, monthly", 4275),
        ),
        "a monthly cleaning contract",
    ),
    "Fernhill Software Ltd": (
        6,
        (("Design-studio software, 12 seats\nMonthly subscription, {month}", 23900),),
        "a monthly software subscription",
    ),
}
RECURRING_MONTHS = ((2, "February"), (3, "March"), (4, "April"))
# Two suppliers who happen to bill the same amount on the same day.
SAME_TOTAL = (
    ("Ridgeway Security Systems Ltd", "Engineer visit, fault on zone 3"),
    ("Hollowbrook Electrical Contractors Ltd", "Emergency call-out, fault finding"),
)
SAME_TOTAL_PRICE = 9800


def _recurring(supplier: Supplier) -> list[Invoice]:
    day, items, _ = RECURRING[supplier.name]
    return [
        Invoice(
            supplier=supplier,
            number=supplier.number_format.format(n=supplier.first_number + index),
            issued=date(2026, month, day),
            lines=tuple(Line(text.format(month=f"{name} 2026"), 1, price) for text, price in items),
            vat_rate=20,
        )
        for index, (month, name) in enumerate(RECURRING_MONTHS)
    ]


def _originals(rng: random.Random) -> list[Invoice]:
    invoices = []
    long_suppliers = {"Northwind Office Supplies Ltd", "Cotswold Packaging Supplies Ltd"}
    long_suppliers |= {"Meridian Freight Ltd", "Quayside Couriers Ltd"}
    span = (LAST_INVOICE_DAY - FIRST_INVOICE_DAY).days
    for supplier in SUPPLIERS:
        if supplier.name in RECURRING:
            invoices += _recurring(supplier)
            continue
        days = sorted(
            weekday(FIRST_INVOICE_DAY + timedelta(days=offset))
            for offset in rng.sample(range(span), supplier.weight)
        )
        number = supplier.first_number
        for index, issued in enumerate(days):
            long = supplier.name in long_suppliers and index == 1
            invoices.append(
                Invoice(
                    supplier=supplier,
                    number=supplier.number_format.format(n=number),
                    issued=issued,
                    lines=_invoice_lines(rng, supplier, long),
                    vat_rate=rng.choice(supplier.vat_rates),
                    discount_percent=rng.choice((5, 10)) if rng.random() < DISCOUNT_SHARE else 0,
                    po_number=f"PO-{rng.randint(4100, 4999)}" if rng.random() < PO_SHARE else None,
                )
            )
            number += rng.randint(1, supplier.step)
    _same_total(invoices)
    return invoices


def _same_total(invoices: list[Invoice]) -> tuple[int, int]:
    """Gives one invoice of each of the two SAME_TOTAL suppliers the same date and total."""
    (first_name, first_text), (second_name, second_text) = SAME_TOTAL
    first = [i for i, invoice in enumerate(invoices) if invoice.supplier.name == first_name][1]
    day = invoices[first].issued
    seconds = [i for i, invoice in enumerate(invoices) if invoice.supplier.name == second_name]
    # One whose neighbours in the supplier's series keep the dates in the order of the numbers.
    second = next(
        index
        for position, index in enumerate(seconds)
        if (position == 0 or invoices[seconds[position - 1]].issued <= day)
        and (position == len(seconds) - 1 or day <= invoices[seconds[position + 1]].issued)
    )
    for index, text in ((first, first_text), (second, second_text)):
        invoices[index] = replace(
            invoices[index],
            issued=day,
            lines=(Line(text, 1, SAME_TOTAL_PRICE),),
            vat_rate=20,
            discount_percent=0,
        )
    return first, second


def _hard_negatives(originals: Sequence[Invoice]) -> list[tuple[list[int], str, str]]:
    groups = []
    for name, (_, _, what) in RECURRING.items():
        indexes = [i for i, invoice in enumerate(originals) if invoice.supplier.name == name]
        groups.append(
            (
                indexes,
                "RECURRING_SAME_TOTAL",
                f"Three invoices for {what}: same supplier, lines and total, consecutive numbers, "
                "one month apart. Each is due and paid.",
            )
        )
    day_total = {
        (invoice.issued, invoice.total)
        for invoice in originals
        if invoice.supplier.name == SAME_TOTAL[0][0] and invoice.lines[0].text == SAME_TOTAL[0][1]
    }
    pair = [
        i
        for i, invoice in enumerate(originals)
        if invoice.supplier.name in {name for name, _ in SAME_TOTAL}
        and (invoice.issued, invoice.total) in day_total
        and invoice.lines[0].text in {text for _, text in SAME_TOTAL}
    ]
    groups.append(
        (
            pair,
            "SAME_TOTAL_OTHER_SUPPLIER",
            "Two suppliers bill the same total on the same day for different work.",
        )
    )
    return groups


def _swap_char(number: str, wanted: str, by: str) -> str | None:
    """The number with the last ``wanted`` that stands in a run of digits replaced."""
    for index in range(len(number) - 1, -1, -1):
        if number[index] == wanted and (
            (index > 0 and number[index - 1].isdigit())
            or (index + 1 < len(number) and number[index + 1].isdigit())
        ):
            return number[:index] + by + number[index + 1 :]
    return None


@dataclass(frozen=True)
class _Planned:
    original: int
    copy: Invoice
    kind: str
    case: str
    detail: str


REISSUE_DAYS = 21
LAST_REISSUED_ORIGINAL = date(2026, 3, 31)


def _duplicates(rng: random.Random, originals: Sequence[Invoice]) -> list[_Planned]:
    """Five exact re-renders and five near-duplicates, each of another supplier's invoice.

    The suppliers of the hard negatives are left out, so that a series stays a clean series.
    """
    used = set(RECURRING) | {name for name, _ in SAME_TOTAL}
    numbers = {invoice.number for invoice in originals}
    # Long invoices stay originals only.
    short = [invoice for invoice in originals if len(invoice.lines) <= len(invoice.supplier.items)]

    def pick(test: Callable[[Invoice], bool]) -> int:
        candidates = [
            index
            for index, invoice in enumerate(originals)
            if invoice.supplier.name not in used and test(invoice) and invoice in short
        ]
        chosen = rng.choice(candidates)
        used.add(originals[chosen].supplier.name)
        return chosen

    def anything(_: Invoice) -> bool:
        return True

    planned = []
    for _ in range(3):
        index = pick(anything)
        planned.append(
            _Planned(
                index,
                replace(originals[index], scanned=True),
                "EXACT_RERENDER",
                "RESCANNED",
                "The same invoice scanned from paper.",
            )
        )
    index = pick(anything)
    planned.append(
        _Planned(
            index,
            replace(originals[index], compress=False),
            "EXACT_RERENDER",
            "EXPORTED_AGAIN",
            "The same invoice exported again: the file differs, the content does not.",
        )
    )
    index = pick(anything)
    planned.append(
        _Planned(
            index,
            replace(originals[index], note="COPY"),
            "EXACT_RERENDER",
            "COPY_STAMP",
            'The same invoice sent again with a "COPY" stamp.',
        )
    )

    def later_number(invoice: Invoice) -> str:
        return invoice.supplier.number_format.format(n=invoice.supplier.first_number + 977)

    index = pick(
        lambda invoice: (
            invoice.issued <= LAST_REISSUED_ORIGINAL and later_number(invoice) not in numbers
        )
    )
    original = originals[index]
    planned.append(
        _Planned(
            index,
            replace(
                original,
                number=later_number(original),
                issued=weekday(original.issued + timedelta(days=REISSUE_DAYS)),
            ),
            "NEAR_DUPLICATE",
            "REISSUED_NEW_NUMBER",
            "Re-issued three weeks later under a new number and date (the supplier's system "
            "raised it again); same supplier, lines and total.",
        )
    )
    index = pick(anything)
    original = originals[index]
    suffix = "-A" if "/" in original.number else "/R"
    planned.append(
        _Planned(
            index,
            replace(original, number=original.number + suffix),
            "NEAR_DUPLICATE",
            "NUMBER_SUFFIX",
            f'Sent again as a revised copy: the number gains "{suffix}"; same date, lines and '
            "total.",
        )
    )
    index = pick(lambda invoice: _swap_char(invoice.number, "0", "O") is not None)
    original = originals[index]
    planned.append(
        _Planned(
            index,
            replace(original, number=_swap_char(original.number, "0", "O") or ""),
            "NEAR_DUPLICATE",
            "LETTER_O_FOR_ZERO",
            "The same invoice with the letter O for a zero in its number.",
        )
    )
    index = pick(lambda invoice: re.search(r"[^A-Za-z0-9]", invoice.number) is not None)
    original = originals[index]
    planned.append(
        _Planned(
            index,
            replace(original, number=compact(original.number)),
            "NEAR_DUPLICATE",
            "NUMBER_WITHOUT_SEPARATORS",
            "The same invoice from the supplier's portal, its number printed without separators.",
        )
    )
    index = pick(lambda invoice: invoice.supplier.name.endswith(" Ltd"))
    original = originals[index]
    planned.append(
        _Planned(
            index,
            replace(
                original,
                printed_name=original.supplier.name.removesuffix(" Ltd") + " Limited",
                issued=weekday(original.issued + timedelta(days=7)),
            ),
            "NEAR_DUPLICATE",
            "NAME_WRITTEN_OUT",
            "Re-issued a week later with the same number; the supplier name is written out.",
        )
    )
    return planned


SCANNED_TOTAL = 30
DISCOUNT_SHARE, PO_SHARE, DAY_BEFORE_SHARE = 0.1, 0.3, 0.15


def build_invoices(
    rng: random.Random,
) -> tuple[list[Invoice], list[DuplicatePair], list[HardNegative]]:
    """The originals, the duplicate pairs and the hard negatives, named in a shuffled order."""
    originals = _originals(rng)
    planned = _duplicates(rng, originals)
    rescans = sum(plan.copy.scanned for plan in planned)
    candidates = [("original", index) for index in range(len(originals))]
    candidates += [("copy", index) for index, plan in enumerate(planned) if not plan.copy.scanned]
    scanned = set(rng.sample(candidates, SCANNED_TOTAL - rescans))
    everything = [
        replace(invoice, scanned=("original", index) in scanned)
        for index, invoice in enumerate(originals)
    ]
    everything += [
        plan.copy if plan.copy.scanned else replace(plan.copy, scanned=("copy", index) in scanned)
        for index, plan in enumerate(planned)
    ]
    order = list(range(len(everything)))
    rng.shuffle(order)
    named = dict.fromkeys(range(len(everything)), everything[0])
    for position, index in enumerate(order, 1):
        named[index] = replace(
            everything[index], key=position, file=f"invoices/inv-{position:03d}.pdf"
        )
    pairs = [
        DuplicatePair(
            named[plan.original], named[len(originals) + index], plan.kind, plan.case, plan.detail
        )
        for index, plan in enumerate(planned)
    ]
    negatives = [
        HardNegative(tuple(named[index] for index in indexes), kind, detail)
        for indexes, kind, detail in _hard_negatives(originals)
    ]
    return [named[index] for index in range(len(originals))], pairs, negatives


# --- Money movements and payments ---


@dataclass(frozen=True)
class ListingEntry:
    day: date
    description: str
    reference: str


@dataclass
class Movement:
    day: date
    direction: str
    amount: int
    # As printed on the statement, one entry per printed line; None when not on the statement.
    lines: tuple[str, ...] | None
    listing: ListingEntry | None
    seq: int
    statement_key: str = ""
    listing_key: str = ""
    balance: int = 0
    listing_balance: int = 0

    @property
    def description(self) -> str:
        return " ".join(self.lines or ())


@dataclass
class Payment:
    kind: str
    movement: Movement
    allocations: list[tuple[Invoice, int]]
    fee: int = 0
    key: str = ""


class Ledger:
    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.movements: list[Movement] = []

    def add(
        self,
        day: date,
        direction: str,
        amount: int,
        lines: tuple[str, ...] | None,
        listing: tuple[str, str] | None = None,
        listing_day: date | None = None,
    ) -> Movement:
        entry = None
        if listing is not None:
            entry = ListingEntry(listing_day or day, *listing)
        movement = Movement(day, direction, amount, lines, entry, len(self.movements))
        self.movements.append(movement)
        return movement

    def booked(self, day: date) -> date:
        """The day the accounts record a payment: the bank's day, now and then the day before."""
        earlier = day - timedelta(days=1)
        if (
            self.rng.random() < DAY_BEFORE_SHARE
            and earlier >= PERIOD_START
            and earlier.weekday() < WEEKEND
        ):
            return earlier
        return day


_STYLES = ("fp_ref", "fp_compact", "bacs_name", "tfr_trunc", "mixed", "two_line")
_LINE_LIMIT = 44


def compact(number: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", number.upper())


def payment_text(supplier: Supplier, numbers: Sequence[str], style: str) -> tuple[str, ...]:
    """A supplier payment as a bank prints it."""
    bank = supplier.bank_name
    joined = " ".join(numbers)
    texts: dict[str, tuple[str, ...]] = {
        "fp_ref": (f"FP {bank} {joined}",),
        "fp_compact": (f"FP {bank} {' '.join(compact(n) for n in numbers)}",),
        "bacs_name": (f"BACS {bank}",),
        "tfr_trunc": (f"TFR {bank} REF {joined}"[:28].rstrip(" -/"),),
        "mixed": (f"Bill payment to {supplier.short_name[:22].rstrip()} ref {joined}",),
        "two_line": ("FASTER PAYMENT", f"{bank} {joined}"),
        "dd": (f"DD {bank}",),
    }
    lines = texts[style]
    if any(len(line) > _LINE_LIMIT for line in lines):
        lines = (f"FP {bank}", *_wrapped(joined))
    return lines


def _wrapped(text: str) -> tuple[str, ...]:
    lines: list[str] = []
    for word in text.split():
        if lines and len(lines[-1]) + 1 + len(word) <= _LINE_LIMIT:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
    return tuple(lines)


def pay_day(rng: random.Random, issued: date, terms: int) -> date:
    earliest = max(issued + timedelta(days=3), PERIOD_START)
    wanted = issued + timedelta(days=rng.randint(5, terms + 7))
    if wanted > PERIOD_END:
        wanted = earliest + timedelta(days=rng.randint(0, max(0, (PERIOD_END - earliest).days)))
    if wanted < PERIOD_START:
        # Invoices of February: paid over the first weeks of the period, not all on day one.
        wanted = PERIOD_START + timedelta(days=rng.randint(0, 16))
    return in_period(max(wanted, earliest))


def in_period(day: date) -> date:
    day = weekday(min(max(day, PERIOD_START), PERIOD_END))
    while day > PERIOD_END or day.weekday() >= WEEKEND:
        day -= timedelta(days=1)
    return day


def _style(rng: random.Random, supplier: Supplier) -> str:
    if supplier.bank_style == "dd" or rng.random() < 0.75:  # noqa: PLR2004 - a share
        return supplier.bank_style
    return rng.choice([style for style in _STYLES if style != supplier.bank_style])


def _reference(rng: random.Random, numbers: Sequence[str]) -> str:
    return ", ".join(numbers) if rng.random() < 0.85 else ""  # noqa: PLR2004 - a share


UNPAID_LATEST = 6
UNPAID_OTHERS = 4
FEES = (500, 800, 1000, 1250, 1500, 2000)


def _multi_invoice(rng: random.Random, paid: Sequence[Invoice], ledger: Ledger) -> list[Payment]:
    """Three payments, each for several invoices of one supplier."""
    payments: list[Payment] = []
    by_supplier: dict[str, list[Invoice]] = {}
    for invoice in sorted(paid, key=lambda invoice: (invoice.issued, invoice.key)):
        by_supplier.setdefault(invoice.supplier.name, []).append(invoice)
    eligible = sorted(
        name
        for name, invoices in by_supplier.items()
        if len(invoices) >= 3 and invoices[0].supplier.bank_style != "dd"  # noqa: PLR2004
    )
    for number, (name, size) in enumerate(zip(rng.sample(eligible, 3), (2, 3, 2), strict=True)):
        group = by_supplier[name][:size]
        supplier = group[0].supplier
        numbers = [invoice.number for invoice in group]
        day = pay_day(rng, max(invoice.issued for invoice in group), 10)
        if number == 1:
            lines: tuple[str, ...] = (f"BACS {supplier.bank_name}", f"REMITTANCE {size} INVOICES")
        else:
            lines = payment_text(supplier, numbers, ("fp_ref", "", "two_line")[number])
        amount = sum(invoice.total for invoice in group)
        reference = ", ".join(numbers) if number != 1 else "See remittance advice"
        movement = ledger.add(
            day, "DEBIT", amount, lines, (supplier.name, reference), ledger.booked(day)
        )
        payments.append(
            Payment("MULTI_INVOICE", movement, [(invoice, invoice.total) for invoice in group])
        )
    return payments


def build_payments(
    rng: random.Random, originals: Sequence[Invoice], ledger: Ledger
) -> list[Payment]:
    by_issue = sorted(originals, key=lambda invoice: (invoice.issued, invoice.key))
    unpaid = {invoice.key for invoice in by_issue[-UNPAID_LATEST:]}
    rest = by_issue[:-UNPAID_LATEST]
    unpaid |= {invoice.key for invoice in rng.sample(rest, UNPAID_OTHERS)}
    paid = sorted(
        (invoice for invoice in originals if invoice.key not in unpaid), key=lambda i: i.key
    )
    payments = _multi_invoice(rng, paid, ledger)
    taken = {invoice.key for payment in payments for invoice, _ in payment.allocations}

    big = 150_000
    splittable = [
        invoice
        for invoice in paid
        if invoice.key not in taken and invoice.total >= big and invoice.supplier.bank_style != "dd"
    ]
    for number, invoice in enumerate(rng.sample(splittable, 3)):
        taken.add(invoice.key)
        if number == 1:
            first = 100_000
        else:
            first = invoice.total * (50 if number == 0 else 40) // 100 // 100 * 100
        parts = (first, invoice.total - first)
        day = pay_day(rng, invoice.issued, 5)
        days = (day, in_period(day + timedelta(days=rng.randint(12, 24))))
        if days[1] <= days[0]:
            days = (in_period(days[0] - timedelta(days=14)), days[0])
        for part, part_day in zip(parts, days, strict=True):
            lines = payment_text(invoice.supplier, [invoice.number], _style(rng, invoice.supplier))
            movement = ledger.add(
                part_day,
                "DEBIT",
                part,
                lines,
                (invoice.supplier.name, invoice.number),
                ledger.booked(part_day),
            )
            payments.append(Payment("SPLIT", movement, [(invoice, part)]))

    others = [invoice for invoice in paid if invoice.key not in taken]
    fee_reduced = {invoice.key for invoice in rng.sample(
        [invoice for invoice in others if invoice.supplier.bank_style != "dd"], 5
    )}  # fmt: skip
    for invoice in others:
        supplier = invoice.supplier
        if supplier.bank_style == "dd" and invoice.due is not None:
            day = in_period(invoice.due)
        else:
            day = pay_day(rng, invoice.issued, supplier.terms_days)
        fee = rng.choice(FEES) if invoice.key in fee_reduced else 0
        lines = payment_text(supplier, [invoice.number], _style(rng, supplier))
        listing = (supplier.name, _reference(rng, [invoice.number]))
        movement = ledger.add(day, "DEBIT", invoice.total - fee, lines, listing, ledger.booked(day))
        kind = "FEE_REDUCED" if fee else "EXACT"
        payments.append(Payment(kind, movement, [(invoice, invoice.total)], fee))
    _one_view_only(rng, payments)
    return payments


def _one_view_only(rng: random.Random, payments: Sequence[Payment]) -> None:
    """A direct debit the accounts have not recorded, and two payments not yet on the statement."""
    debits = [p for p in payments if p.kind == "EXACT" and p.movement.description.startswith("DD ")]
    rng.choice(debits).movement.listing = None
    late = [
        payment
        for payment in payments
        if payment.kind == "EXACT"
        and payment.movement.listing is not None
        and payment.movement.lines is not None
        and payment.allocations[0][0].issued >= date(2026, 4, 6)
    ]
    for payment, day in zip(
        rng.sample(late, 2), (date(2026, 4, 29), date(2026, 4, 30)), strict=True
    ):
        movement = payment.movement
        movement.lines = None
        movement.day = day
        if movement.listing is not None:
            movement.listing = replace(movement.listing, day=day)


CUSTOMERS = (
    "Hollis & Sons Ltd",
    "Amberley Retail Group",
    "Fairhaven Homes Ltd",
    "Calloway Design Studio",
    "Briar Lane Developments",
    "Thistledown Hotels Ltd",
)
CARD_ONLY = (
    ("SKYLARK AIRWAYS", 18940),
    ("BYTEHOST WEB SERVICES", 2399),
    ("NIMBUS CLOUD STORAGE", 1199),
    ("NIMBUS CLOUD STORAGE", 1199),
    ("COPPERLEAF CAFE", 1265),
    ("RIVERSIDE FUEL KIRKS", 6120),
)
MONTHS = ((3, "MAR", "March"), (4, "APR", "April"))


def unrelated(rng: random.Random, ledger: Ledger) -> None:
    """Money that moved for other reasons than the invoices of the dataset."""
    for month, short, name in MONTHS:
        day = weekday(date(2026, month, 1))
        ledger.add(
            day, "DEBIT", 425_000, ("SO HARBOURSIDE ESTATES RENT",),
            ("Harbourside Estates", f"Rent Unit 12 {name}"),
        )  # fmt: skip
        day = weekday(date(2026, month, 25))
        ledger.add(
            day, "DEBIT", rng.randint(3_812_000, 3_990_000), (f"BACS SALARIES {short}26",),
            ("Payroll", f"Salaries {name} 2026"),
        )  # fmt: skip
        day = weekday(date(2026, month, 12))
        ledger.add(
            day, "DEBIT", rng.randint(38_000, 52_000), ("DD BRAMBLE ENERGY",),
            ("Bramble Energy", ""),
        )  # fmt: skip
        last = in_period(date(2026, month, 31 if month == 3 else 30))  # noqa: PLR2004
        ledger.add(last, "DEBIT", rng.choice((1850, 2140)), (f"SERVICE CHARGE {short}",))
        ledger.add(last, "CREDIT", rng.randint(250, 340), ("GROSS INTEREST",))
    ledger.add(
        weekday(date(2026, 4, 7)), "DEBIT", 1_284_020, ("DD HMRC VAT",),
        ("HMRC VAT", "VAT return Q4 2025"),
    )  # fmt: skip
    ledger.add(weekday(date(2026, 3, 18)), "DEBIT", 2500, ("CHAPS PAYMENT FEE",))
    for index in range(8):
        customer = CUSTOMERS[index % len(CUSTOMERS)]
        number = 1040 + index * 3 + rng.randint(0, 2)
        day = in_period(PERIOD_START + timedelta(days=rng.randint(2, 58)))
        bank = customer.upper().replace("&", "AND")[:18].rstrip()
        text = (f"FP {bank} SINV{number}",) if index % 3 else (f"BGC {bank}", f"REF SINV-{number}")
        amount = rng.randint(2_000, 25_000) * 100 + rng.choice((0, 0, 50, 99))
        ledger.add(day, "CREDIT", amount, text, (customer, f"SINV-{number}"), ledger.booked(day))
    kestrel = next(s for s in SUPPLIERS if s.name.startswith("Kestrel"))
    day = weekday(date(2026, 3, 27))
    ledger.add(
        day, "CREDIT", 13_500, (f"FP {kestrel.bank_name} REFUND CN0117",),
        (kestrel.name, "Credit note CN-0117"),
    )  # fmt: skip
    for merchant, amount in CARD_ONLY:
        day = in_period(PERIOD_START + timedelta(days=rng.randint(1, 59)))
        ledger.add(day, "DEBIT", amount, (f"CARD {CARD} {merchant}",))


# --- Receipts ---


@dataclass(frozen=True)
class Merchant:
    name: str
    address: tuple[str, ...]
    vat_no: str | None
    card_text: str
    items: tuple[tuple[str, int], ...]
    font: str
    date_format: str
    title: str
    vat_rate: int
    prefix: str


MERCHANTS = (
    Merchant(
        "Copperleaf Café", ("21 Briggate", "Leeds LS1 6HD"), "GB 301 4471 20", "COPPERLEAF CAFE",
        (("Flat white", 340), ("Americano", 290), ("Bacon roll", 450), ("Sparkling water", 195),
         ("Almond croissant", 325)),
        "Courier", "%d/%m/%Y", "RECEIPT", 20, "CL",
    ),
    Merchant(
        "Riverside Fuel", ("Kirkstall Road", "Leeds LS4 2AZ"), "GB 640 2219 85",
        "RIVERSIDE FUEL KIRKS",
        (("Unleaded 38.21 L", 5689), ("Diesel 41.06 L", 6402), ("Screenwash 5 L", 699)),
        "Helvetica", "%d/%m/%y", "VAT RECEIPT", 20, "",
    ),
    Merchant(
        "Pennyworth Stationers", ("8 County Arcade", "Leeds LS1 6BH"), "GB 177 3092 41",
        "PENNYWORTH STATIONER",
        (("Lever arch file x 5", 1245), ("Sticky notes, 12 pads", 899),
         ("Printer paper A4 ream", 549), ("Stapler, heavy duty", 1899)),
        "Helvetica", "%d.%m.%Y", "SALES RECEIPT", 20, "PW-",
    ),
    Merchant(
        "Fenwick Taxis", ("Rank 3, City Station", "Leeds LS1 4DY"), None, "FENWICK TAXIS",
        (("Fare: station to Canal Wharf", 1450), ("Fare: Canal Wharf to airport", 3800)),
        "Courier", "%d/%m/%Y", "TAXI RECEIPT", 0, "FT",
    ),
    Merchant(
        "The Marlowe Hotel", ("12 Minster Yard", "York YO1 7JD"), "GB 455 8120 07",
        "MARLOWE HOTEL YORK",
        (("Room, 1 night, B&B", 11900), ("Dinner", 3450), ("Parking", 1200)),
        "Helvetica", "%-d %B %Y", "RECEIPT", 20, "MH",
    ),
    Merchant(
        "Brindle & Oak Hardware", ("44 Otley Road", "Leeds LS6 2AL"), "GB 812 6604 39",
        "BRINDLE AND OAK",
        (("Wood screws 4 x 40, box", 645), ("Drill bit set", 2499), ("Masking tape x 3", 597),
         ("Dust sheets x 2", 1198)),
        "Courier", "%d/%m/%Y", "RECEIPT", 20, "BO",
    ),
    Merchant(
        "Northgate Car Park", ("Northgate", "Wakefield WF1 3AP"), "GB 230 9917 52",
        "NORTHGATE PARKING",
        (("Parking, 4 hours", 1100), ("Parking, all day", 1650)),
        "Courier", "%d/%m/%y", "PARKING RECEIPT", 20, "",
    ),
    Merchant(
        "Wren's Bakery", ("3 Call Lane", "Leeds LS1 7BT"), None, "WRENS BAKERY",
        (("Sandwich platter (10)", 3500), ("Lemon drizzle cake", 1800), ("Orange juice 1 L", 275)),
        "Helvetica", "%d/%m/%Y", "RECEIPT", 0, "W",
    ),
    Merchant(
        "Pennine Rail", ("Ticket office, City Station", "Leeds LS1 4DY"), None,
        "PENNINE RAIL TICKETS",
        (("Anytime return Leeds - London", 24840), ("Off-peak return Leeds - York", 1890)),
        "Helvetica", "%d %b %Y", "TICKET RECEIPT", 0, "PR",
    ),
    Merchant(
        "Mosswood Garden Centre", ("Wetherby Road", "Leeds LS17 9EZ"), "GB 563 4418 90",
        "MOSSWOOD GARDEN CTR",
        (("Office plant, large", 3999), ("Ceramic planter", 2499), ("Plant feed", 450)),
        "Courier", "%d/%m/%Y", "RECEIPT", 20, "MG",
    ),
)  # fmt: skip


@dataclass(frozen=True)
class Receipt:
    merchant: Merchant
    number: str
    day: date
    clock: str
    lines: tuple[Line, ...]
    method: str
    kind: str  # "pdf", "photo" (a JPG taken with a phone) or "scan" (a flat JPG scan)
    file: str

    @property
    def total(self) -> int:
        return sum(line.amount for line in self.lines)

    @property
    def tax(self) -> int:
        rate = self.merchant.vat_rate
        return (self.total * rate * 2 + 100 + rate) // (2 * (100 + rate))

    @property
    def company_card(self) -> bool:
        return CARD in self.method


RECEIPT_KINDS = ("pdf",) * 12 + ("photo",) * 6 + ("scan",) * 2


def build_receipts(rng: random.Random, ledger: Ledger) -> list[tuple[Receipt, Movement | None]]:
    kinds = list(RECEIPT_KINDS)
    rng.shuffle(kinds)
    receipts = []
    for index, kind in enumerate(kinds):
        merchant = MERCHANTS[index % len(MERCHANTS)]
        chosen = rng.sample(merchant.items, k=rng.randint(1, min(3, len(merchant.items))))
        lines = tuple(Line(text, rng.randint(1, 3), price) for text, price in chosen)
        day = PERIOD_START + timedelta(days=rng.randint(0, 59))
        method = rng.choice(
            (f"VISA DEBIT ****{CARD}", f"VISA DEBIT ****{CARD}", "CASH", "CONTACTLESS ****9021")
        )
        extension = "pdf" if kind == "pdf" else "jpg"
        receipt = Receipt(
            merchant=merchant,
            number=f"{merchant.prefix}{rng.randint(10000, 99999)}",
            day=day,
            clock=f"{rng.randint(7, 19):02d}:{rng.randint(0, 59):02d}",
            lines=lines,
            method=method,
            kind=kind,
            file=f"receipts/rcp-{index + 1:02d}.{extension}",
        )
        movement = None
        if receipt.company_card:
            settled = in_period(day + timedelta(days=rng.randint(0, 2)))
            movement = ledger.add(
                settled, "DEBIT", receipt.total, (f"CARD {CARD} {merchant.card_text}",)
            )
        receipts.append((receipt, movement))
    return receipts


# --- Drawing invoices ---


def new_canvas(target: io.BytesIO, size: tuple[float, float] = A4, compress: bool = True) -> Canvas:
    # "invariant" leaves out timestamps and random ids, so the files do not change between runs.
    return Canvas(target, pagesize=size, invariant=1, pageCompression=1 if compress else 0)


class Page:
    """Thin helper so that layouts read as a list of text placements."""

    def __init__(self, canvas: Canvas, invoice: Invoice | None = None) -> None:
        self.canvas = canvas
        self.invoice = invoice
        self.number = 1

    def text(
        self,
        x: float,
        y: float,
        value: str,
        size: float = 10,
        bold: bool = False,
        right: bool = False,
        font: str = "Helvetica",
        grey: bool = False,
        centre: bool = False,
    ) -> None:
        self.canvas.setFont(f"{font}-Bold" if bold else font, size)
        if grey:
            self.canvas.setFillGray(0.38)
        if right:
            self.canvas.drawRightString(x, y, value)
        elif centre:
            self.canvas.drawCentredString(x, y, value)
        else:
            self.canvas.drawString(x, y, value)
        if grey:
            self.canvas.setFillGray(0)

    def rule(self, y: float, x0: float = LEFT, x1: float = RIGHT, width: float = 0.6) -> None:
        self.canvas.setLineWidth(width)
        self.canvas.line(x0, y, x1, y)

    def next_page(self) -> float:
        """Go on on a new page. Returns where the content continues."""
        if self.invoice is None:
            raise ValueError("Only invoices run over several pages.")
        self.text(RIGHT, 40, "Continued on next page", 8, right=True, grey=True)
        self.canvas.showPage()
        self.number += 1
        invoice = self.invoice
        self.text(LEFT, 800, invoice.supplier_name, 11, bold=True)
        label = invoice.supplier.number_label
        self.text(RIGHT, 800, f"{label} {invoice.number} - page {self.number}", 9, right=True)
        self.rule(790)
        return 765.0


def colon(label: str) -> str:
    return f"{label}:" if label[-1].isalnum() else label


def facts(invoice: Invoice) -> list[tuple[str, str]]:
    supplier = invoice.supplier
    rows = [
        (supplier.number_label, invoice.number),
        (supplier.date_label, invoice.show_date(invoice.issued)),
    ]
    if invoice.due is not None and supplier.due_label:
        rows.append((supplier.due_label, invoice.show_date(invoice.due)))
    if invoice.po_number:
        rows.append(("Your order", invoice.po_number))
    if supplier.account_ref:
        rows.append(("Account", supplier.account_ref))
    return rows


@dataclass(frozen=True)
class Table:
    headings: tuple[str, str, str, str]
    grid: bool = False
    shade: str | None = None
    size: float = 9.5


QTY_X, UNIT_X, AMOUNT_X = 365.0, 455.0, RIGHT - 4


def draw_items(page: Page, invoice: Invoice, y: float, table: Table) -> float:
    def headings(y: float) -> float:
        if table.shade:
            page.canvas.setFillColor(colors.HexColor(table.shade))
            page.canvas.rect(LEFT, y - 6, RIGHT - LEFT, 19, stroke=0, fill=1)
            page.canvas.setFillColor(colors.black)
        first, quantity, unit, amount = table.headings
        page.text(LEFT + 4, y, first, table.size, bold=True)
        page.text(QTY_X, y, quantity, table.size, bold=True, right=True)
        page.text(UNIT_X, y, unit, table.size, bold=True, right=True)
        page.text(AMOUNT_X, y, amount, table.size, bold=True, right=True)
        page.rule(y - 6)
        return y - 6

    y = headings(y)
    for line in invoice.lines:
        parts = line.text.split("\n")
        height = 17 + 11 * (len(parts) - 1)
        if y - height < BOTTOM + 20:
            y = headings(page.next_page())
        top = y - 13
        page.text(LEFT + 4, top, parts[0], table.size)
        for number, extra in enumerate(parts[1:], 1):
            page.text(LEFT + 10, top - 11 * number, extra, table.size - 1.5, grey=True)
        page.text(QTY_X, top, str(line.quantity), table.size, right=True)
        page.text(UNIT_X, top, money(line.unit_minor), table.size, right=True)
        page.text(AMOUNT_X, top, money(line.amount), table.size, right=True)
        y -= height
        if table.grid:
            page.rule(y - 1, width=0.3)
    page.rule(y - 2)
    return y - 24


def total_rows(invoice: Invoice, labels: tuple[str, str, str]) -> list[tuple[str, str]]:
    subtotal, vat, total = labels
    style = invoice.supplier.money_style
    rows = []
    if invoice.discount:
        rows += [
            (subtotal, styled(invoice.gross, style)),
            (f"Less discount {invoice.discount_percent}%", styled(-invoice.discount, style)),
            ("Net amount", styled(invoice.net, style)),
        ]
    else:
        rows.append((subtotal, styled(invoice.net, style)))
    rate = invoice.vat_rate
    rows.append((f"{vat} @ {rate}%" if rate else f"{vat} (zero-rated)", styled(invoice.tax, style)))
    rows.append((total, styled(invoice.total, style)))
    return rows


def draw_totals(
    page: Page,
    invoice: Invoice,
    y: float,
    labels: tuple[str, str, str],
    x: float = 350.0,
    box: bool = False,
) -> float:
    rows = total_rows(invoice, labels)
    if y - 20 * len(rows) - 10 < BOTTOM:
        y = page.next_page()
    if box:
        page.canvas.setLineWidth(0.6)
        page.canvas.rect(x - 8, y - 20 * len(rows) + 8, RIGHT - x + 8, 20 * len(rows) + 6)
    for index, (label, value) in enumerate(rows):
        last = index == len(rows) - 1
        page.text(x, y, label, 11.5 if last else 10, bold=last)
        page.text(AMOUNT_X, y, value, 11.5 if last else 10, bold=last, right=True)
        y -= 20
    return y


def bank_details(supplier: Supplier) -> str:
    index = SUPPLIERS.index(supplier)
    sort = f"{40 + index:02d}-{(index * 7) % 90 + 10:02d}-{(index * 13) % 90 + 10:02d}"
    account = f"{(index * 7919 + 1234) % 90_000_000 + 10_000_000:08d}"
    return f"sort code {sort}, account {account}"


def footer(page: Page, invoice: Invoice) -> None:
    supplier = invoice.supplier
    if supplier.bank_style == "dd" and invoice.due is not None:
        terms = f"Collected by Direct Debit on or after {invoice.show_date(invoice.due)}."
    elif invoice.due is not None:
        terms = f"Payment terms: {supplier.terms_days} days."
    else:
        terms = f"Terms: strictly {supplier.terms_days} days from the date of this invoice."
    page.text(LEFT, 62, f"{terms} Please quote {invoice.number} with your payment.", 8)
    page.text(LEFT, 50, f"Pay to {invoice.supplier_name}, {BANK}, {bank_details(supplier)}.", 8)


def buyer_block(page: Page, x: float, y: float, title: str) -> None:
    page.text(x, y, title, 9.5, bold=True)
    for index, line in enumerate(BUYER):
        page.text(x, y - 14 - index * 13, line, 9.5)


def layout_classic(page: Page, invoice: Invoice) -> None:
    supplier = invoice.supplier
    page.text(LEFT, 780, invoice.supplier_name, 16, bold=True)
    for index, line in enumerate((*supplier.address, f"VAT Reg No. {supplier.vat_no}")):
        page.text(LEFT, 762 - index * 13, line, 9)
    page.text(RIGHT, 780, "INVOICE", 20, bold=True, right=True)
    for index, (label, value) in enumerate(facts(invoice)):
        page.text(345, 745 - index * 15, colon(label))
        page.text(RIGHT, 745 - index * 15, value, right=True)
    buyer_block(page, LEFT, 668, "Invoice to")
    y = draw_items(page, invoice, 590, Table(("Description", "Qty", "Unit price", "Amount")))
    draw_totals(page, invoice, y, ("Subtotal", "VAT", f"Total {CURRENCY}"))
    footer(page, invoice)


def layout_banner(page: Page, invoice: Invoice) -> None:
    supplier = invoice.supplier
    page.canvas.setFillColor(colors.HexColor("#1f3a5f"))
    page.canvas.rect(0, 770, WIDTH, 72, stroke=0, fill=1)
    page.canvas.setFillColor(colors.white)
    page.text(LEFT, 798, invoice.supplier_name, 18, bold=True)
    page.canvas.setFillColor(colors.black)
    page.text(LEFT, 742, "Tax Invoice", 14, bold=True)
    for index, (label, value) in enumerate(facts(invoice)):
        page.text(LEFT, 722 - index * 15, f"{colon(label)} {value}")
    buyer_block(page, 360, 742, "Customer")
    y = draw_items(page, invoice, 630, Table(("Item", "Quantity", "Price", "Total")))
    draw_totals(page, invoice, y, ("Net amount", "VAT", "Amount due"))
    address = " | ".join((*supplier.address, f"VAT {supplier.vat_no}"))
    page.text(LEFT, 74, address, 8, grey=True)
    footer(page, invoice)


def layout_compact(page: Page, invoice: Invoice) -> None:
    supplier = invoice.supplier
    page.text(WIDTH / 2, 790, "I N V O I C E", 14, bold=True, centre=True)
    page.rule(778)
    page.text(LEFT, 760, f"From: {invoice.supplier_name}, {', '.join(supplier.address)}", 9)
    page.text(LEFT, 746, f"VAT registration: {supplier.vat_no}", 9)
    page.text(LEFT, 732, f"To: {', '.join(BUYER)}", 9)
    rows = facts(invoice)
    first = "     ".join(f"{colon(label)} {value}" for label, value in rows[:3])
    page.text(LEFT, 706, first)
    if rows[3:]:
        page.text(LEFT, 690, "     ".join(f"{colon(label)} {value}" for label, value in rows[3:]))
    y = draw_items(page, invoice, 660, Table(("Details", "Units", "Rate", "Line total")))
    draw_totals(page, invoice, y, ("Sub-total", "VAT", "TOTAL"))
    footer(page, invoice)


def layout_letter(page: Page, invoice: Invoice) -> None:
    supplier = invoice.supplier
    page.text(RIGHT, 785, invoice.supplier_name, 13, bold=True, right=True)
    for index, line in enumerate((*supplier.address, f"VAT No. {supplier.vat_no}")):
        page.text(RIGHT, 769 - index * 13, line, 9, right=True)
    for index, line in enumerate(BUYER):
        page.text(LEFT, 720 - index * 13, line)
    page.text(LEFT, 655, "INVOICE", 15, bold=True)
    rows = facts(invoice)
    for index, (label, value) in enumerate(rows):
        page.text(LEFT, 636 - index * 15, f"{colon(label)} {value}")
    page.text(LEFT, 636 - len(rows) * 15 - 6, "For services and goods as follows:", 9.5, grey=True)
    y = draw_items(
        page, invoice, 636 - len(rows) * 15 - 32, Table(("Description", "Qty", "Each", "Amount"))
    )
    draw_totals(page, invoice, y, ("Subtotal", "VAT", "Total due"), x=330)
    page.text(LEFT, 92, "With thanks,", 10)
    page.text(LEFT, 78, supplier.short_name, 10, bold=True)
    footer(page, invoice)


def layout_boxed(page: Page, invoice: Invoice) -> None:
    supplier = invoice.supplier
    page.text(LEFT, 785, invoice.supplier_name, 15, bold=True)
    for index, line in enumerate((*supplier.address, f"VAT number {supplier.vat_no}")):
        page.text(LEFT, 769 - index * 12, line, 8.5)
    rows = facts(invoice)
    top = 795.0
    page.canvas.setLineWidth(0.6)
    page.canvas.rect(330, top - 17 * len(rows), RIGHT - 330, 17 * len(rows))
    for index, (label, value) in enumerate(rows):
        y = top - 17 * (index + 1)
        if index:
            page.rule(y + 17, 330, RIGHT, 0.3)
        page.text(336, y + 5, label, 8.5)
        page.text(RIGHT - 6, y + 5, value, 9.5, bold=index == 0, right=True)
    page.text(LEFT, 700, "INVOICE", 18, bold=True)
    page.canvas.rect(LEFT, 612, 250, 72)
    buyer_block(page, LEFT + 8, 670, "Invoice address")
    table = Table(("Item description", "Quantity", "Unit price", "Net amount"), True, "#d9d9d9")
    y = draw_items(page, invoice, 585, table)
    draw_totals(page, invoice, y, ("Total net", "VAT", "Invoice total"), box=True)
    footer(page, invoice)


def layout_modern(page: Page, invoice: Invoice) -> None:
    supplier = invoice.supplier
    teal = colors.HexColor("#2a7d73")
    page.canvas.setFillColor(teal)
    page.canvas.rect(0, 0, 12, HEIGHT, stroke=0, fill=1)
    page.text(LEFT, 778, invoice.supplier_name, 20, bold=True)
    page.canvas.setFillColor(colors.black)
    page.text(LEFT, 762, " | ".join((*supplier.address, supplier.vat_no)), 8.5, grey=True)
    page.text(RIGHT, 790, "AMOUNT DUE", 8, right=True, grey=True)
    page.text(RIGHT, 768, styled(invoice.total, supplier.money_style), 22, bold=True, right=True)
    for index, (label, value) in enumerate(facts(invoice)):
        x = LEFT + index * 102
        page.text(x, 716, label.rstrip(":#. ").upper(), 7.5, grey=True)
        page.text(x, 702, value, 10)
    page.text(LEFT, 668, "BILLED TO", 7.5, grey=True)
    page.text(LEFT, 655, ", ".join(BUYER), 9.5)
    y = draw_items(
        page, invoice, 620, Table(("Description", "Qty", "Price", "Amount"), False, "#eeeeee")
    )
    draw_totals(page, invoice, y, ("Subtotal", "VAT", "Total"))
    footer(page, invoice)


LAYOUTS: dict[str, Callable[[Page, Invoice], None]] = {
    "classic": layout_classic,
    "banner": layout_banner,
    "compact": layout_compact,
    "letter": layout_letter,
    "boxed": layout_boxed,
    "modern": layout_modern,
}


def copy_stamp(canvas: Canvas) -> None:
    canvas.saveState()
    canvas.setFillGray(0.82)
    canvas.translate(WIDTH / 2, HEIGHT / 2 - 40)
    canvas.rotate(32)
    canvas.setFont("Helvetica-Bold", 110)
    canvas.drawCentredString(0, 0, "COPY")
    canvas.restoreState()


def invoice_pdf(invoice: Invoice) -> tuple[bytes, int]:
    """The PDF and its number of pages."""
    target = io.BytesIO()
    canvas = new_canvas(target, compress=invoice.compress)
    if invoice.note == "COPY":
        copy_stamp(canvas)
    page = Page(canvas, invoice)
    LAYOUTS[invoice.supplier.template](page, invoice)
    canvas.save()
    return target.getvalue(), page.number


# --- Scans and photos ---


def _noise(rng: random.Random, size: tuple[int, int], low: int) -> Image.Image:
    noise = Image.frombytes("L", size, rng.randbytes(size[0] * size[1]))
    return noise.point([low + value * (255 - low) // 255 for value in range(256)])


def scan_pages(pdf: bytes, seed: int) -> list[Image.Image]:
    """What a slightly crooked, noisy office scan of each page would look like."""
    rng = random.Random(seed)  # noqa: S311 - reproducible test data
    dpi = rng.choice((150, 150, 170))
    document = pdfium.PdfDocument(pdf)
    pages = []
    for index in range(len(document)):
        picture = document[index].render(scale=dpi / 72).to_pil().convert("L")
        picture = picture.rotate(
            rng.uniform(-2.2, 2.2), resample=Image.Resampling.BICUBIC, fillcolor=248
        )
        picture = picture.filter(ImageFilter.GaussianBlur(rng.uniform(0.45, 0.95)))
        picture = ImageChops.multiply(picture, _noise(rng, picture.size, rng.randint(205, 230)))
        pages.append(picture)
    document.close()
    return pages


def scanned_pdf(pdf: bytes, seed: int) -> bytes:
    target = io.BytesIO()
    canvas = new_canvas(target)
    for picture in scan_pages(pdf, seed):
        image = io.BytesIO()
        picture.save(image, "JPEG", quality=45, optimize=False, progressive=False)
        image.seek(0)
        canvas.drawImage(ImageReader(image), 0, 0, WIDTH, HEIGHT)
        canvas.showPage()
    canvas.save()
    return target.getvalue()


def photo(pdf: bytes, seed: int) -> Image.Image:
    """A receipt photographed with a phone on a desk: tilted, unevenly lit, a little blurred."""
    rng = random.Random(seed)  # noqa: S311 - reproducible test data
    document = pdfium.PdfDocument(pdf)
    paper = document[0].render(scale=150 / 72).to_pil().convert("L")
    document.close()
    paper = ImageOps.colorize(paper, black=(28, 28, 34), white=(246, 242, 232))
    paper = paper.convert("RGBA").rotate(
        rng.uniform(-8, 8), resample=Image.Resampling.BICUBIC, expand=True
    )
    margin = rng.randint(70, 130)
    size = (paper.width + 2 * margin, paper.height + 2 * margin)
    desk = Image.new("RGB", size, rng.choice(((112, 84, 58), (92, 96, 104), (150, 128, 100))))
    desk = ImageChops.multiply(desk, _noise(rng, size, 190).convert("RGB"))
    shadow = Image.new("RGBA", paper.size, (0, 0, 0, 0))
    shadow.putalpha(paper.getchannel("A").point(lambda value: value * 90 // 255))
    desk.paste(shadow, (margin + 9, margin + 12), shadow.filter(ImageFilter.GaussianBlur(8)))
    desk.paste(paper, (margin, margin), paper)
    light = Image.linear_gradient("L").rotate(rng.choice((0, 90, 180, 270))).resize(size)
    light = light.point([175 + value * 80 // 255 for value in range(256)])
    picture = ImageChops.multiply(desk, light.convert("RGB"))
    picture = picture.filter(ImageFilter.GaussianBlur(rng.uniform(0.6, 1.1)))
    return ImageChops.multiply(picture, _noise(rng, size, 225).convert("RGB"))


def photo_jpeg(pdf: bytes, seed: int) -> bytes:
    return jpeg(photo(pdf, seed), 72)


def scan_jpeg(pdf: bytes, seed: int) -> bytes:
    return jpeg(scan_pages(pdf, seed)[0], 60)


def jpeg(picture: Image.Image, quality: int) -> bytes:
    target = io.BytesIO()
    picture.save(target, "JPEG", quality=quality, optimize=False, progressive=False)
    return target.getvalue()


# --- Drawing receipts ---


def receipt_pdf(receipt: Receipt) -> bytes:
    merchant = receipt.merchant
    font = merchant.font
    rows = len(receipt.lines)
    height = (150 + 14 * rows + (12 if merchant.vat_no else 0)) * mm / 2.2
    width = 80 * mm
    target = io.BytesIO()
    canvas = new_canvas(target, (width, height))
    page = Page(canvas)
    middle, left, right = width / 2, 12.0, width - 12
    y = height - 26
    page.text(middle, y, merchant.name, 11, bold=True, font=font, centre=True)
    for line in merchant.address:
        y -= 11
        page.text(middle, y, line, 7.5, font=font, centre=True)
    if merchant.vat_no:
        y -= 11
        page.text(middle, y, f"VAT No: {merchant.vat_no}", 7.5, font=font, centre=True)
    y -= 20
    page.text(middle, y, merchant.title, 9.5, bold=True, font=font, centre=True)
    y -= 16
    page.text(
        left, y, f"{show_date(receipt.day, merchant.date_format)}  {receipt.clock}", 8, font=font
    )
    page.text(right, y, f"No. {receipt.number}", 8, font=font, right=True)
    y -= 8
    page.text(middle, y, "-" * 38, 8, font=font, centre=True)
    for item in receipt.lines:
        y -= 13
        page.text(left, y, f"{item.quantity} x {item.text}", 8, font=font)
        page.text(right, y, money(item.amount), 8, font=font, right=True)
    y -= 10
    page.text(middle, y, "-" * 38, 8, font=font, centre=True)
    y -= 15
    page.text(left, y, "TOTAL", 10, bold=True, font=font)
    page.text(right, y, f"£{money(receipt.total)}", 10, bold=True, font=font, right=True)
    if merchant.vat_rate:
        y -= 12
        page.text(left, y, f"incl. VAT {merchant.vat_rate}%", 7.5, font=font)
        page.text(right, y, money(receipt.tax), 7.5, font=font, right=True)
    y -= 16
    page.text(left, y, receipt.method, 8, font=font)
    y -= 18
    page.text(middle, y, "Thank you for your custom", 7.5, font=font, centre=True)
    canvas.save()
    return target.getvalue()


# --- The bank statement and the listing ---

ROW, EXTRA = 15.0, 10.5
TOP_ROW, LOWEST_ROW = 668.0, 118.0
OUT_X, IN_X = 430.0, 492.0


def _statement_pages(lines: Sequence[Movement]) -> list[list[Movement]]:
    pages: list[list[Movement]] = [[]]
    room = TOP_ROW - LOWEST_ROW
    for movement in lines:
        height = ROW + EXTRA * (len(movement.lines or ()) - 1)
        if height > room:
            pages.append([])
            room = TOP_ROW - LOWEST_ROW
        pages[-1].append(movement)
        room -= height
    return pages


def statement_pdf(lines: Sequence[Movement], opening: int) -> bytes:
    target = io.BytesIO()
    canvas = new_canvas(target)
    page = Page(canvas)
    pages = _statement_pages(lines)
    balance = opening
    for number, rows in enumerate(pages, 1):
        page.text(LEFT, 795, BANK, 15, bold=True)
        page.text(RIGHT, 795, f"Page {number} of {len(pages)}", 9, right=True)
        page.text(LEFT, 774, "Business Current Account statement", 10, bold=True)
        page.text(LEFT, 760, f"{BUYER[0]}, {BUYER[1]}, {BUYER[2]}", 9)
        page.text(LEFT, 746, "Sort code 30-94-17     Account number 51734028     Currency GBP", 9)
        page.text(LEFT, 732, "Statement period 1 March 2026 to 30 April 2026", 9)
        y = 700.0
        for x, heading, right in (
            (LEFT, "Date", False),
            (112, "Description", False),
            (OUT_X, "Paid out", True),
            (IN_X, "Paid in", True),
            (RIGHT, "Balance", True),
        ):
            page.text(x, y, heading, 9, bold=True, right=right)
        page.rule(y - 6)
        y = TOP_ROW + ROW
        y -= ROW
        label = "Opening balance" if number == 1 else "Balance brought forward"
        page.text(112, y, label, 8.5)
        page.text(RIGHT, y, money(balance), 8.5, right=True)
        for movement in rows:
            y -= ROW
            printed = movement.lines or ("",)
            balance += movement.amount if movement.direction == "CREDIT" else -movement.amount
            movement.balance = balance
            page.text(LEFT, y, show_date(movement.day, STATEMENT_DATE), 8.5)
            page.text(112, y, printed[0], 8.5)
            x = IN_X if movement.direction == "CREDIT" else OUT_X
            page.text(x, y, money(movement.amount), 8.5, right=True)
            page.text(RIGHT, y, money(balance), 8.5, right=True)
            for extra in printed[1:]:
                y -= EXTRA
                page.text(112, y, extra, 8.5)
        y -= ROW + 4
        last = number == len(pages)
        page.text(112, y, "Closing balance" if last else "Balance carried forward", 8.5, bold=True)
        page.text(RIGHT, y, money(balance), 8.5, bold=True, right=True)
        page.text(
            LEFT, 40, f"{BANK}, 1 Calder Street, Halifax HX1 1AA. Calls may be recorded.", 7,
            grey=True,
        )  # fmt: skip
        canvas.showPage()
    canvas.save()
    return target.getvalue()


def listing_xlsx(rows: Sequence[Movement], opening: int) -> bytes:
    workbook = openpyxl.Workbook()
    sheet = workbook.worksheets[0]
    sheet.title = "Account Transactions"
    sheet.append([BUYER[0]])
    sheet.append(["Account Transactions - Business Current Account (1200)"])
    sheet.append(["From 1 March 2026 to 30 April 2026"])
    sheet.append([])
    sheet.append(["Date", "Description", "Reference", "Amount", "Balance"])
    for cell in sheet[5]:
        cell.font = Font(bold=True)
    sheet.append([None, "Opening Balance", None, None, opening / 100])
    balance = opening
    for movement in rows:
        entry = movement.listing
        if entry is None:
            continue
        signed = movement.amount if movement.direction == "CREDIT" else -movement.amount
        balance += signed
        movement.listing_balance = balance
        sheet.append(
            [entry.day, entry.description, entry.reference or None, signed / 100, balance / 100]
        )
        sheet.cell(sheet.max_row, 1).number_format = "dd/mm/yyyy"
    sheet.append([None, "Closing Balance", None, None, balance / 100])
    for row in sheet.iter_rows(min_row=6, min_col=4, max_col=5):
        for cell in row:
            cell.number_format = "#,##0.00"
    for column, width in zip("ABCDE", (12, 38, 26, 14, 14), strict=True):
        sheet.column_dimensions[column].width = width
    saved = io.BytesIO()
    workbook.save(saved)
    # A workbook records when it was saved, in its properties and in the zip entries.
    target = io.BytesIO()
    with zipfile.ZipFile(saved) as source, zipfile.ZipFile(target, "w") as output:
        for name in source.namelist():
            content = re.sub(
                rb"\d{4}-\d\d-\d\dT[\d:]+Z", b"2026-05-01T09:00:00Z", source.read(name)
            )
            info = zipfile.ZipInfo(name, (2026, 5, 1, 9, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            output.writestr(info, content)
    return target.getvalue()


# --- The dataset ---


@dataclass
class Dataset:
    originals: list[Invoice]
    pairs: list[DuplicatePair]
    negatives: list[HardNegative]
    payments: list[Payment]
    movements: list[Movement]
    receipts: list[tuple[Receipt, Movement | None]]
    statement: list[Movement] = field(default_factory=list)
    listing: list[Movement] = field(default_factory=list)

    @property
    def invoices(self) -> list[Invoice]:
        return sorted([*self.originals, *(pair.copy for pair in self.pairs)], key=lambda i: i.key)


def build() -> Dataset:
    originals, pairs, negatives = build_invoices(random.Random(SEED))  # noqa: S311 - reproducible test data
    ledger = Ledger(random.Random(SEED + 1))  # noqa: S311
    payments = build_payments(random.Random(SEED + 2), originals, ledger)  # noqa: S311
    unrelated(random.Random(SEED + 3), ledger)  # noqa: S311
    receipts = build_receipts(random.Random(SEED + 4), ledger)  # noqa: S311
    data = Dataset(originals, pairs, negatives, payments, ledger.movements, receipts)
    data.statement = sorted(
        (m for m in ledger.movements if m.lines is not None), key=lambda m: (m.day, m.seq)
    )
    for number, movement in enumerate(data.statement, 1):
        movement.statement_key = f"S-{number:03d}"
    data.listing = sorted(
        (m for m in ledger.movements if m.listing is not None),
        key=lambda m: (m.listing.day if m.listing else m.day, m.seq),
    )
    for number, movement in enumerate(data.listing, 1):
        movement.listing_key = f"L-{number:03d}"
    payments.sort(key=lambda p: (p.movement.day, p.movement.seq))
    for number, payment in enumerate(payments, 1):
        payment.key = f"P-{number:03d}"
    return data


def render(data: Dataset, folder: Path, only: Collection[str] | None) -> dict[str, int]:
    """Writes the documents. Returns the number of pages of each invoice."""
    pages: dict[str, int] = {}

    def write(name: str, make: Callable[..., bytes], *arguments: Any) -> None:
        if only is None or name in only:
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(make(*arguments))

    for invoice in data.invoices:
        content, pages[invoice.file] = invoice_pdf(invoice)
        if invoice.scanned:
            write(invoice.file, scanned_pdf, content, 1000 + invoice.key)
        else:
            write(invoice.file, bytes, content)
    for number, (receipt, _) in enumerate(data.receipts, 1):
        content = receipt_pdf(receipt)
        if receipt.kind == "photo":
            write(receipt.file, photo_jpeg, content, 2000 + number)
        elif receipt.kind == "scan":
            write(receipt.file, scan_jpeg, content, 2000 + number)
        else:
            write(receipt.file, bytes, content)
    # Drawing the statement and the listing sets the balances, which the ground truth needs.
    statement = statement_pdf(data.statement, STATEMENT_OPENING)
    write("bank-statement.pdf", bytes, statement)
    listing = listing_xlsx(data.listing, LISTING_OPENING)
    write("transaction-listing.xlsx", bytes, listing)
    return pages


def ground_truth(data: Dataset, pages: dict[str, int]) -> dict[str, Any]:
    documents: list[dict[str, Any]] = []
    for invoice in data.invoices:
        documents.append(
            {
                "file": invoice.file,
                "doc_type": "INVOICE",
                "template": invoice.supplier.template,
                "scanned": invoice.scanned,
                "pages": pages[invoice.file],
                "invoice": {
                    "invoice_number": invoice.number,
                    "supplier_name": invoice.supplier_name,
                    "invoice_date": invoice.issued.isoformat(),
                    "due_date": invoice.due.isoformat() if invoice.due else None,
                    "currency": CURRENCY,
                    "subtotal_minor": invoice.net,
                    "tax_minor": invoice.tax,
                    "total_minor": invoice.total,
                    "discount_minor": invoice.discount,
                    "vat_rate_percent": invoice.vat_rate,
                    "po_number": invoice.po_number,
                    "supplier_tax_id": invoice.supplier.vat_no,
                },
            }
        )
    for receipt, movement in data.receipts:
        documents.append(
            {
                "file": receipt.file,
                "doc_type": "RECEIPT",
                "scanned": receipt.kind != "pdf",
                "capture": receipt.kind,
                "receipt": {
                    "merchant_name": receipt.merchant.name,
                    "receipt_date": receipt.day.isoformat(),
                    "currency": CURRENCY,
                    "total_minor": receipt.total,
                    "tax_minor": receipt.tax,
                    "receipt_number": receipt.number,
                    "payment_method": receipt.method,
                },
                "card_payment_line": movement.statement_key if movement else None,
            }
        )
    documents.append(
        {
            "file": "bank-statement.pdf",
            "doc_type": "BANK_STATEMENT",
            "scanned": False,
            "opening_balance_minor": STATEMENT_OPENING,
            "closing_balance_minor": data.statement[-1].balance,
            "transactions": [
                {
                    "key": m.statement_key,
                    "txn_date": m.day.isoformat(),
                    "direction": m.direction,
                    "amount_minor": m.amount,
                    "description": m.description,
                    "balance_minor": m.balance,
                }
                for m in data.statement
            ],
        }
    )
    documents.append(
        {
            "file": "transaction-listing.xlsx",
            "doc_type": "TRANSACTION_LISTING",
            "scanned": False,
            "opening_balance_minor": LISTING_OPENING,
            "closing_balance_minor": data.listing[-1].listing_balance,
            "transactions": [
                {
                    "key": m.listing_key,
                    "txn_date": m.listing.day.isoformat(),
                    "direction": m.direction,
                    "amount_minor": m.amount,
                    "description": m.listing.description,
                    "reference": m.listing.reference or None,
                    "balance_minor": m.listing_balance,
                    "same_payment_as": m.statement_key or None,
                }
                for m in data.listing
                if m.listing is not None
            ],
        }
    )
    return {
        "dataset_name": DATASET_NAME,
        "dataset_version": DATASET_VERSION,
        "seed": SEED,
        "batch": {
            "currency": CURRENCY,
            "period_start": PERIOD_START.isoformat(),
            "period_end": PERIOD_END.isoformat(),
            "date_order": "DMY",
        },
        "documents": documents,
        "duplicate_pairs": [
            {
                "files": [pair.original.file, pair.copy.file],
                "kind": pair.kind,
                "case": pair.case,
                "detail": pair.detail,
            }
            for pair in data.pairs
        ],
        "hard_negatives": [
            {
                "files": [invoice.file for invoice in negative.invoices],
                "kind": negative.kind,
                "detail": negative.detail,
            }
            for negative in data.negatives
        ],
        "payments": [
            {
                "key": payment.key,
                "transactions": [
                    key
                    for key in (payment.movement.statement_key, payment.movement.listing_key)
                    if key
                ],
                "kind": payment.kind,
                "amount_minor": payment.movement.amount,
                "fee_minor": payment.fee,
                "allocations": [
                    {"invoice": invoice.file, "amount_minor": amount}
                    for invoice, amount in payment.allocations
                ],
            }
            for payment in data.payments
        ],
    }


def counts(truth: dict[str, Any]) -> dict[str, Any]:
    """The figures the README states, computed from the ground truth."""
    documents = truth["documents"]
    invoices = [d for d in documents if d["doc_type"] == "INVOICE"]
    receipts = [d for d in documents if d["doc_type"] == "RECEIPT"]
    statement = next(d for d in documents if d["doc_type"] == "BANK_STATEMENT")
    listing = next(d for d in documents if d["doc_type"] == "TRANSACTION_LISTING")
    payments = truth["payments"]
    in_payments = {key for payment in payments for key in payment["transactions"]}
    paid = {a["invoice"] for payment in payments for a in payment["allocations"]}
    return {
        "invoices": len(invoices),
        "templates": dict(sorted(Counter(d["template"] for d in invoices).items())),
        "scanned_invoices": sum(d["scanned"] for d in invoices),
        "two_page_invoices": sum(d["pages"] > 1 for d in invoices),
        "duplicates": dict(sorted(Counter(p["kind"] for p in truth["duplicate_pairs"]).items())),
        "hard_negative_groups": dict(
            sorted(Counter(n["kind"] for n in truth["hard_negatives"]).items())
        ),
        "hard_negative_invoices": sum(len(n["files"]) for n in truth["hard_negatives"]),
        "receipts": dict(
            sorted(Counter(Path(d["file"]).suffix.lstrip(".") for d in receipts).items())
        ),
        "photographed_receipts": sum(d["capture"] == "photo" for d in receipts),
        "statement_lines": len(statement["transactions"]),
        "listing_lines": len(listing["transactions"]),
        "listing_twins": sum(t["same_payment_as"] is not None for t in listing["transactions"]),
        "payments": dict(sorted(Counter(p["kind"] for p in payments).items())),
        "invoices_with_payments": len(paid),
        "unrelated_statement_lines": sum(
            t["key"] not in in_payments for t in statement["transactions"]
        ),
        "unrelated_listing_lines": sum(
            t["key"] not in in_payments for t in listing["transactions"]
        ),
        "credits_on_statement": sum(t["direction"] == "CREDIT" for t in statement["transactions"]),
        "payments_only_on_statement": sum(
            all(key.startswith("S-") for key in p["transactions"]) for p in payments
        ),
        "payments_only_in_listing": sum(
            all(key.startswith("L-") for key in p["transactions"]) for p in payments
        ),
    }


def readme(truth: dict[str, Any], size: int) -> str:
    figures = counts(truth)
    out = f"evaluation/dataset/{DATASET_VERSION}"
    photos = figures["photographed_receipts"]
    one_view = f"{figures['payments_only_on_statement']} / {figures['payments_only_in_listing']}"
    other = figures["unrelated_statement_lines"]
    negatives = figures["hard_negative_invoices"]
    groups = sum(figures["hard_negative_groups"].values())
    rates = " or ".join(
        f"{rate} %"
        for rate in sorted(
            {d["invoice"]["vat_rate_percent"] for d in truth["documents"] if "invoice" in d},
            reverse=True,
        )
    )
    templates = ", ".join(f"{name} {count}" for name, count in figures["templates"].items())
    duplicates = figures["duplicates"]
    payments = figures["payments"]
    receipts = figures["receipts"]
    batch = truth["batch"]
    return f"""# DocuMatch synthetic evaluation dataset {DATASET_VERSION}

**Everything here is synthetic.** Every supplier, customer, person, address, VAT number, bank
account and amount was invented by `{GENERATOR}`; any likeness to a real business is
accidental. Results measured on these documents may not transfer to real documents.

This file, `ground_truth.json` and `manifest.json` are written by the generator, so every figure
below is counted from the ground truth, not typed by hand. Do not edit the files: change the
generator and run it again.

```
backend\\.venv\\Scripts\\python {GENERATOR.replace("/", chr(92))} [--out {out}]
```

Running it again writes byte-identical files (seed {truth["seed"]}; PDFs without creation dates or
random ids; fixed JPEG settings; fixed workbook timestamps). `manifest.json` holds the SHA-256 of
every file.

## Batch

Currency {batch["currency"]}, period {batch["period_start"]} to {batch["period_end"]}, dates
day-first ({batch["date_order"]}).

## Contents (`documents/`)

| What | Count |
|---|---|
| Invoice PDFs (`invoices/`) | {figures["invoices"]} |
| Invoice templates | {len(figures["templates"])}: {templates} |
| Invoices rasterised as scans (image only, no text layer) | {figures["scanned_invoices"]} |
| Invoices of two pages, totals on page 2 | {figures["two_page_invoices"]} |
| Duplicate pairs: exact re-renders | {duplicates.get("EXACT_RERENDER", 0)} |
| Duplicate pairs: near-duplicates | {duplicates.get("NEAR_DUPLICATE", 0)} |
| Hard negatives: look-alike invoices that are not duplicates (groups) | {negatives} ({groups}) |
| Receipts (`receipts/`): PDF | {receipts.get("pdf", 0)} |
| Receipts: JPG (of which photographed on a desk) | {receipts.get("jpg", 0)} ({photos}) |
| Bank statement PDF (`bank-statement.pdf`): lines | {figures["statement_lines"]} |
| Transaction listing XLSX (`transaction-listing.xlsx`): lines | {figures["listing_lines"]} |
| Listing lines that are the same payment as a statement line | {figures["listing_twins"]} |
| Payments: exact | {payments.get("EXACT", 0)} |
| Payments: reduced by a bank fee | {payments.get("FEE_REDUCED", 0)} |
| Payments: one payment for several invoices | {payments.get("MULTI_INVOICE", 0)} |
| Payments: part payments (two per invoice) | {payments.get("SPLIT", 0)} |
| Payments only on the statement / only in the listing | {one_view} |
| Invoices with at least one payment | {figures["invoices_with_payments"]} |
| Statement lines that pay no invoice (rent, salaries, card spend, fees, credits) | {other} |
| Listing lines that pay no invoice | {figures["unrelated_listing_lines"]} |
| Credits on the statement | {figures["credits_on_statement"]} |

Size of `documents/`: {size / 1_000_000:.1f} MB.

## How it was made

- **Suppliers.** {len(SUPPLIERS)} invented suppliers, each with its own template, invoice-number
  style (`NW-2026-0042`, `OC/26/0057`, `20417`, `RS0214/26`, ...), label wording ("Invoice No.",
  "Inv #", "Bill number", "Tax invoice no.", "Our invoice", ...), day-first date format
  (`05/03/2026`, `5 March 2026`, `05.03.2026`, `2026-03-05`, `05/03/26`, ...), money format and
  payment terms. Some print a due date, some only their terms. Invoices have VAT at {rates},
  some a discount, some a purchase order or account number, some items over two lines, and
  {figures["two_page_invoices"]} run over two pages with the totals on page 2.
- **Scans.** About 30 % of the invoices were drawn, rendered at 150-170 dpi, rotated up to
  2.2 degrees, blurred, given paper noise and stored as grayscale JPEG pages in a PDF without a
  text layer.
- **Duplicates.** 10 of the 100 invoices repeat another one (`duplicate_pairs`, as
  `[original, copy]`, with a `case`). Exact re-renders, other bytes but the same content: 3
  scanned from paper (`RESCANNED`), 1 exported again (`EXPORTED_AGAIN`), 1 with a "COPY" stamp
  (`COPY_STAMP`). Near-duplicates: re-issued three weeks later under a new number and date with
  the same lines and total (`REISSUED_NEW_NUMBER`); the number with a suffix such as "-A" or "/R"
  (`NUMBER_SUFFIX`); a letter O for a zero (`LETTER_O_FOR_ZERO`); the number without its
  separators (`NUMBER_WITHOUT_SEPARATORS`); the same number re-issued a week later with the
  supplier's name written out (`NAME_WRITTEN_OUT`). A copy has no payment of its own.
- **Hard negatives.** {negatives} invoices look like duplicates but are not; they are listed in
  `hard_negatives` and never in `duplicate_pairs`, and are paid like other invoices. Three
  monthly series (a van lease, a cleaning contract, a software subscription), each three invoices
  with the same supplier, lines and total, consecutive numbers and one month apart; and two
  suppliers billing the same total on the same day.
- **What the duplicate cases cover, honestly.** The cases were chosen from what happens in
  accounts payable, not from the app's rules. Some are the kinds the app's rules name (a letter
  O for a zero, the same number); others are not, such as a new number and date for the same
  goods, or a suffix on the number, and may well be missed. With 10 true pairs and {negatives}
  look-alikes, precision and recall each rest on few cases: one pair more or less moves recall
  by 10 points. Read them as an indication, not a rate.
- **Payments.** The statement and the listing are two views of one business current account.
  Supplier payments are described as banks print them: with the invoice number, with it
  compacted (`NW20260042`), with only the supplier's name, cut off after 28 characters, in mixed
  case, over two lines, or as a direct debit. Fee-reduced payments are the invoice total less a
  bank fee of £5 to £20 (`fee_minor`). The listing comes from the accounts: the supplier's full
  name, the invoice number as reference (not always), and sometimes the day before the bank's
  date. One direct debit is only on the statement; two late-April payments are only in the
  listing. Rent, salaries, VAT, energy, card spend, bank charges, interest, customer receipts
  (with our own sales invoice numbers) and a supplier refund pay no invoice.
- **Receipts.** {sum(receipts.values())} till receipts of 10 invented merchants: PDFs, flat
  scans and phone photos (tilted on a desk, uneven light). Those paid with the company card
  ({CARD}) have a card line on the statement (`card_payment_line`); receipts take no part in the
  invoice matching.

## Ground truth (`ground_truth.json`)

Format as in `docs/phase-4-contract.md` section 5.1: amounts in minor units (pence), dates ISO,
paths relative to `documents/`. Values are the ones that were printed. Additions to the contract:
`subtotal_minor` is the amount before VAT (after any discount, shown in `discount_minor`);
invoices also give `pages`, `vat_rate_percent`, `po_number` and `supplier_tax_id`; statement and
listing lines give `balance_minor`, listing lines `reference`; receipts give `capture`
(`pdf`, `scan`, `photo`), `tax_minor`, `receipt_number`, `payment_method` and
`card_payment_line`; payments give `amount_minor` (the money that moved) and `fee_minor`, so that
`amount_minor + fee_minor` equals the sum of the allocations.
"""


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_text(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def generate(out: Path, only: Collection[str] | None = None) -> dict[str, Any]:
    """Writes the dataset to ``out``. With ``only``, just those documents (paths relative to
    ``documents/``) and ``ground_truth.json``, without README and manifest; for tests.
    """
    folder = out / "documents"
    if only is None and folder.exists():
        for stale in sorted(folder.rglob("*"), reverse=True):
            if stale.is_file():
                stale.unlink()
            else:
                stale.rmdir()
    folder.mkdir(parents=True, exist_ok=True)
    data = build()
    pages = render(data, folder, only)
    truth = ground_truth(data, pages)
    write_text(out / "ground_truth.json", json.dumps(truth, indent=2, ensure_ascii=False) + "\n")
    if only is None:
        size = sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())
        write_text(out / "README.md", readme(truth, size))
        files = sorted(
            path for path in out.rglob("*") if path.is_file() and path.name != "manifest.json"
        )
        manifest = {
            "dataset_name": DATASET_NAME,
            "dataset_version": DATASET_VERSION,
            "seed": SEED,
            "generator": GENERATOR,
            "files": {path.relative_to(out).as_posix(): sha256(path) for path in files},
        }
        write_text(out / "manifest.json", json.dumps(manifest, indent=2) + "\n")
    return truth


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="target folder")
    arguments = parser.parse_args()
    started = time.perf_counter()
    truth = generate(arguments.out)
    figures = counts(truth)
    print(json.dumps(figures, indent=2))
    print(f"Wrote the dataset to {arguments.out} in {time.perf_counter() - started:.1f} s")


if __name__ == "__main__":
    main()
