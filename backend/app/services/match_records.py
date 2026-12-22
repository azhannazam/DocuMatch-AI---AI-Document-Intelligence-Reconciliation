"""Creating and removing match groups, each with its audit entry in the caller's transaction."""

import json
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from sqlalchemy import Select, delete, insert, or_, select
from sqlalchemy.orm import Session

from app.engines.types import MatchStatus, MatchType, RuleCheck, ScoreBreakdown, pair_key
from app.models import BankTransaction, Invoice, MatchGroup, MatchGroupItem, MatchOrigin, Receipt
from app.repositories.audit import next_entity_id
from app.services import audit
from app.services.audit import Action, Actor, EntityType
from app.services.facts import ALLOCATING
from app.timeutil import utc_now

Ids = Collection[int] | Select[tuple[int]]


@dataclass(frozen=True, slots=True)
class NewGroup:
    match_type: MatchType
    origin: MatchOrigin
    status: MatchStatus
    invoices: Mapping[int, int]
    transactions: Mapping[int, int]
    # Receipt id to its amount.
    receipts: Mapping[int, int]
    checks: Sequence[RuleCheck]
    score: ScoreBreakdown | None
    matching_run_id: int | None = None
    decided_by: int | None = None
    decision_note: str | None = None

    @property
    def pair_key(self) -> str:
        return pair_key(self.invoices, self.transactions)


def gates_passed(checks: Iterable[RuleCheck]) -> bool:
    """True only when there are gates and every one of them passed."""
    gates = [check for check in checks if check.is_gate]
    return bool(gates) and all(check.passed for check in gates)


def checks_json(checks: Iterable[RuleCheck]) -> str:
    return json.dumps([asdict(check) for check in checks], ensure_ascii=False)


def read_checks(group: MatchGroup) -> list[RuleCheck]:
    return [
        RuleCheck(
            rule=str(item.get("rule", "")),
            passed=bool(item.get("passed")),
            detail=str(item.get("detail", "")),
            is_gate=bool(item.get("is_gate", True)),
        )
        for item in json.loads(group.rule_checks_json)
    ]


def read_score(group: MatchGroup) -> ScoreBreakdown | None:
    if not group.score_breakdown_json:
        return None
    return ScoreBreakdown(**json.loads(group.score_breakdown_json))


def create_groups(
    session: Session, batch_id: int, groups: Sequence[NewGroup], actor: Actor
) -> list[MatchGroup]:
    if not groups:
        return []
    now = utc_now()
    first = next_entity_id(session, MatchGroup, EntityType.MATCH)
    rows = []
    items: list[dict[str, Any]] = []
    for number, new in enumerate(groups, first):
        passed = gates_passed(new.checks)
        # Also refused by the database; failing here names the reason.
        if new.status is MatchStatus.AUTO_MATCHED and not passed:
            raise ValueError("An automatic match needs every gate to pass.")
        row = MatchGroup(
            id=number,
            batch_id=batch_id,
            matching_run_id=new.matching_run_id,
            match_type=new.match_type.value,
            origin=new.origin.value,
            status=new.status.value,
            score=new.score.total if new.score else None,
            score_breakdown_json=json.dumps(asdict(new.score)) if new.score else None,
            rule_checks_json=checks_json(new.checks),
            all_gates_passed=int(passed),
            pair_key=new.pair_key,
            decided_by=new.decided_by,
            decided_at=now if new.decided_by is not None else None,
            decision_note=new.decision_note,
            created_at=now,
        )
        rows.append(row)
        items += [
            {"match_group_id": number, "invoice_id": key, "allocated_minor": value}
            for key, value in new.invoices.items()
        ]
        items += [
            {"match_group_id": number, "bank_transaction_id": key, "allocated_minor": value}
            for key, value in new.transactions.items()
        ]
        items += [
            {"match_group_id": number, "receipt_id": key, "allocated_minor": value}
            for key, value in new.receipts.items()
        ]
    session.add_all(rows)
    session.flush()
    session.execute(insert(MatchGroupItem), items)
    snapshots = snapshot_groups(session, rows)
    audit.record_many(
        session,
        [
            audit.Entry(
                actor,
                Action.MATCH_CREATED,
                EntityType.MATCH,
                row.id,
                batch_id,
                after=snapshots[row.id],
            )
            for row in rows
        ],
    )
    return rows


