"""Names and numbers in bank descriptions."""

import pytest
from engine_facts import payment

from app.engines.similarity import (
    Description,
    contains_name,
    counterparty_name,
    finds,
    is_bank_charge,
    prepare,
    supplier_similarity,
)
from app.engines.twins import find_twins
from app.pipelines.normalise import party_name


def similarity(supplier: str, description: str) -> float:
    return supplier_similarity(party_name(supplier), Description.of(description))


@pytest.mark.parametrize(
    ("supplier", "description", "low", "high"),
    [
        ("Northwind Supplies Ltd.", "TRF NORTHWIND SUPPLIES LTD", 100, 100),
        ("Northwind Supplies Ltd.", "TRF NORTHWINDSUPPLIES", 100, 100),
        ("Brightwater Cleaning Services", "TRF BRIGHTWATER CLEANING SERV", 85, 100),
        ("Brightwater Cleaning Services", "TRF SERVICES", 0, 0),
        ("Brightwater Cleaning Services", "TRF CLEANING SERVICES", 0, 84),
        ("Brightwater Cleaning Services", "TRF BRIGHTWATER CLEANING SUPPLIES", 0, 84),
        ("City Services", "CITY PARKING SERVICES", 0, 84),
        ("Prime", "AMAZON PRIME SUBSCRIPTION", 0, 84),
        ("Amazon", "AMAZON PRIME SUBSCRIPTION", 0, 84),
        ("BP", "POS 1234 BP HEALTHCARE", 0, 84),
        ("Shell", "SHELL ROCK CAFE", 0, 84),
        ("3M", "3M MALAYSIA", 0, 84),
        ("Acme", "IBG ACME LOGISTICS", 0, 84),
        ("Northwind Supplies", "NORTHWIND SUPPLIES LOGISTICS", 0, 84),
        ("Northwind Supplies Ltd.", "TRF NORTHWIND SUPPLIES", 100, 100),
        ("Acme Sdn Bhd", "IBG ACME SDN BHD", 100, 100),
        ("Northwind Supplies", "TRF NORTHWIND SUPPLIES INV 0042 JAN", 100, 100),
        ("Northwind Supplies", "TRF NORTHWIND SUPPLIES FEE", 100, 100),
        ("Acme", "IBG ACME MOBILE", 0, 84),
        ("Acme", "IBG ACME ONLINE", 0, 84),
        ("Acme", "IBG ACME DIRECT", 0, 84),
        ("Acme", "IBG ACME CREDIT", 0, 84),
        ("Acme", "IBG ACME BANK", 0, 84),
        ("Acme", "IBG ACME PAY", 0, 84),
        ("Acme", "IBG ACME SERVICE CENTRE", 0, 84),
        ("Acme", "IBG ACME RENTAL", 0, 84),
        ("Acme", "IBG ACME WISE", 0, 84),
        ("Acme", "IBG ACME & SONS", 0, 84),
        ("HP", "TRF HP", 100, 100),
        ("Smith & Jones Ltd", "TRF SMITH AND JONES", 85, 100),
        ("Payment Services Ltd", "TRF PAYMENT", 0, 0),
        ("Northwind Supplies Ltd.", "IBG 7712 0001", 0, 0),
    ],
)
def test_supplier_similarity(supplier: str, description: str, low: float, high: float) -> None:
    assert low <= similarity(supplier, description) <= high


@pytest.mark.parametrize(
    ("number", "text", "found"),
    [
        ("INV-1", "INV-12", False),
        ("INV-12", "PAY INV-12.", True),
        ("1001", "210015", False),
        ("1001", "AMT 1,001.50", False),
        ("100200", "ACC 100200", False),
        ("100200", "PAY 100200", True),
        ("1001", "INV NO 1001", True),
        ("1001", "INVOICE NO. 1001", True),
        ("1001", "TRF #1001", True),
        ("1001", "ACCT #1001", False),
        ("1001", "ACCT NO 1001", False),
        ("1001", "PO NO 1001", False),
        ("1001", "TEL NO 1001", False),
        ("1001", "REF:1001", False),
        ("1001", "NO 1001", False),
        ("12345678", "CARD 1234-5678", False),
        ("12345678", "PAY 12345678", True),
        ("123456", "ACC 123-456", False),
        ("100126", "PAYMENT 10/01/26", False),
        ("260110", "PAYMENT 26-01-10", False),
        ("0050", "OC/26/0050", False),
        ("OC/26/0050", "PAY OC/26/0050", True),
        ("INV-0042", "NORTHWIND/INV-0042", True),
        ("INV-0042", "NORTHWIND/INV-0042/A", False),
        ("INV-0042", "INV-0042-2", False),
        ("INV-2026/0042", "INV20260042", True),
        ("INV20260042", "INV-2026/0042", True),
        ("PENDING", "PENDING", False),
    ],
)
def test_finding_numbers(number: str, text: str, found: bool) -> None:
    prepared = prepare(number)
    assert (prepared is not None and finds(prepared, text)) is found


