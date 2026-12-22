"""Properties that must hold for every input: never over-allocate (business rule 3), and the
same result whatever the order of the facts.
"""

from collections import defaultdict
from dataclasses import replace

from engine_facts import invoice, payment
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.engines.matching import plan_matches
from app.engines.types import (
    AiHint,
    EngineConfig,
    GroupFact,
    MatchingInput,
    MatchingPlan,
    MatchStatus,
    MatchType,
    pair_key,
)

NUMBERS = ["INV-1001", "INV-1002", "INV-10021", "1001", "K-7", None]
SUPPLIERS = [
    "Northwind Supplies Ltd.",
    "Northwind Ltd",
    "Brightwater Cleaning Services",
    "Acme",
    None,
]
WORDS = ["TRF", "NORTHWIND", "SUPPLIES", "BRIGHTWATER", "SERVICES", "ACME", "INV", "INV-1001",
         "INV-1002", "1001", "K-7", "FEE", "INV-10021"]  # fmt: skip
AMOUNTS = [0, 1, 500, 999, 1_000, 1_500, 2_000, 2_500, 3_000]
DAYS = ["2026-01-01", "2026-01-05", "2026-01-20", "2026-03-31", "2026-04-10"]


@st.composite
def worlds(draw: st.DrawFn) -> tuple[MatchingInput, EngineConfig]:
    invoices = tuple(
        invoice(
            key,
            draw(st.sampled_from(NUMBERS)),
            draw(st.sampled_from([*AMOUNTS, None])),
            supplier=draw(st.sampled_from(SUPPLIERS)),
            day=draw(st.sampled_from([*DAYS, None])),
            currency=draw(st.sampled_from(["USD", "USD", "USD", "EUR"])),
            checked=draw(st.booleans()),
        )
        for key in range(1, draw(st.integers(0, 6)) + 1)
    )
    lines = tuple(
        payment(
            key,
            draw(st.sampled_from(AMOUNTS[1:])),
            " ".join(draw(st.lists(st.sampled_from(WORDS), max_size=4))),
            draw(st.sampled_from([*NUMBERS, "INV 1001"])),
            day=draw(st.sampled_from(DAYS)),
            source=draw(st.sampled_from(["BANK_STATEMENT", "TRANSACTION_LISTING"])),
            direction=draw(st.sampled_from(["DEBIT", "DEBIT", "CREDIT"])),
            currency=draw(st.sampled_from(["USD", "USD", "EUR"])),
            checked=draw(st.booleans()),
            hint=draw(st.sampled_from([None, AiHint("Acme", ("INV-1002",))])),
        )
        for key in range(100, 100 + draw(st.integers(0, 7)))
    )
    groups = []
    used_invoice: dict[int, int] = defaultdict(int)
    used_line: dict[int, int] = defaultdict(int)
    for index in range(draw(st.integers(0, 2))):
        if not invoices or not lines:
            break
        chosen = draw(st.sampled_from(invoices))
        line = draw(st.sampled_from(lines))
        room = min(
            (chosen.total_minor or 0) - used_invoice[chosen.id],
            line.amount_minor - used_line[line.id],
        )
        if room <= 0:
            continue
        amount = draw(st.integers(1, room))
        used_invoice[chosen.id] += amount
        used_line[line.id] += amount
        allocation = ({chosen.id: amount}, {line.id: amount})
        groups.append(
            GroupFact(index + 1, MatchStatus.APPROVED, pair_key(*allocation), *allocation)
        )
    rejected = frozenset(
        pair_key({chosen.id: 0}, {line.id: 0})
        for chosen in invoices
        for line in lines
        if draw(st.integers(0, 9)) == 0
    )
    config = EngineConfig(
        amount_tolerance_minor=draw(st.sampled_from([0, 1, 500])),
        payment_window_days_before=draw(st.sampled_from([0, 10])),
        auto_match_min_score=draw(st.sampled_from([85.0, 50.0])),
        auto_match_min_margin=draw(st.sampled_from([10.0, 0.0])),
        supplier_similarity_min=draw(st.sampled_from([85.0, 0.0])),
    )
    return MatchingInput("USD", invoices, lines, (), tuple(groups), rejected), config


def _assert_sound(data: MatchingInput, result: MatchingPlan) -> None:
    invoices = {item.id: item for item in data.invoices}
    lines = {item.id: item for item in data.transactions}
    invoice_total: dict[int, int] = defaultdict(int)
    line_total: dict[int, int] = defaultdict(int)
    for group in data.approved:
        for key, minor in group.invoices.items():
            invoice_total[key] += minor
        for key, minor in group.transactions.items():
            line_total[key] += minor
    for proposal in result.proposals:
        assert proposal.pair_key not in data.rejected
        assert sum(proposal.invoices.values()) == sum(proposal.transactions.values())
        assert all(
            minor > 0 for minor in [*proposal.invoices.values(), *proposal.transactions.values()]
        )
        for key, minor in proposal.invoices.items():
            invoice_total[key] += minor
            assert invoices[key].currency == data.currency
        for key, minor in proposal.transactions.items():
            line_total[key] += minor
            line = lines[key]
            assert line.direction == "DEBIT"
            assert line.currency == data.currency
            assert key not in result.twins
            for invoice_id in proposal.invoices:
                assert pair_key({invoice_id: 0}, {key: 0}) not in data.rejected
        if proposal.status is MatchStatus.AUTO_MATCHED:
            assert proposal.match_type is MatchType.ONE_TO_ONE
            assert proposal.all_gates_passed
            assert all(item.passed for item in proposal.checks)
            assert all(invoices[key].is_checked for key in proposal.invoices)
            assert all(lines[key].is_checked for key in proposal.transactions)
    # Business rule 3: never more than an invoice or a payment.
    for key, minor in invoice_total.items():
        total = invoices[key].total_minor
        assert total is not None
        assert minor <= total
    for key, minor in line_total.items():
        assert minor <= lines[key].amount_minor


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(worlds(), st.randoms(use_true_random=False))
def test_never_over_allocated_and_independent_of_order(
    world: tuple[MatchingInput, EngineConfig], random: object
) -> None:
    data, config = world
    result = plan_matches(data, config)
    _assert_sound(data, result)
    shuffled = replace(
        data,
        invoices=tuple(random.sample(data.invoices, len(data.invoices))),  # type: ignore[attr-defined]
        transactions=tuple(random.sample(data.transactions, len(data.transactions))),  # type: ignore[attr-defined]
    )
    assert plan_matches(shuffled, config) == result
