"""How matches and candidates look in API responses, built in bulk."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict

from sqlalchemy.orm import Session

from app.engines.types import Candidate, MatchStatus, MatchType, ScoreBreakdown, pair_key
from app.models import MatchGroup, MatchOrigin
from app.pipelines.normalise import minor_to_text
from app.schemas.matching import (
    CandidateOut,
    MatchInvoice,
    MatchOut,
    MatchTransaction,
    RuleCheckOut,
    ScoreOut,
)
from app.services.exception_views import users_by_id
from app.services.facts import ALLOCATING
from app.services.match_records import items_of, read_checks, read_score
from app.services.record_views import (
    invoice_rows,
    load_invoices,
    load_receipts,
    load_transactions,
    receipt_rows,
    transaction_rows,
)


def score_out(score: ScoreBreakdown) -> ScoreOut:
    return ScoreOut(
        amount=score.amount,
        identifier=score.identifier,
        supplier=score.supplier,
        date=score.date,
        receipt=score.receipt,
        total=score.total,
    )


def match_outs(session: Session, groups: Sequence[MatchGroup]) -> list[MatchOut]:
    items = items_of(session, [group.id for group in groups])
    members = [item for found in items.values() for item in found]
    invoice_ids = {item.invoice_id for item in members if item.invoice_id is not None}
    line_ids = {item.bank_transaction_id for item in members if item.bank_transaction_id}
    receipt_ids = {item.receipt_id for item in members if item.receipt_id is not None}
    invoices = {
        row.id: row
        for row in invoice_rows(session, list(load_invoices(session, invoice_ids).values()))
    }
    lines = {
        row.id: row
        for row in transaction_rows(session, list(load_transactions(session, line_ids).values()))
    }
    receipts = {
        row.id: row for row in receipt_rows(list(load_receipts(session, receipt_ids).values()))
    }
    users = users_by_id(session, [group.decided_by for group in groups])

    result = []
    for group in groups:
        counts_here = MatchStatus(group.status) in ALLOCATING
        match_invoices: list[MatchInvoice] = []
        match_lines: list[MatchTransaction] = []
        match_receipts = []
        owed = 0
        paid = 0
        for item in items.get(group.id, []):
            here = item.allocated_minor
            if item.invoice_id is not None and item.invoice_id in invoices:
                row = invoices[item.invoice_id]
                match_invoices.append(
                    MatchInvoice(
                        **dict(row), allocated_here_minor=here, allocated_here=minor_to_text(here)
                    )
                )
                if row.total_minor is None:
                    owed += here
                else:
                    others = row.allocated_minor - (here if counts_here else 0)
                    owed += row.total_minor - others
            elif item.bank_transaction_id is not None and item.bank_transaction_id in lines:
                line = lines[item.bank_transaction_id]
                match_lines.append(
                    MatchTransaction(
                        **dict(line), allocated_here_minor=here, allocated_here=minor_to_text(here)
                    )
                )
                paid += here
            elif item.receipt_id is not None and item.receipt_id in receipts:
                match_receipts.append(receipts[item.receipt_id])
        score = read_score(group)
        difference = paid - owed
        result.append(
            MatchOut(
                id=group.id,
                batch_id=group.batch_id,
                match_type=MatchType(group.match_type),
                origin=MatchOrigin(group.origin),
                status=MatchStatus(group.status),
                score=group.score,
                score_breakdown=score_out(score) if score else None,
                rule_checks=[RuleCheckOut(**asdict(check)) for check in read_checks(group)],
                all_gates_passed=bool(group.all_gates_passed),
                ai_rationale=group.ai_rationale,
                invoices=match_invoices,
                transactions=match_lines,
                receipts=match_receipts,
                difference_minor=difference,
                difference=minor_to_text(difference),
                decided_by=users.get(group.decided_by) if group.decided_by else None,
                decided_at=group.decided_at,
                decision_note=group.decision_note,
                created_at=group.created_at,
            )
        )
    return result


def candidate_outs(
    session: Session,
    candidates: Sequence[Candidate],
    left: Mapping[int, int],
    rejected: Collection[str],
) -> list[CandidateOut]:
    """``left``: what is still unallocated of each payment."""
    lines = {
        row.id: row
        for row in transaction_rows(
            session,
            list(load_transactions(session, [item.transaction_id for item in candidates]).values()),
        )
    }
    result = []
    for candidate in candidates:
        line = lines.get(candidate.transaction_id)
        if line is None:
            continue
        remaining = left.get(candidate.transaction_id, line.amount_minor)
        key = pair_key({candidate.invoice_id: 0}, {candidate.transaction_id: 0})
        result.append(
            CandidateOut(
                transaction=line,
                remaining_minor=remaining,
                remaining=minor_to_text(remaining),
                checks=[RuleCheckOut(**asdict(check)) for check in candidate.checks],
                score=score_out(candidate.score),
                all_gates_passed=candidate.all_gates_passed,
                was_rejected=key in rejected,
            )
        )
    return result
