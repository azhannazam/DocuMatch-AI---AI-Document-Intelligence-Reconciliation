"""Matching and validation stay fast on large batches. The limits are generous, for slow machines
and test runs in parallel; locally each plan takes about 0.4 to 0.9 s and validation about 0.3 s.
They count this process's CPU time, so other programs competing for the processor do not count.
"""

import random
import time
from datetime import date, timedelta

from engine_facts import invoice, payment

from app.engines.matching import plan_matches
from app.engines.types import EngineConfig, MatchingInput, MatchStatus, ValidationInput
from app.engines.validation import validate

WORDS = [
    "alpha",
    "beta",
    "gamma",
    "delta",
    "north",
    "south",
    "river",
    "stone",
    "bright",
    "oak",
    "field",
    "supplies",
    "services",
]


def test_200_invoices_and_2000_payments() -> None:
    rng = random.Random(7)  # noqa: S311 - the same batch every time
    suppliers = [" ".join(rng.sample(WORDS, 2)).title() + " Ltd" for _ in range(40)]
    invoices = tuple(
        invoice(key, f"INV-{rng.randint(1000, 99999)}", rng.randint(1_000, 500_000),
                supplier=rng.choice(suppliers), day=f"2026-01-{rng.randint(1, 28):02d}")
        for key in range(1, 201)
    )  # fmt: skip
    lines = []
    for key in range(1, 2001):
        chosen, kind = rng.choice(invoices), rng.random()
        description = (
            f"TRF {(chosen.supplier or '').upper()}"
            if kind < 0.6
            else f"POS {rng.choice(WORDS)} {key}"
        )
        lines.append(
            payment(
                1000 + key,
                chosen.total_minor or 1 if kind < 0.5 else rng.randint(100, 500_000),
                description,
                chosen.number if kind < 0.3 else None,
                day=f"2026-{rng.randint(1, 2):02d}-{rng.randint(1, 28):02d}",
            )
        )
    data = MatchingInput("USD", invoices, tuple(lines), ())
    started = time.process_time()
    plan = plan_matches(data, EngineConfig())
    assert time.process_time() - started < 10
    assert plan.proposals
    many = tuple(
        payment(10_000 + key, rng.randint(100, 500_000), f"TRF {rng.choice(WORDS).upper()} {key}")
        for key in range(5000)
    )
    names = {line.id: line.description[4:] for line in many}
    checks = ValidationInput("USD", None, "2026-01-31", (), invoices, many, (), (), {}, names, True)
    started = time.process_time()
    assert validate(checks, EngineConfig())
    assert time.process_time() - started < 3


def test_one_supplier_with_200_invoices_and_2000_unmatched_payments() -> None:
    """The search for one payment of several invoices runs for every payment of the supplier."""
    rng = random.Random(3)  # noqa: S311 - the same batch every time
    invoices = tuple(
        invoice(key, f"INV-{key:05d}", rng.randint(1_000, 900_000), day=day(rng.randint(0, 120)))
        for key in range(1, 201)
    )
    lines = tuple(
        payment(1000 + key, rng.randint(1_000, 900_000) * 7 + 3, day=day(rng.randint(0, 200)))
        for key in range(2000)
    )
    started = time.process_time()
    plan_matches(MatchingInput("USD", invoices, lines, ()), EngineConfig())
    assert time.process_time() - started < 6


def test_200_equal_invoices_and_5000_equal_payments() -> None:
    invoices = tuple(invoice(key, f"INV-{key:05d}") for key in range(1, 201))
    lines = tuple(payment(1000 + key) for key in range(5000))
    started = time.process_time()
    plan = plan_matches(MatchingInput("USD", invoices, lines, ()), EngineConfig())
    assert time.process_time() - started < 6
    assert all(p.status is MatchStatus.SUGGESTED for p in plan.proposals)


def day(offset: int) -> str:
    return (date(2026, 1, 1) + timedelta(days=offset)).isoformat()
