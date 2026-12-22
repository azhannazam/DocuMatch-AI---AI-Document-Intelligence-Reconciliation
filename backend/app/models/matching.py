"""Matching runs, the matches they and reviewers make, and the exceptions validation finds."""

from sqlalchemy import REAL, CheckConstraint, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.engines.types import ExceptionType, MatchStatus, MatchType, Severity, SubjectType
from app.models.base import Base, one_of
from app.models.enums import ExceptionStatus, MatchingRunStatus, MatchOrigin


class MatchingRun(Base):
    __tablename__ = "matching_runs"
    __table_args__ = (CheckConstraint(one_of("status", MatchingRunStatus)),)

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id", ondelete="CASCADE"))
    config_json: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    # {auto_matched, suggested, kept, exceptions_open, ai_available, duration_ms}
    stats_json: Mapped[str | None] = mapped_column(Text)
    started_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    started_at: Mapped[str] = mapped_column(Text)
    finished_at: Mapped[str | None] = mapped_column(Text)
    # The batch's data_version the results were worked out from.
    data_version: Mapped[int]


class MatchGroup(Base):
    __tablename__ = "match_groups"
    __table_args__ = (
        CheckConstraint(one_of("match_type", MatchType)),
        CheckConstraint(one_of("origin", MatchOrigin)),
        CheckConstraint(one_of("status", MatchStatus)),
        CheckConstraint("score BETWEEN 0 AND 100"),
        CheckConstraint("all_gates_passed IN (0, 1)"),
        # Business rule 1, in the schema itself.
        CheckConstraint("status <> 'AUTO_MATCHED' OR all_gates_passed = 1"),
        CheckConstraint("status NOT IN ('APPROVED', 'REJECTED') OR decided_by IS NOT NULL"),
        Index("ix_mg_batch_status", "batch_id", "status"),
        Index("ix_mg_pair_key", "batch_id", "pair_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id", ondelete="CASCADE"))
    matching_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("matching_runs.id", ondelete="SET NULL")
    )
    match_type: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    score: Mapped[float | None] = mapped_column(REAL)
    score_breakdown_json: Mapped[str | None] = mapped_column(Text)
    # [{rule, passed, detail, is_gate}]
    rule_checks_json: Mapped[str] = mapped_column(Text)
    all_gates_passed: Mapped[int]
    ai_rationale: Mapped[str | None] = mapped_column(Text)
    # engines.types.pair_key: blocks proposing a rejected pairing again.
    pair_key: Mapped[str] = mapped_column(Text)
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[str | None] = mapped_column(Text)
    decision_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(Text)


class MatchGroupItem(Base):
    """One member of a match. Exactly one of the three ids is set; the database enforces it."""

    __tablename__ = "match_group_items"
    __table_args__ = (
        CheckConstraint("allocated_minor >= 0"),
        CheckConstraint(
            "(invoice_id IS NOT NULL) + (receipt_id IS NOT NULL)"
            " + (bank_transaction_id IS NOT NULL) = 1"
        ),
        Index("ix_mgi_group", "match_group_id"),
        Index("ix_mgi_invoice", "invoice_id"),
        Index("ix_mgi_receipt", "receipt_id"),
        Index("ix_mgi_bt", "bank_transaction_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    match_group_id: Mapped[int] = mapped_column(ForeignKey("match_groups.id", ondelete="CASCADE"))
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"))
    receipt_id: Mapped[int | None] = mapped_column(ForeignKey("receipts.id", ondelete="CASCADE"))
    bank_transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("bank_transactions.id", ondelete="CASCADE")
    )
    # A receipt's is its amount.
    allocated_minor: Mapped[int]


class ExceptionRecord(Base):
    """A finding of validation and what a reviewer decided about it."""

    __tablename__ = "exceptions"
    __table_args__ = (
        CheckConstraint(one_of("exception_type", ExceptionType)),
        CheckConstraint(one_of("severity", Severity)),
        CheckConstraint(one_of("entity_type", SubjectType)),
        CheckConstraint(one_of("status", ExceptionStatus)),
        UniqueConstraint("batch_id", "dedupe_key"),
        CheckConstraint(
            "status = 'OPEN' OR (resolved_by IS NOT NULL AND resolution_note IS NOT NULL)"
            " OR status = 'RESOLVED'"
        ),
        Index("ix_exc_batch_status", "batch_id", "status", "severity"),
        Index("ix_exc_entity", "entity_type", "entity_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id", ondelete="CASCADE"))
    exception_type: Mapped[str] = mapped_column(Text)
    rule_code: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text)
    entity_type: Mapped[str] = mapped_column(Text)
    entity_id: Mapped[int]
    related_entity_type: Mapped[str | None] = mapped_column(Text)
    related_entity_id: Mapped[int | None]
    # {"message", "evidence"}
    details_json: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        Text, default=ExceptionStatus.OPEN.value, server_default=ExceptionStatus.OPEN.value
    )
    resolution_note: Mapped[str | None] = mapped_column(Text)
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[str | None] = mapped_column(Text)
    dedupe_key: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(Text)
