"""What reviewers do with matches: list, look at candidates, match by hand, approve, reject and
unmatch. Every decision derives the statuses again and runs the validation rules in its own
transaction.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy import Select, exists, func, or_, select
from sqlalchemy.orm import Session

from app.db import Database
from app.engines import matching as engine
from app.engines.types import MatchingInput, MatchStatus, MatchType, RuleCheck, pair_key
from app.errors import ApiError, ErrorCode, ErrorDetail, not_found
from app.models import (
    BankTransaction,
    Batch,
    Invoice,
    MatchGroup,
    MatchGroupItem,
    MatchOrigin,
)
from app.repositories.paging import PageRequest, fetch_page
from app.schemas.common import Page
from app.schemas.matching import CandidateOut, ManualMatch, MatchDetail, MatchOut
from app.services import audit, facts, findings, match_records, statuses
from app.services import settings as settings_service
from app.services.audit import Action, Actor, EntityType
from app.services.batches import get_or_404 as get_batch
from app.services.batches import require_not_closed
from app.services.events import Change, EventHub
from app.services.findings import Justification
from app.services.match_records import NewGroup, gates_passed, read_checks
from app.services.match_views import candidate_outs, match_outs
from app.timeutil import utc_now

MAX_CANDIDATES = 50
_DECIDABLE = (MatchStatus.SUGGESTED, MatchStatus.AUTO_MATCHED)


@dataclass(frozen=True, slots=True)
class MatchFilter:
    """Amounts in minor units and dates of the payments, all inclusive."""

    statuses: Collection[MatchStatus] = ()
    search: str = ""
    amount_min: int | None = None
    amount_max: int | None = None
    date_from: str | None = None
    date_to: str | None = None
    score_min: float | None = None
    score_max: float | None = None


class MatchService:
    def __init__(self, db: Database, events: EventHub) -> None:
        self._db = db
        self._events = events

    # --- Reading ---

    def list_matches(
        self, batch_id: int, paging: PageRequest, wanted: MatchFilter
    ) -> Page[MatchOut]:
        with self._db.read() as session:
            get_batch(session, batch_id)
            groups, total = fetch_page(session, _match_query(batch_id, wanted), paging)
            items = match_outs(session, groups)
        return Page(items=items, page=paging.page, page_size=paging.page_size, total=total)

    def get_match(self, match_id: int) -> MatchDetail:
        with self._db.read() as session:
            group = _get_or_404(session, match_id)
            out = match_outs(session, [group])[0]
            candidates: list[CandidateOut] = []
            if out.invoices:
                batch = session.get_one(Batch, group.batch_id)
                candidates = _candidates(session, batch, out.invoices[0].id, exclude=[group.id])
        return MatchDetail(**dict(out), candidates=candidates)

    def candidates(self, batch_id: int, invoice_id: int) -> list[CandidateOut]:
        with self._db.read() as session:
            batch = get_batch(session, batch_id)
            invoice = session.get(Invoice, invoice_id)
            if invoice is None or invoice.batch_id != batch_id:
                raise not_found("Invoice")
            return _candidates(session, batch, invoice_id)

    # --- Deciding ---

    def create(self, actor: Actor, batch_id: int, request: ManualMatch) -> MatchOut:
        with self._db.write() as session:
            batch = get_batch(session, batch_id)
            require_not_closed(batch)
            selection = _Selection.load(session, batch, request)
            checks, score = engine.check_selection(
                selection.data,
                settings_service.engine_config(settings_service.load(session)),
                selection.invoice_ids,
                selection.line_ids,
                selection.receipt_ids,
            )
            note = request.justification
            _require_justification(checks, note)
            same = _groups_with_key(session, batch_id, selection.pair_key)
            if any(group.status in _COUNTED for group in same):
                raise ApiError(
                    ErrorCode.INVALID_STATE_TRANSITION,
                    "These records are already matched together. To change the amounts, unmatch "
                    "that match first and match them again.",
                )
            superseded = [
                group
                for group in same
                if group.status in (MatchStatus.REJECTED, MatchStatus.SUGGESTED)
            ]
            match_records.remove_groups(
                session, superseded, actor, "A reviewer matched these records by hand."
            )
            group = match_records.create_groups(
                session,
                batch_id,
                [
                    NewGroup(
                        match_type=selection.match_type,
                        origin=MatchOrigin.MANUAL,
                        status=MatchStatus.APPROVED,
                        invoices=selection.invoices,
                        transactions=selection.lines,
                        receipts=selection.receipts,
                        checks=checks,
                        score=score,
                        decided_by=actor.user_id,
                        decision_note=note,
                    )
                ],
                actor,
            )[0]
            self._after_decision(session, batch, actor, group, note)
            return match_outs(session, [group])[0]

    def approve(self, actor: Actor, match_id: int, note: str | None) -> MatchOut:
        with self._db.write() as session:
            group, batch = self._decidable(session, match_id)
            if MatchStatus(group.status) not in _DECIDABLE:
                raise ApiError(
                    ErrorCode.INVALID_STATE_TRANSITION,
                    "Only a suggested or automatic match can be approved.",
                )
            _require_justification(read_checks(group), note)
            _require_room(session, group)
            before = match_records.snapshot_groups(session, [group])[group.id]
            group.status = MatchStatus.APPROVED.value
            group.decided_by = actor.user_id
            group.decided_at = utc_now()
            group.decision_note = note
            session.flush()
            _audit(session, actor, Action.MATCH_APPROVED, group, before)
            self._after_decision(session, batch, actor, group, note)
            return match_outs(session, [group])[0]

    def reject(self, actor: Actor, match_id: int, note: str) -> MatchOut:
        with self._db.write() as session:
            group, batch = self._decidable(session, match_id)
            if MatchStatus(group.status) not in _DECIDABLE:
                raise ApiError(
                    ErrorCode.INVALID_STATE_TRANSITION,
                    "Only a suggested or automatic match can be rejected. To undo an approved "
                    "match, unmatch it.",
                )
            self._reject(session, actor, group, note)
            self._after_decision(session, batch, actor, None, None)
            return match_outs(session, [group])[0]

    def unmatch(self, actor: Actor, match_id: int, seen: MatchStatus) -> None:
        with self._db.write() as session:
            group, batch = self._decidable(session, match_id)
            status = MatchStatus(group.status)
            if status is not seen:
                raise ApiError(
                    ErrorCode.INVALID_STATE_TRANSITION,
                    "Someone changed this match meanwhile. Nothing was done; check it again.",
                )
            if status is MatchStatus.SUGGESTED:
                raise ApiError(
                    ErrorCode.INVALID_STATE_TRANSITION,
                    "A suggestion is not a match yet. Reject it instead.",
                )
            if status is MatchStatus.AUTO_MATCHED:
                self._reject(session, actor, group, None)
            else:
                if status is MatchStatus.APPROVED:
                    findings.resolve_for_group(
                        session, group, actor, "The match was undone by a reviewer."
                    )
                reason = (
                    "A reviewer undid the match."
                    if status is MatchStatus.APPROVED
                    else "A reviewer took the rejection back."
                )
                match_records.remove_groups(session, [group], actor, reason)
            self._after_decision(session, batch, actor, None, None)

    # --- Helpers ---

    def _decidable(self, session: Session, match_id: int) -> tuple[MatchGroup, Batch]:
        group = _get_or_404(session, match_id)
        batch = session.get_one(Batch, group.batch_id)
        require_not_closed(batch)
        return group, batch

    def _reject(self, session: Session, actor: Actor, group: MatchGroup, note: str | None) -> None:
        before = match_records.snapshot_groups(session, [group])[group.id]
        group.status = MatchStatus.REJECTED.value
        group.decided_by = actor.user_id
        group.decided_at = utc_now()
        group.decision_note = note
        session.flush()
        _audit(session, actor, Action.MATCH_REJECTED, group, before)

    def _after_decision(
        self,
        session: Session,
        batch: Batch,
        actor: Actor,
        approved: MatchGroup | None,
        note: str | None,
    ) -> None:
        """Remove suggestions that no longer fit, derive the statuses and validate."""
        match_records.remove_unfitting_suggestions(session, batch.id, actor)
        statuses.recompute_statuses(session, batch.id, settings_service.load(session))
        justified: dict[int, Justification] = {}
        if (
            approved is not None
            and note
            and not approved.all_gates_passed
            and actor.user_id is not None
        ):
            justified[approved.id] = Justification(actor.user_id, note, applies_to_open=True)
        findings.validate_batch(session, batch, justified=justified)
        self._events.announce(session, Change(batch.id))


# --- Manual matches ---


@dataclass(frozen=True, slots=True)
class _Selection:
    """The records of a manual match, checked, with what is allocated to each."""

    data: MatchingInput
    invoices: Mapping[int, int]
    lines: Mapping[int, int]
    receipts: Mapping[int, int]
    match_type: MatchType

    @property
    def invoice_ids(self) -> list[int]:
        return sorted(self.invoices)

    @property
    def line_ids(self) -> list[int]:
        return sorted(self.lines)

    @property
    def receipt_ids(self) -> list[int]:
        return sorted(self.receipts)

    @property
    def pair_key(self) -> str:
        return pair_key(self.invoices, self.lines)

    @classmethod
    def load(cls, session: Session, batch: Batch, request: ManualMatch) -> "_Selection":
        invoice_ids = sorted(set(request.invoice_ids))
        line_ids = sorted(set(request.bank_transaction_ids))
        receipt_ids = sorted(set(request.receipt_ids))
        if len(invoice_ids) > 1 and len(line_ids) > 1:
            raise _bad(
                "invoice_ids",
                "Match one payment with several invoices or several payments with one invoice, "
                "not several of both.",
            )
        invoices = facts.invoice_facts(session, batch, invoice_ids)
        lines = facts.transaction_facts(session, batch.id, line_ids)
        receipts = facts.receipt_facts(session, batch, receipt_ids)
        _require_all(
            "invoice_ids", invoice_ids, [item.id for item in invoices], "invoice", "invoices"
        )
        _require_all(
            "bank_transaction_ids",
            line_ids,
            [item.id for item in lines],
            "transaction",
            "transactions",
        )
        _require_all(
            "receipt_ids", receipt_ids, [item.id for item in receipts], "receipt", "receipts"
        )
        for line in lines:
            if line.direction != "DEBIT":
                raise _bad("bank_transaction_ids", "Only payments out (debits) can pay invoices.")
        twins = facts.twins(session, batch.id)
        if any(line.id in twins for line in lines):
            raise _bad(
                "bank_transaction_ids",
                "This line is the same payment as a line of the other source. Match that line "
                "instead.",
            )
        currencies = (
            {item.currency for item in invoices}
            | {item.currency for item in lines}
            | {item.currency for item in receipts}
        )
        if len(currencies) > 1:
            raise _bad(
                "bank_transaction_ids",
                "All records of a match must be in one currency; amounts are never converted.",
            )
        if any(item.total_minor is None for item in invoices):
            raise _bad(
                "invoice_ids", "An invoice has no total. Enter the total on its document first."
            )

        invoices_taken, lines_taken, receipts_taken = match_records.allocated(session, batch.id)
        if any(item.id in receipts_taken for item in receipts):
            raise ApiError(
                ErrorCode.OVER_ALLOCATION,
                "A receipt is already part of another match. Unmatch it there first.",
            )
        owed = {
            item.id: (item.total_minor or 0) - invoices_taken.get(item.id, 0) for item in invoices
        }
        left = {item.id: item.amount_minor - lines_taken.get(item.id, 0) for item in lines}
        if request.allocations is None:
            invoice_amounts, line_amounts = _allocate(owed, left)
        else:
            invoice_amounts, line_amounts = _given(request, owed, left)

        allocating = facts.group_facts(session, batch.id, facts.ALLOCATING)
        data = MatchingInput(
            currency=batch.currency,
            invoices=invoices,
            transactions=lines,
            receipts=receipts,
            approved=allocating,
        )
        if len(invoice_ids) == 1 and len(line_ids) == 1:
            match_type = MatchType.ONE_TO_ONE
        elif len(invoice_ids) == 1:
            match_type = MatchType.MANY_TO_ONE
        else:
            match_type = MatchType.ONE_TO_MANY
        return cls(
            data=data,
            invoices=invoice_amounts,
            lines=line_amounts,
            receipts={item.id: item.amount_minor or 0 for item in receipts},
            match_type=match_type,
        )


def _allocate(
    owed: Mapping[int, int], left: Mapping[int, int]
) -> tuple[dict[int, int], dict[int, int]]:
    """As much as possible: what the payments have left, up to what the invoices still owe."""
    if any(amount <= 0 for amount in owed.values()):
        raise ApiError(
            ErrorCode.OVER_ALLOCATION, "An invoice is already fully paid by other matches."
        )
    if any(amount <= 0 for amount in left.values()):
        raise ApiError(
            ErrorCode.OVER_ALLOCATION, "A payment is already fully used by other matches."
        )
    invoices = dict(owed)
    lines = dict(left)
    if len(owed) == 1:
        # Several payments for one invoice: in order, until it is paid.
        due = next(iter(owed.values()))
        for key in sorted(lines):
            lines[key] = min(lines[key], due)
            due -= lines[key]
        lines = {key: amount for key, amount in lines.items() if amount > 0}
        invoices = {key: sum(lines.values()) for key in owed}
    else:
        # One payment for several invoices: in order, until it is used up.
        available = next(iter(left.values()))
        for key in sorted(invoices):
            invoices[key] = min(invoices[key], available)
            available -= invoices[key]
        invoices = {key: amount for key, amount in invoices.items() if amount > 0}
        lines = {key: sum(invoices.values()) for key in left}
    if set(invoices) != set(owed) or set(lines) != set(left):
        raise ApiError(
            ErrorCode.OVER_ALLOCATION,
            "Not every record of the selection gets an amount: the others already cover it. "
            "Leave out what is not needed.",
        )
    return invoices, lines


_COUNTED = (MatchStatus.APPROVED, MatchStatus.AUTO_MATCHED)


def _given(
    request: ManualMatch, owed: Mapping[int, int], left: Mapping[int, int]
) -> tuple[dict[int, int], dict[int, int]]:
    invoices: dict[int, int] = dict.fromkeys(owed, 0)
    lines: dict[int, int] = dict.fromkeys(left, 0)
    pairs: set[tuple[int, int]] = set()
    for allocation in request.allocations or ():
        if allocation.invoice_id not in owed or allocation.bank_transaction_id not in left:
            raise _bad("allocations", "An allocation names a record that is not selected.")
        pair = (allocation.invoice_id, allocation.bank_transaction_id)
        if pair in pairs:
            raise _bad("allocations", "Give each invoice and payment pair one amount only.")
        pairs.add(pair)
        invoices[allocation.invoice_id] += allocation.amount_minor
        lines[allocation.bank_transaction_id] += allocation.amount_minor
    if any(amount == 0 for amount in [*invoices.values(), *lines.values()]):
        raise _bad("allocations", "Give every selected invoice and payment an amount.")
    if any(invoices[key] > owed[key] for key in invoices):
        raise ApiError(
            ErrorCode.OVER_ALLOCATION,
            "This is more than the invoice still owes. Lower the amount.",
        )
    if any(lines[key] > left[key] for key in lines):
        raise ApiError(
            ErrorCode.OVER_ALLOCATION,
            "This is more than is left of the payment. Lower the amount.",
        )
    return invoices, lines


def _require_all(
    field: str, wanted: Sequence[int], found: Sequence[int], one: str, several: str
) -> None:
    if set(wanted) != set(found):
        raise _bad(
            field,
            f"Every {one} must belong to this batch and have its data read. Check the "
            f"selected {several}.",
        )


def _bad(field: str, issue: str) -> ApiError:
    return ApiError(ErrorCode.VALIDATION_ERROR, issue, [ErrorDetail(field, issue)])


# --- Checks ---


def _require_justification(checks: Sequence[RuleCheck], note: str | None) -> None:
    if gates_passed(checks) or note:
        return
    failed = [check for check in checks if check.is_gate and not check.passed]
    raise ApiError(
        ErrorCode.RULE_VIOLATION_REQUIRES_JUSTIFICATION,
        "This match breaks a matching rule. Write a justification to approve it anyway.",
        [ErrorDetail(check.rule, check.detail) for check in failed]
        or [ErrorDetail("rule_checks", "No rules were checked for this match.")],
    )


def _require_room(session: Session, group: MatchGroup) -> None:
    """The group must not allocate more than the others leave."""
    invoices_taken, lines_taken, receipts_taken = match_records.allocated(
        session, group.batch_id, exclude=[group.id]
    )
    items = match_records.items_of(session, [group.id]).get(group.id, [])
    invoice_ids = [item.invoice_id for item in items if item.invoice_id is not None]
    line_ids = [item.bank_transaction_id for item in items if item.bank_transaction_id]
    totals = dict(
        session.execute(select(Invoice.id, Invoice.total_minor).where(Invoice.id.in_(invoice_ids)))
        .tuples()
        .all()
    )
    amounts = dict(
        session.execute(
            select(BankTransaction.id, BankTransaction.amount_minor).where(
                BankTransaction.id.in_(line_ids)
            )
        )
        .tuples()
        .all()
    )
    for item in items:
        if item.invoice_id is not None:
            total = totals.get(item.invoice_id)
            if (
                total is not None
                and invoices_taken.get(item.invoice_id, 0) + item.allocated_minor > total
            ):
                raise ApiError(
                    ErrorCode.OVER_ALLOCATION,
                    "Another match already pays this invoice. Unmatch that one first.",
                )
        elif item.bank_transaction_id is not None:
            amount = amounts.get(item.bank_transaction_id, 0)
            if lines_taken.get(item.bank_transaction_id, 0) + item.allocated_minor > amount:
                raise ApiError(
                    ErrorCode.OVER_ALLOCATION,
                    "Another match already uses this payment. Unmatch that one first.",
                )
        elif item.receipt_id in receipts_taken:
            raise ApiError(
                ErrorCode.OVER_ALLOCATION,
                "Another match already holds this receipt. Unmatch that one first.",
            )


# --- Queries ---


def _get_or_404(session: Session, match_id: int) -> MatchGroup:
    group = session.get(MatchGroup, match_id)
    if group is None:
        raise not_found("Match")
    return group


def _groups_with_key(session: Session, batch_id: int, key: str) -> list[MatchGroup]:
    query = select(MatchGroup).where(MatchGroup.batch_id == batch_id, MatchGroup.pair_key == key)
    return list(session.scalars(query))


def _candidates(
    session: Session, batch: Batch, invoice_id: int, *, exclude: Collection[int] = ()
) -> list[CandidateOut]:
    records = facts.load_records(session, batch)
    if not any(invoice.id == invoice_id for invoice in records.invoices):
        return []  # Its document has no data at the moment.
    allocating = facts.group_facts(session, batch.id, facts.ALLOCATING, exclude=exclude)
    rejected = facts.rejected_keys(session, batch.id)
    config = settings_service.engine_config(settings_service.load(session))
    ranked = engine.rank_candidates(
        records.matching_input(allocating, rejected), config, invoice_id
    )[:MAX_CANDIDATES]
    used: dict[int, int] = {}
    for group in allocating:
        for key, amount in group.transactions.items():
            used[key] = used.get(key, 0) + amount
    amounts = {line.id: line.amount_minor for line in records.transactions}
    left = {key: amount - used.get(key, 0) for key, amount in amounts.items()}
    return candidate_outs(session, ranked, left, rejected)


def _match_query(batch_id: int, wanted: MatchFilter) -> Select[tuple[MatchGroup]]:
    payments = (
        select(
            MatchGroupItem.match_group_id.label("group_id"),
            func.max(BankTransaction.txn_date).label("paid_on"),
            func.sum(BankTransaction.amount_minor).label("paid"),
        )
        .join(BankTransaction, BankTransaction.id == MatchGroupItem.bank_transaction_id)
        .group_by(MatchGroupItem.match_group_id)
        .subquery()
    )
    query = (
        select(MatchGroup)
        .outerjoin(payments, payments.c.group_id == MatchGroup.id)
        .where(MatchGroup.batch_id == batch_id)
    )
    if wanted.statuses:
        query = query.where(MatchGroup.status.in_(wanted.statuses))
    if wanted.search:
        text = wanted.search
        by_invoice = (
            select(MatchGroupItem.id)
            .join(Invoice, Invoice.id == MatchGroupItem.invoice_id)
            .where(
                MatchGroupItem.match_group_id == MatchGroup.id,
                or_(
                    Invoice.invoice_number.icontains(text, autoescape=True),
                    Invoice.supplier_name.icontains(text, autoescape=True),
                ),
            )
        )
        by_line = (
            select(MatchGroupItem.id)
            .join(BankTransaction, BankTransaction.id == MatchGroupItem.bank_transaction_id)
            .where(
                MatchGroupItem.match_group_id == MatchGroup.id,
                or_(
                    BankTransaction.description.icontains(text, autoescape=True),
                    BankTransaction.reference.icontains(text, autoescape=True),
                ),
            )
        )
        query = query.where(or_(exists(by_invoice), exists(by_line)))
    if wanted.amount_min is not None:
        query = query.where(payments.c.paid >= wanted.amount_min)
    if wanted.amount_max is not None:
        query = query.where(payments.c.paid <= wanted.amount_max)
    if wanted.date_from is not None:
        query = query.where(payments.c.paid_on >= wanted.date_from)
    if wanted.date_to is not None:
        query = query.where(payments.c.paid_on <= wanted.date_to)
    if wanted.score_min is not None:
        query = query.where(MatchGroup.score >= wanted.score_min)
    if wanted.score_max is not None:
        query = query.where(MatchGroup.score <= wanted.score_max)
    if set(wanted.statuses) == {MatchStatus.SUGGESTED}:
        # The doubtful ones first.
        return query.order_by(MatchGroup.score.asc().nulls_first(), MatchGroup.id)
    return query.order_by(payments.c.paid_on.desc().nulls_last(), MatchGroup.id.desc())


def _audit(
    session: Session, actor: Actor, action: Action, group: MatchGroup, before: dict[str, object]
) -> None:
    after = match_records.snapshot_groups(session, [group])[group.id]
    audit.record(
        session,
        actor,
        action,
        EntityType.MATCH,
        group.id,
        batch_id=group.batch_id,
        before=before,
        after=after,
    )
