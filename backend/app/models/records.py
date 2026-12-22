"""Business data taken from documents."""

from sqlalchemy import REAL, CheckConstraint, ForeignKey, Index, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, one_of
from app.models.document import Document
from app.models.enums import Direction, EntityKind, ReconciliationStatus, TransactionSource

_UNMATCHED = ReconciliationStatus.UNMATCHED.value
# A receipt pays one thing, so it cannot be matched in part.
_RECEIPT_STATUSES = [
    status for status in ReconciliationStatus if status != ReconciliationStatus.PARTIALLY_MATCHED
]


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (
        CheckConstraint("currency IS NULL OR length(currency) = 3"),
        CheckConstraint("total_minor IS NULL OR total_minor >= 0"),
        CheckConstraint(one_of("reconciliation_status", ReconciliationStatus)),
        Index("ix_invoices_batch_status", "batch_id", "reconciliation_status"),
        Index("ix_invoices_number_norm", "batch_id", "invoice_number_norm"),
        Index("ix_invoices_supplier", "batch_id", "supplier_name_norm"),
        Index("ix_invoices_total", "batch_id", "total_minor"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), unique=True
    )
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id", ondelete="CASCADE"))
    invoice_number: Mapped[str | None] = mapped_column(Text)
    invoice_number_norm: Mapped[str | None] = mapped_column(Text)
    supplier_name: Mapped[str | None] = mapped_column(Text)
    supplier_name_norm: Mapped[str | None] = mapped_column(Text)
    supplier_tax_id: Mapped[str | None] = mapped_column(Text)
    supplier_address: Mapped[str | None] = mapped_column(Text)
    invoice_date: Mapped[str | None] = mapped_column(Text)
    due_date: Mapped[str | None] = mapped_column(Text)
    currency: Mapped[str | None] = mapped_column(Text)
    subtotal_minor: Mapped[int | None]
    tax_minor: Mapped[int | None]
    total_minor: Mapped[int | None]
    po_number: Mapped[str | None] = mapped_column(Text)
    reconciliation_status: Mapped[str] = mapped_column(
        Text, default=_UNMATCHED, server_default=_UNMATCHED
    )

    document: Mapped[Document] = relationship(lazy="raise")


class InvoiceLineItem(Base):
    __tablename__ = "invoice_line_items"
    __table_args__ = (UniqueConstraint("invoice_id", "line_no"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"))
    line_no: Mapped[int]
    description: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[float | None] = mapped_column(REAL)
    unit_price_minor: Mapped[int | None]
    amount_minor: Mapped[int | None]


class Receipt(Base):
    __tablename__ = "receipts"
    __table_args__ = (
        CheckConstraint("amount_minor IS NULL OR amount_minor >= 0"),
        CheckConstraint("currency IS NULL OR length(currency) = 3"),
        CheckConstraint(one_of("reconciliation_status", _RECEIPT_STATUSES)),
        Index("ix_receipts_batch", "batch_id", "reconciliation_status"),
        Index("ix_receipts_amount", "batch_id", "amount_minor"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), unique=True
    )
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id", ondelete="CASCADE"))
    receipt_number: Mapped[str | None] = mapped_column(Text)
    payee_name: Mapped[str | None] = mapped_column(Text)
    payee_name_norm: Mapped[str | None] = mapped_column(Text)
    payment_date: Mapped[str | None] = mapped_column(Text)
    amount_minor: Mapped[int | None]
    currency: Mapped[str | None] = mapped_column(Text)
    payment_method: Mapped[str | None] = mapped_column(Text)
    reference_text: Mapped[str | None] = mapped_column(Text)
    # The number as printed is only in field_values.
    referenced_invoice_number_norm: Mapped[str | None] = mapped_column(Text)
    reconciliation_status: Mapped[str] = mapped_column(
        Text, default=_UNMATCHED, server_default=_UNMATCHED
    )

    document: Mapped[Document] = relationship(lazy="raise")


class BankTransaction(Base):
    __tablename__ = "bank_transactions"
    __table_args__ = (
        CheckConstraint(one_of("source_type", TransactionSource)),
        CheckConstraint(one_of("direction", Direction)),
        CheckConstraint("amount_minor > 0"),
        CheckConstraint("length(currency) = 3"),
        CheckConstraint("allocated_minor >= 0"),
        CheckConstraint(one_of("reconciliation_status", ReconciliationStatus)),
        CheckConstraint("allocated_minor <= amount_minor"),
        UniqueConstraint("document_id", "line_no"),
        Index("ix_bt_batch_status", "batch_id", "reconciliation_status"),
        Index("ix_bt_amount", "batch_id", "direction", "amount_minor"),
        Index("ix_bt_date", "batch_id", "txn_date"),
        Index("ix_bt_reference", "batch_id", "reference_norm"),
        # Not in the specification. Without it, deleting a row makes SQLite read the whole table
        # to look for twins, which takes seconds for a large statement.
        Index("ix_bt_twin", "cross_source_twin_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id", ondelete="CASCADE"))
    source_type: Mapped[str] = mapped_column(Text)
    line_no: Mapped[int]
    txn_date: Mapped[str] = mapped_column(Text)
    value_date: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    reference: Mapped[str | None] = mapped_column(Text)
    reference_norm: Mapped[str | None] = mapped_column(Text)
    counterparty_name: Mapped[str | None] = mapped_column(Text)
    counterparty_name_norm: Mapped[str | None] = mapped_column(Text)
    direction: Mapped[str] = mapped_column(Text)
    amount_minor: Mapped[int]
    currency: Mapped[str] = mapped_column(Text)
    balance_minor: Mapped[int | None]
    allocated_minor: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    reconciliation_status: Mapped[str] = mapped_column(
        Text, default=_UNMATCHED, server_default=_UNMATCHED
    )
    # The line of the other source that stands for this payment (specification 9.5.3).
    cross_source_twin_id: Mapped[int | None] = mapped_column(ForeignKey("bank_transactions.id"))
    # {"counterparty", "references", "model_name", "prompt_version"}: what the model read in the
    # description. Dropped when the description or reference changes.
    ai_hints_json: Mapped[str | None] = mapped_column(Text)

    document: Mapped[Document] = relationship(lazy="raise")


class FieldValue(Base):
    """Where a value came from and who changed it. Invoices and receipts have a row per field,
    bank transactions only for corrected ones. There is no foreign key to the entity, so rows must
    be deleted together with it.
    """

    __tablename__ = "field_values"
    __table_args__ = (
        CheckConstraint(one_of("entity_type", EntityKind)),
        CheckConstraint("confidence BETWEEN 0 AND 1"),
        CheckConstraint("is_grounded IN (0, 1)"),
        CheckConstraint("was_corrected IN (0, 1)"),
        UniqueConstraint("entity_type", "entity_id", "field_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    entity_type: Mapped[str] = mapped_column(Text)
    entity_id: Mapped[int]
    field_name: Mapped[str] = mapped_column(Text)
    ai_value: Mapped[str | None] = mapped_column(Text)
    final_value: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(REAL)
    is_grounded: Mapped[int | None]
    page_number: Mapped[int | None]
    # [x0, y0, x1, y1] as page fractions.
    bbox_json: Mapped[str | None] = mapped_column(Text)
    was_corrected: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    corrected_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    corrected_at: Mapped[str | None] = mapped_column(Text)
