"""Stores a matching plan as the difference to what is stored: a group that comes out the same
keeps its row and id, the others are removed or created. Only APPROVED and REJECTED groups, what
people decided, are never touched.
"""

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.engines.types import MatchingPlan, MatchStatus, Proposal, ReceiptFact
from app.models import BankTransaction, MatchGroup, MatchGroupItem, MatchOrigin
from app.pipelines.normalise import party_name
from app.services import match_records
from app.services.audit import SYSTEM
from app.services.match_records import NewGroup, checks_json, gates_passed

SYSTEM_MADE = (MatchStatus.SUGGESTED, MatchStatus.AUTO_MATCHED)


@dataclass(frozen=True, slots=True)
class StoredPlan:
    kept: int
    created: int
    removed: int
    # New or changed suggestions that several candidates fit, by group id, for an explanation.
    to_explain: dict[int, Proposal]


@dataclass(frozen=True, slots=True)
class _Shape:
    """What makes two groups the same match."""

    status: str
    match_type: str
    invoices: tuple[tuple[int, int], ...]
    transactions: tuple[tuple[int, int], ...]
    receipts: tuple[int, ...]


def _shape_of_proposal(proposal: Proposal) -> _Shape:
    return _Shape(
        proposal.status.value,
        proposal.match_type.value,
        tuple(sorted(proposal.invoices.items())),
        tuple(sorted(proposal.transactions.items())),
        tuple(sorted(proposal.receipt_ids)),
    )


def _shape_of_group(group: MatchGroup, items: list[MatchGroupItem]) -> _Shape:
    return _Shape(
        group.status,
        group.match_type,
        tuple(sorted((i.invoice_id, i.allocated_minor) for i in items if i.invoice_id)),
        tuple(
            sorted(
                (i.bank_transaction_id, i.allocated_minor) for i in items if i.bank_transaction_id
            )
        ),
        tuple(sorted(i.receipt_id for i in items if i.receipt_id)),
    )


def store_plan(
    session: Session,
    batch_id: int,
    run_id: int,
    plan: MatchingPlan,
    receipts: Mapping[int, ReceiptFact],
) -> StoredPlan:
    existing = list(
        session.scalars(
            select(MatchGroup)
            .where(MatchGroup.batch_id == batch_id, MatchGroup.status.in_(SYSTEM_MADE))
            .order_by(MatchGroup.id)
        )
    )
    items = match_records.items_of(session, [group.id for group in existing])
    stored: dict[_Shape, MatchGroup] = {}
    duplicates: list[MatchGroup] = []
    for group in existing:
        shape = _shape_of_group(group, items.get(group.id, []))
        if shape in stored:
            duplicates.append(group)
        else:
            stored[shape] = group

    kept: dict[_Shape, MatchGroup] = {}
    new: list[tuple[Proposal, NewGroup]] = []
    to_explain: dict[int, Proposal] = {}
    for proposal in plan.proposals:
        shape = _shape_of_proposal(proposal)
        found = stored.get(shape)
        if found is not None and shape not in kept:
            kept[shape] = found
            _refresh(found, proposal)
            # A refresh clears the old explanation.
            if proposal.ambiguous and found.ai_rationale is None:
                to_explain[found.id] = proposal
            continue
        new.append(
            (
                proposal,
                NewGroup(
                    match_type=proposal.match_type,
                    origin=MatchOrigin.ENGINE,
                    status=proposal.status,
                    invoices=proposal.invoices,
                    transactions=proposal.transactions,
                    receipts={
                        number: receipts[number].amount_minor or 0
                        for number in proposal.receipt_ids
                    },
                    checks=proposal.checks,
                    score=proposal.score,
                    matching_run_id=run_id,
                ),
            )
        )

    kept_ids = {group.id for group in kept.values()}
    removed = [group for group in existing if group.id not in kept_ids]
    match_records.remove_groups(
        session, removed, SYSTEM, "Matching was run again and no longer proposes this match."
    )
    created = match_records.create_groups(session, batch_id, [item for _, item in new], SYSTEM)
    for (proposal, _), group in zip(new, created, strict=True):
        if proposal.ambiguous and proposal.status is MatchStatus.SUGGESTED:
            to_explain[group.id] = proposal
    _store_lines(session, batch_id, plan)
    return StoredPlan(len(kept), len(created), len(removed), to_explain)


def _refresh(group: MatchGroup, proposal: Proposal) -> bool:
    """Update what may change without making it another match. True if anything did."""
    checks = checks_json(proposal.checks)
    score_json = json.dumps(asdict(proposal.score))
    if group.rule_checks_json == checks and group.score_breakdown_json == score_json:
        return False
    group.rule_checks_json = checks
    group.score_breakdown_json = score_json
    group.score = proposal.score.total
    group.all_gates_passed = int(gates_passed(proposal.checks))
    # It explained other facts.
    group.ai_rationale = None
    return True


def _store_lines(session: Session, batch_id: int, plan: MatchingPlan) -> None:
    """Twins and the names found in descriptions, where they changed."""
    rows = session.execute(
        select(
            BankTransaction.id,
            BankTransaction.cross_source_twin_id,
            BankTransaction.counterparty_name,
        ).where(BankTransaction.batch_id == batch_id)
    ).tuples()
    changes: list[dict[str, Any]] = []
    for number, twin, name in rows:
        wanted_twin = plan.twins.get(number)
        wanted_name = plan.counterparties.get(number)
        if (twin, name) != (wanted_twin, wanted_name):
            changes.append(
                {
                    "id": number,
                    "cross_source_twin_id": wanted_twin,
                    "counterparty_name": wanted_name,
                    "counterparty_name_norm": party_name(wanted_name) if wanted_name else None,
                }
            )
    if changes:
        session.execute(update(BankTransaction), changes)
        for item in list(session.identity_map.values()):
            if isinstance(item, BankTransaction):
                session.expire(item)