def remove_groups(
    session: Session,
    groups: Sequence[MatchGroup],
    actor: Actor,
    reason: str,
    *,
    action: Action = Action.MATCH_REMOVED,
) -> None:
    """Delete groups. The audit entry keeps what they were."""
    if not groups:
        return
    snapshots = snapshot_groups(session, groups)
    audit.record_many(
        session,
        [
            audit.Entry(
                actor,
                action,
                EntityType.MATCH,
                group.id,
                group.batch_id,
                before=snapshots[group.id],
                metadata={"reason": reason},
            )
            for group in groups
        ],
    )
    ids = [group.id for group in groups]
    for start in range(0, len(ids), 500):
        session.execute(delete(MatchGroup).where(MatchGroup.id.in_(ids[start : start + 500])))
    for group in groups:
        session.expunge(group)


def items_of(session: Session, group_ids: Collection[int]) -> dict[int, list[MatchGroupItem]]:
    found: dict[int, list[MatchGroupItem]] = defaultdict(list)
    ids = list(group_ids)
    for start in range(0, len(ids), 500):
        query = (
            select(MatchGroupItem)
            .where(MatchGroupItem.match_group_id.in_(ids[start : start + 500]))
            .order_by(MatchGroupItem.id)
        )
        for item in session.scalars(query):
            found[item.match_group_id].append(item)
    return found


def snapshot_groups(session: Session, groups: Sequence[MatchGroup]) -> dict[int, dict[str, Any]]:
    """What the audit log keeps of a group, with enough of its members to recognise them."""
    items = items_of(session, [group.id for group in groups])
    invoice_ids = {i.invoice_id for found in items.values() for i in found if i.invoice_id}
    line_ids = {
        i.bank_transaction_id for found in items.values() for i in found if i.bank_transaction_id
    }
    numbers = _labels(session, select(Invoice.id, Invoice.invoice_number), Invoice.id, invoice_ids)
    lines = {
        number: (txn_date, amount)
        for number, txn_date, amount in _rows(
            session,
            select(BankTransaction.id, BankTransaction.txn_date, BankTransaction.amount_minor),
            BankTransaction.id,
            line_ids,
        )
    }
    result = {}
    for group in groups:
        members = items.get(group.id, [])
        result[group.id] = {
            "status": group.status,
            "match_type": group.match_type,
            "origin": group.origin,
            "score": group.score,
            "all_gates_passed": bool(group.all_gates_passed),
            "pair_key": group.pair_key,
            "decision_note": group.decision_note,
            "invoices": [
                {
                    "id": item.invoice_id,
                    "invoice_number": numbers.get(item.invoice_id),
                    "allocated_minor": item.allocated_minor,
                }
                for item in members
                if item.invoice_id is not None
            ],
            "transactions": [
                {
                    "id": item.bank_transaction_id,
                    "txn_date": lines.get(item.bank_transaction_id, (None, None))[0],
                    "amount_minor": lines.get(item.bank_transaction_id, (None, None))[1],
                    "allocated_minor": item.allocated_minor,
                }
                for item in members
                if item.bank_transaction_id is not None
            ],
            "receipts": [item.receipt_id for item in members if item.receipt_id is not None],
        }
    return result


def _rows(session: Session, query: Select[Any], key: Any, ids: Collection[int]) -> list[Any]:
    wanted = list(ids)
    found = []
    for start in range(0, len(wanted), 500):
        found += list(session.execute(query.where(key.in_(wanted[start : start + 500]))))
    return found


def _labels(session: Session, query: Select[Any], key: Any, ids: Collection[int]) -> dict[int, Any]:
    return dict(_rows(session, query, key, ids))


# --- Finding groups ---


