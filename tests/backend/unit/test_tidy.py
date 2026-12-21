from typing import Any

import pytest

from app.pipelines.tidy import tidy_document, tidy_rows


@pytest.mark.parametrize(
    ("name", "given", "expected"),
    [
        ("total", 1080.0, "1080.00"),
        ("total", "USD 1,080.00", "1080.00"),
        ("total", "-5.00", "5.00"),
        ("total", "1.080,00", None),
        ("total", "one of 1.00 or 2.00", "one of 1.00 or 2.00"),  # The schema rejects it.
        ("total", "n/a", None),
        ("currency", "USD", "USD"),
        ("currency", "$", None),
        ("currency", "RM", "MYR"),
        ("currency", "dollars", None),
        ("invoice_date", "2026-01-08", "2026-01-08"),
        ("invoice_date", "08 Jan 2026", None),
        ("supplier_name", " null ", None),
    ],
)
def test_values(name: str, given: object, expected: str | None) -> None:
    data = {name: given, "evidence": {}}
    tidy_document(data)
    assert data[name] == expected


def test_a_printed_date_is_kept_for_the_checks() -> None:
    data: dict[str, Any] = {"invoice_date": "08 Jan 2026"}
    tidy_document(data)
    assert data == {"invoice_date": None, "invoice_date_raw": "08 Jan 2026"}


def test_nothing_is_added() -> None:
    """Otherwise a field the model forgot would pass the schema, and an unknown one fail it."""
    data: dict[str, Any] = {"line_items": [{"description": "x"}, "odd"]}
    tidy_document(data)
    assert data == {"line_items": [{"description": "x"}, "odd"]}


def test_rows() -> None:
    data: dict[str, Any] = {
        "transactions": [{"date": "", "debit": "5.00-", "balance": "(1,000.00)"}, "odd"]
    }
    tidy_rows(data)
    assert data["transactions"][0] == {"date": None, "debit": "5.00", "balance": "-1000.00"}