@pytest.mark.parametrize(
    ("supplier", "description", "expected"),
    [
        # The letters of an invoice number are no more of a name (QA of the whole system, M1).
        ("Bravo Tools", "BRAVO TOOLS BT-77702", 100.0),
        ("Acme Ltd", "TRF ACME LTD SI-2026-001", 100.0),
        ("Bravo Tools", "BRAVO TOOLS INV BT-77702", 100.0),
        # Longer names still are, also next to a reference.
        ("Acme", "ACME LOGISTICS/INV-0042", 75.0),
        ("Acme", "ACME ONLINE BT-1", 75.0),
        ("Acme", "ACME BT 77702", 75.0),
    ],
)
def test_a_reference_after_the_name_is_no_longer_name(
    supplier: str, description: str, expected: float
) -> None:
    assert similarity(supplier, description) == expected


@pytest.mark.parametrize(
    ("description", "name"),
    [
        ("CARD PAYMENT CITY PARKING", "CITY PARKING"),
        ("CUSTOMER RECEIPT HOLLIS AND SONS", "HOLLIS AND SONS"),
        ("TRF QUICKPRINT STUDIO QP-118", "QUICKPRINT STUDIO"),
        ("MONTHLY ACCOUNT FEE", None),
        ("OVERDRAFT INTEREST", None),
        ("TRF 1234", None),
    ],
)
def test_counterparty_name(description: str, name: str | None) -> None:
    assert counterparty_name(description) == name


def test_bank_charges() -> None:
    assert is_bank_charge("SERVICE CHARGE")
    assert not is_bank_charge("TRF NORTHWIND LATE FEE")
    assert not is_bank_charge("TRF NORTHWIND")
    assert not is_bank_charge("TRF NORTHWIND SUPPLIES SERVICE CHARGE")


@pytest.mark.parametrize(
    "description",
    [
        "INTEREST ON OVERDRAFT",
        "SMS ALERT FEE",
        "CHQ BOOK CHARGES",
        "TT CHARGES",
        "FOREIGN TRANSACTION FEE",
        "COMMISSION ON TT",
        "ACCOUNT KEEPING FEE",
        "INT CHG",
        "WISE FEE",
        "PAYPAL FEE",
        "LATE PAYMENT CHARGE",
        "INTERBANK GIRO CHARGES",
    ],
)
def test_more_bank_charges(description: str) -> None:
    assert is_bank_charge(description)
    assert counterparty_name(description) is None


@pytest.mark.parametrize(
    "description",
    [
        "DD KPMG FEE",
        "DD ACME FEE",
        "SO ACME SERVICE CHARGE",
        "DD LANDLORD SERVICE CHARGE",
        "POS ACME LATE FEE",
        "ACME COMMISSION",
        "CARD NORTHWIND ANNUAL FEE",
        "POS ACME INT",
        "KPMG FEE",
    ],
)
def test_a_fee_paid_to_somebody_is_no_bank_charge(description: str) -> None:
    assert not is_bank_charge(description)


@pytest.mark.parametrize("description", ["DUITNOW TRF FEE MAYBANK", "IBG CHARGES CIMB"])
def test_a_bank_may_be_named_beside_its_charge(description: str) -> None:
    assert is_bank_charge(description)


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("PAYPAL *NORTHWIND", True),
        ("Wise NORTHWIND", True),
        ("SQ *NORTHWIND", True),
        ("TRF ACME NORTHWIND", False),
    ],
)
def test_a_name_after_a_payment_service(text: str, found: bool) -> None:
    assert contains_name(text, "Northwind") is found


def test_twins_pair_the_shifted_days_of_equal_payments() -> None:
    """Statement on the 5th and 6th, listing a day earlier: each finds its own twin."""
    lines = [
        payment(1, 500, "TRF ACME", day="2026-01-05"),
        payment(2, 500, "TRF ACME", day="2026-01-06"),
        payment(11, 500, "TRF ACME", day="2026-01-04", source="TRANSACTION_LISTING"),
        payment(12, 500, "TRF ACME", day="2026-01-05", source="TRANSACTION_LISTING"),
    ]
    assert find_twins(lines) == {11: 1, 12: 2}


def test_twins_need_the_same_reference_when_both_have_one() -> None:
    lines = [
        payment(1, 500, "TRF ACME", "INV-1001"),
        payment(11, 500, "TRF ACME", "INV-1002", source="TRANSACTION_LISTING"),
    ]
    assert find_twins(lines) == {}