def groups_with_records(
    session: Session,
    batch_id: int,
    statuses: Collection[MatchStatus],
    *,
    invoices: Ids = (),
    receipts: Ids = (),
    transactions: Ids = (),
) -> list[MatchGroup]:
    """Groups with these statuses that hold any of the given records."""
    conditions = []
    for column, ids in (
        (MatchGroupItem.invoice_id, invoices),
        (MatchGroupItem.receipt_id, receipts),
        (MatchGroupItem.bank_transaction_id, transactions),
    ):
        if isinstance(ids, Select) or ids:
            conditions.append(column.in_(ids))
    if not conditions:
        return []
    members = select(MatchGroupItem.match_group_id).where(or_(*conditions))
    query = (
        select(MatchGroup)
        .where(
            MatchGroup.batch_id == batch_id,
            MatchGroup.status.in_(statuses),
            MatchGroup.id.in_(members),
        )
        .order_by(MatchGroup.id)
    )
    return list(session.scalars(query))


def records_of_documents(document_ids: Collection[int]) -> dict[str, Select[tuple[int]]]:
    """Subqueries for the records of documents, for ``groups_with_records``."""
    return {
        "invoices": select(Invoice.id).where(Invoice.document_id.in_(document_ids)),
        "receipts": select(Receipt.id).where(Receipt.document_id.in_(document_ids)),
        "transactions": select(BankTransaction.id).where(
            BankTransaction.document_id.in_(document_ids)
        ),
    }


def has_approved_records(session: Session, batch_id: int, document_ids: Collection[int]) -> bool:
    found = groups_with_records(
        session, batch_id, [MatchStatus.APPROVED], **records_of_documents(document_ids)
    )
    return bool(found)


# --- What is left to allocate ---


def allocated(
    session: Session, batch_id: int, *, exclude: Collection[int] = ()
) -> tuple[dict[int, int], dict[int, int], set[int]]:
    """Allocations of automatic and approved groups: by invoice, by transaction, and the receipts
    they hold.
    """
    query = (
        select(MatchGroupItem)
        .join(MatchGroup, MatchGroup.id == MatchGroupItem.match_group_id)
        .where(MatchGroup.batch_id == batch_id, MatchGroup.status.in_(ALLOCATING))
    )
    if exclude:
        query = query.where(MatchGroup.id.not_in(exclude))
    invoices: dict[int, int] = defaultdict(int)
    transactions: dict[int, int] = defaultdict(int)
    receipts: set[int] = set()
    for item in session.scalars(query):
        if item.invoice_id is not None:
            invoices[item.invoice_id] += item.allocated_minor
        elif item.bank_transaction_id is not None:
            transactions[item.bank_transaction_id] += item.allocated_minor
        elif item.receipt_id is not None:
            receipts.add(item.receipt_id)
    return invoices, transactions, receipts


def remove_unfitting_suggestions(session: Session, batch_id: int, actor: Actor) -> None:
    """Suggestions that ask for more than is left, or for a receipt that is taken, are removed."""
    session.flush()
    invoices_taken, transactions_taken, receipts_taken = allocated(session, batch_id)
    suggestions = list(
        session.scalars(
            select(MatchGroup).where(
                MatchGroup.batch_id == batch_id, MatchGroup.status == MatchStatus.SUGGESTED
            )
        )
    )
    if not suggestions:
        return
    totals = dict(
        session.execute(select(Invoice.id, Invoice.total_minor).where(Invoice.batch_id == batch_id))
        .tuples()
        .all()
    )
    amounts = dict(
        session.execute(
            select(BankTransaction.id, BankTransaction.amount_minor).where(
                BankTransaction.batch_id == batch_id
            )
        )
        .tuples()
        .all()
    )
    items = items_of(session, [group.id for group in suggestions])
    unfitting = []
    for group in suggestions:
        for item in items.get(group.id, []):
            if item.invoice_id is not None:
                total = totals.get(item.invoice_id)
                left = None if total is None else total - invoices_taken.get(item.invoice_id, 0)
                too_much = left is not None and item.allocated_minor > left
            elif item.bank_transaction_id is not None:
                amount = amounts.get(item.bank_transaction_id, 0)
                left = amount - transactions_taken.get(item.bank_transaction_id, 0)
                too_much = item.allocated_minor > left
            else:
                too_much = item.receipt_id in receipts_taken
            if too_much:
                unfitting.append(group)
                break
    remove_groups(session, unfitting, actor, "Another match now takes what it needed.")
