"""What a reviewer does with a document: correct, verify, change its type, process it again."""

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from sqlalchemy.orm import Session

from app.db import Database
from app.errors import ApiError, ErrorCode, ErrorDetail
from app.models import (
    BankTransaction,
    Batch,
    DocStatus,
    DocType,
    DocTypeSource,
    Document,
    EntityKind,
    FieldValue,
    Invoice,
    InvoiceLineItem,
    Receipt,
)
from app.pipelines.confidence import document_confidence
from app.pipelines.types import ExtractionResult, LineItem
from app.repositories import records as repository
from app.schemas.document import (
    Corrections,
    DocumentDetail,
    FieldCorrection,
    LineItemCorrection,
    NewTransaction,
    TransactionCorrection,
    TypeChange,
)
from app.services import arithmetic, audit, batch_data, review_notes
from app.services.audit import Action, Actor, EntityType
from app.services.document_access import EDITABLE, get_for_change
from app.services.document_views import document_detail, optional_amount
from app.services.events import EventHub
from app.services.file_validation import SPREADSHEET_MIME_TYPES
from app.services.job_queue import JobQueue
from app.services.record_fields import (
    RECORD_TYPES,
    STATEMENT_TYPES,
    TRANSACTION_FIELDS,
    FieldSpec,
    RecordType,
    parse_signed_amount,
)
from app.services.results import Findings, add_line_items, replace_records
from app.timeutil import utc_now

_UNVERIFIED = {DocStatus.EXTRACTED, DocStatus.NEEDS_REVIEW}
# A running job is refused separately, with its own message.
_REPROCESSABLE = set(DocStatus)
# How the pipeline words its doubts about the total it read. They end with a new total.
_READ_AS_TOTAL = " was read as the total, "
_WITHOUT_DATA = {
    DocStatus.UPLOADED,
    DocStatus.QUEUED,
    DocStatus.FAILED,
    DocStatus.MAPPING_REQUIRED,
    DocStatus.NEEDS_REVIEW,
}
_TRANSACTION_SPECS = {spec.name: spec for spec in TRANSACTION_FIELDS}
# Values that matching looks at. Changing them removes the system's matches of the record and is
# refused while the record is in an approved match.
MATCHED_FIELDS = {
    DocType.INVOICE: {
        "invoice_number",
        "supplier_name",
        "invoice_date",
        "due_date",
        "currency",
        "subtotal",
        "tax",
        "total",
    },
    DocType.RECEIPT: {
        "receipt_number",
        "payee_name",
        "payment_date",
        "amount",
        "currency",
        "referenced_invoice_number",
    },
}
_CHECKED = {DocStatus.EXTRACTED, DocStatus.VERIFIED}


class ReviewService:
    def __init__(self, db: Database, queue: JobQueue, events: EventHub) -> None:
        self._db = db
        self._queue = queue
        self._events = events

    # --- Processing again ---

    def reprocess(self, actor: Actor, document_id: int, version: int) -> DocumentDetail:
        with self._db.write() as session:
            document = get_for_change(session, document_id, version, _REPROCESSABLE)
            return self._queue_again(session, actor, document, Action.DOCUMENT_REPROCESSED)

    def change_type(self, actor: Actor, document_id: int, request: TypeChange) -> DocumentDetail:
        with self._db.write() as session:
            document = get_for_change(session, document_id, request.version, _REPROCESSABLE)
            _require_possible_type(document, request.doc_type)

            def set_type() -> None:
                document.doc_type = request.doc_type.value
                document.doc_type_source = DocTypeSource.USER.value

            return self._queue_again(
                session, actor, document, Action.DOCUMENT_TYPE_CHANGED, set_type
            )

    def enter_by_hand(self, actor: Actor, document_id: int, request: TypeChange) -> DocumentDetail:
        """Give a document without data empty fields, or an empty list of transactions."""
        with self._db.write() as session:
            document = get_for_change(session, document_id, request.version, _WITHOUT_DATA)
            _require_possible_type(document, request.doc_type)
            self._queue.require_not_running(session, document)
            if _record(session, document) or repository.transaction_count(session, document.id):
                raise ApiError(
                    ErrorCode.INVALID_STATE_TRANSITION,
                    "This document already has data. Correct it instead.",
                )
            before = _state(document)
            self._queue.cancel_queued(session, document)
            repository.retire_runs(session, document.id)  # The model has no part in this data.
            document.doc_type = request.doc_type.value
            document.doc_type_source = DocTypeSource.USER.value
            document.status = DocStatus.NEEDS_REVIEW.value
            document.error_code = document.error_message = None
            document.version += 1
            if request.doc_type in RECORD_TYPES:
                empty = Findings(request.doc_type, record=ExtractionResult(fields=()))
                replace_records(session, document, empty, actor)
            review_notes.reset(document)
            session.flush()
            self._queue.refresh_batch(session, document.batch_id)
            batch_data.settle(session, self._events, document.batch_id)
            audit.record(
                session,
                actor,
                Action.DOCUMENT_ENTERED_BY_HAND,
                EntityType.DOCUMENT,
                document.id,
                batch_id=document.batch_id,
                before=before,
                after=_state(document),
            )
            self._events.announce_document(session, document, 1)
            return document_detail(session, document)

    def _queue_again(
        self,
        session: Session,
        actor: Actor,
        document: Document,
        action: Action,
        change: Callable[[], None] = lambda: None,
    ) -> DocumentDetail:
        self._queue.require_not_running(session, document)
        batch_data.require_not_approved(session, document)
        before = _state(document) | _corrected_values(session, document)
        # A document has data only while its status says so. Lists and matching must not use
        # values that are about to be replaced. Rejections of its records go with them.
        batch_data.delete_document_records(
            session, document.batch_id, [document.id], actor, "The document is processed again."
        )
        document.overall_confidence = None
        repository.retire_runs(session, document.id)
        review_notes.reset(document)
        change()
        document.verified_by = None
        document.verified_at = None
        document.timings_json = None
        document.version += 1
        job = self._queue.enqueue(session, document)
        audit.record(
            session,
            actor,
            action,
            EntityType.DOCUMENT,
            document.id,
            batch_id=document.batch_id,
            before=before,
            after=_state(document),
            metadata={"job_id": job.id},
        )
        batch_data.settle(session, self._events, document.batch_id)
        return document_detail(session, document)

    # --- Verifying ---

    def verify(self, actor: Actor, document_id: int, version: int) -> DocumentDetail:
        with self._db.write() as session:
            document = get_for_change(session, document_id, version, _UNVERIFIED)
            doc_type = DocType(document.doc_type)
            if doc_type is DocType.UNKNOWN:
                raise ApiError(
                    ErrorCode.VALIDATION_ERROR,
                    "Choose the document type first.",
                    [ErrorDetail("doc_type", "choose a document type")],
                )
            missing = _missing_critical_fields(session, document)
            if missing:
                raise ApiError(
                    ErrorCode.VALIDATION_ERROR,
                    "Some required fields are empty.",
                    [ErrorDetail(name, "must be filled in") for name in missing],
                )
            if _is_empty_statement(session, document):
                raise ApiError(
                    ErrorCode.VALIDATION_ERROR,
                    "This statement has no transactions yet.",
                    [ErrorDetail("transactions", "add at least one transaction")],
                )
            before = _state(document)
            document.status = DocStatus.VERIFIED.value
            document.verified_by = actor.user_id
            document.verified_at = utc_now()
            document.version += 1
            session.flush()
            run = repository.current_run(session, document.id)
            audit.record(
                session,
                actor,
                Action.DOCUMENT_VERIFIED,
                EntityType.DOCUMENT,
                document.id,
                batch_id=document.batch_id,
                before=before,
                after=_state(document),
                metadata={
                    "model_name": run.model_name,
                    "prompt_version": run.prompt_version,
                    "schema_version": run.schema_version,
                }
                if run
                else None,
            )
            batch_data.settle(session, self._events, document.batch_id)
            self._events.announce_document(session, document, 1)
            return document_detail(session, document)

    # --- Correcting ---

    def correct(self, actor: Actor, document_id: int, request: Corrections) -> DocumentDetail:
        with self._db.write() as session:
            document = get_for_change(session, document_id, request.version, EDITABLE)
            old_issues = arithmetic.issues(session, document)
            editor = _Editor(session, actor, document)
            editor.correct_fields(request.fields)
            if request.line_items is not None:
                editor.replace_line_items(request.line_items)
            editor.correct_transactions(request.transactions)
            editor.add_transactions(request.new_transactions)
            editor.delete_transactions(request.deleted_transactions)
            editor.raise_problems()
            if not editor.changes:
                return document_detail(session, document)
            was_checked = DocStatus(document.status) in _CHECKED
            self._protect_matches(session, actor, document, editor)
            session.flush()

            notes = review_notes.read(document)
            issues = arithmetic.updated_issues(
                notes.issues, old_issues, arithmetic.issues(session, document)
            )
            if editor.corrected_fields & {"total", "amount"}:
                issues = tuple(issue for issue in issues if _READ_AS_TOTAL not in issue)
            field_issues = {
                name: issue
                for name, issue in notes.field_issues.items()
                if name not in editor.corrected_fields
            }
            review_notes.write(document, replace(notes, issues=issues, field_issues=field_issues))
            if (
                document.status == DocStatus.VERIFIED
                or issues
                or _missing_critical_fields(session, document)
                or _is_empty_statement(session, document)
            ):
                document.status = DocStatus.NEEDS_REVIEW.value
            document.verified_by = None
            document.verified_at = None
            document.version += 1
            _update_confidence(session, document, editor.corrected_fields)
            session.flush()
            if was_checked and document.status == DocStatus.NEEDS_REVIEW:
                batch_data.needs_review_again(session, document, actor)
            for before, after, metadata in editor.changes:
                audit.record(
                    session,
                    actor,
                    Action.FIELD_CORRECTED,
                    EntityType.DOCUMENT,
                    document.id,
                    batch_id=document.batch_id,
                    before=before,
                    after=after,
                    metadata=metadata,
                )
            batch_data.settle(session, self._events, document.batch_id)
            self._events.announce_document(session, document, 1)
            return document_detail(session, document)

    @staticmethod
    def _protect_matches(
        session: Session, actor: Actor, document: Document, editor: "_Editor"
    ) -> None:
        """Refuse changes to approved matches; remove the system's matches of changed records.

        The corrections are not written yet: a lower amount would break the check that a
        transaction holds no more than its amount, until its matches are gone.
        """
        with session.no_autoflush:
            ReviewService._remove_matches(session, actor, document, editor)

    @staticmethod
    def _remove_matches(
        session: Session, actor: Actor, document: Document, editor: "_Editor"
    ) -> None:
        batch_id = document.batch_id
        record = _record(session, document)
        matched = MATCHED_FIELDS.get(DocType(document.doc_type), set())
        if record is not None and editor.corrected_fields & matched:
            batch_data.require_not_approved(session, document)
            kind = "invoices" if isinstance(record[1], Invoice) else "receipts"
            batch_data.records_changed(session, batch_id, actor, **{kind: [record[1].id]})
        # Every field of a transaction matters for matching.
        lines = {line for line, names in editor.changed_lines.items() if names}
        batch_data.require_lines_not_approved(session, batch_id, lines | editor.deleted_lines)
        if lines:
            batch_data.records_changed(session, batch_id, actor, transactions=lines)
        if editor.deleted_lines:
            batch_data.delete_lines(
                session, batch_id, editor.deleted_lines, actor, "The transaction was deleted."
            )


def _require_possible_type(document: Document, doc_type: DocType) -> None:
    if document.mime_type in SPREADSHEET_MIME_TYPES and doc_type not in STATEMENT_TYPES:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            "A spreadsheet can only be a bank statement or a transaction listing.",
            [ErrorDetail("doc_type", "is not possible for a spreadsheet")],
        )


def _state(document: Document) -> dict[str, Any]:
    return {
        "status": document.status,
        "doc_type": document.doc_type,
        "doc_type_source": document.doc_type_source,
    }


def _record(session: Session, document: Document) -> tuple[RecordType, Invoice | Receipt] | None:
    record_type = RECORD_TYPES.get(DocType(document.doc_type))
    entity = repository.record_of(session, record_type.entity, document.id) if record_type else None
    return (record_type, entity) if record_type and entity else None


def _missing_critical_fields(session: Session, document: Document) -> list[str]:
    record = _record(session, document)
    if record is None:
        return []
    record_type, entity = record
    return [
        spec.name for spec in record_type.fields if spec.is_critical and spec.load(entity) is None
    ]


def _is_empty_statement(session: Session, document: Document) -> bool:
    return DocType(document.doc_type) in STATEMENT_TYPES and not repository.transaction_count(
        session, document.id
    )


def _corrected_values(session: Session, document: Document) -> dict[str, Any]:
    """Corrections that are about to be discarded, for the audit log."""
    record = _record(session, document)
    if record is None:
        rows = repository.corrected_transactions_of(session, document.id)
        discarded = [_transaction_values(row) for row in rows]
        return {"corrected_transactions": discarded} if discarded else {}
    record_type, entity = record
    values = repository.field_values(session, record_type.kind, entity.id)
    corrected = {name: value.final_value for name, value in values.items() if value.was_corrected}
    return {"corrected_fields": corrected} if corrected else {}


Change = tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]


class _Editor:
    """Applies corrections and collects the audit entries. Problems are collected as well, so that
    the reviewer sees all of them at once; the transaction is then rolled back.
    """

    def __init__(self, session: Session, actor: Actor, document: Document) -> None:
        self._session = session
        self._actor = actor
        self._document = document
        self._now = utc_now()
        self._problems: list[ErrorDetail] = []
        self.changes: list[Change] = []
        self.corrected_fields: set[str] = set()
        # Transaction id to the names of its changed fields, and the transactions to delete.
        self.changed_lines: dict[int, set[str]] = {}
        self.deleted_lines: set[int] = set()

    def raise_problems(self) -> None:
        if self._problems:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "Some fields are not valid.", self._problems)

    def _problem(self, field: str, issue: str) -> None:
        self._problems.append(ErrorDetail(field, issue))

    def _parse(self, spec: FieldSpec, field: str, text: str) -> str | None:
        try:
            return spec.parse(text)
        except ValueError as error:
            self._problem(field, str(error))
            return None

    def _update(self, value: FieldValue, final: str | None) -> None:
        value.final_value = final
        value.was_corrected = int(final != value.ai_value)
        value.corrected_by = self._actor.user_id
        value.corrected_at = self._now

    # --- Invoices and receipts ---

    def correct_fields(self, corrections: list[FieldCorrection]) -> None:
        if not corrections:
            return
        record = _record(self._session, self._document)
        if record is None:
            self._problem("fields", "this document has no fields")
            return
        record_type, entity = record
        specs = {spec.name: spec for spec in record_type.fields}
        values = repository.field_values(self._session, record_type.kind, entity.id)
        seen: set[str] = set()
        for correction in corrections:
            name = correction.name
            if name not in specs or name not in values:
                self._problem(name, "is not a field of this document")
                continue
            if name in seen:
                self._problem(name, "is given twice")
                continue
            seen.add(name)
            old = values[name].final_value
            if correction.value == old:
                continue  # Not checked either: a form may send back what it was given.
            text = (correction.value or "").strip()
            new = self._parse(specs[name], name, text) if text else None
            if new == old:
                continue
            if text and new is None:
                continue
            specs[name].store(entity, new)
            self._update(values[name], new)
            self.corrected_fields.add(name)
            self.changes.append(({name: old}, {name: new}, None))

    def replace_line_items(self, corrections: list[LineItemCorrection]) -> None:
        record = _record(self._session, self._document)
        invoice = record[1] if record else None
        if not isinstance(invoice, Invoice):
            self._problem("line_items", "only invoices have line items")
            return
        old = [_line_item(row) for row in repository.line_items(self._session, invoice.id)]
        new = []
        for index, item in enumerate(corrections):
            prefix = f"line_items.{index}"
            new.append(
                LineItem(
                    description=self._line_text(f"{prefix}.description", item.description),
                    quantity=item.quantity,
                    unit_price_minor=self._line_amount(f"{prefix}.unit_price", item.unit_price),
                    amount_minor=self._line_amount(f"{prefix}.amount", item.amount),
                )
            )
        if self._problems or new == old:
            return
        repository.delete_line_items(self._session, invoice.id)
        add_line_items(self._session, invoice, tuple(new))
        self.changes.append(
            (
                {"line_items": [_line_item_values(item) for item in old]},
                {"line_items": [_line_item_values(item) for item in new]},
                None,
            )
        )

    def _line_text(self, field: str, text: str | None) -> str | None:
        if not (text or "").strip():
            return None
        return self._parse(_TRANSACTION_SPECS["description"], field, text or "")

    def _line_amount(self, field: str, text: str | None) -> int | None:
        if not (text or "").strip():
            return None
        try:
            return parse_signed_amount(text or "")
        except ValueError as error:
            self._problem(field, str(error))
            return None

    # --- Bank transactions ---

    def correct_transactions(self, corrections: list[TransactionCorrection]) -> None:
        ids = [correction.id for correction in corrections]
        rows = repository.transactions_by_id(self._session, self._document.id, ids)
        values = repository.field_values_of(self._session, EntityKind.BANK_TRANSACTION, ids)
        if len(set(ids)) != len(ids):
            self._problem("transactions", "a transaction is given twice")
        for correction in corrections:
            row = rows.get(correction.id)
            if row is None:
                self._problem(
                    f"transactions.{correction.id}", "is not a transaction of this document"
                )
                continue
            self._correct_transaction(row, correction, values)

    def _correct_transaction(
        self,
        row: BankTransaction,
        correction: TransactionCorrection,
        values: dict[tuple[int, str], FieldValue],
    ) -> None:
        before: dict[str, Any] = {}
        after: dict[str, Any] = {}
        for name in correction.model_fields_set - {"id"}:
            spec = _TRANSACTION_SPECS[name]
            field = f"transactions.{row.id}.{name}"
            old = spec.load(row)
            given = getattr(correction, name)
            if given == old:
                continue
            text = str(given or "").strip()
            if not text and spec.is_critical:
                self._problem(field, "must not be empty")
                continue
            new = self._parse(spec, field, text) if text else None
            if new == old or (text and new is None):
                continue
            if name == "amount" and parse_signed_amount(new or "") == 0:
                self._problem(field, "must be more than zero")
                continue
            spec.store(row, new)
            value = values.get((row.id, name))
            if value is None:
                value = FieldValue(
                    entity_type=EntityKind.BANK_TRANSACTION.value,
                    entity_id=row.id,
                    field_name=name,
                    ai_value=old,
                )
                self._session.add(value)
            self._update(value, new)
            before[name], after[name] = old, new
        if after:
            self.changed_lines[row.id] = set(after)
            if {"description", "reference"} & set(after):
                # Derived from the old text: what the model read and the name found in it.
                row.ai_hints_json = None
                row.counterparty_name = None
                row.counterparty_name_norm = None
            self.changes.append((before, after, {"transaction_id": row.id, "line_no": row.line_no}))

    def add_transactions(self, additions: list[NewTransaction]) -> None:
        if not additions:
            return
        document = self._document
        if DocType(document.doc_type) not in STATEMENT_TYPES:
            self._problem("new_transactions", "this document has no transactions")
            return
        checked = [self._new_values(index, item) for index, item in enumerate(additions)]
        wanted = [item.before_id for item in additions if item.before_id is not None]
        places = repository.transactions_by_id(self._session, document.id, wanted)
        for index, item in enumerate(additions):
            if item.before_id is not None and item.before_id not in places:
                self._problem(
                    f"new_transactions.{index}.before_id", "is not a transaction of this document"
                )
        if self._problems:
            return
        currency = self._currency()
        for item, values in zip(additions, checked, strict=True):
            if item.before_id is None:
                line_no = repository.last_line_no(self._session, document.id) + 1
            else:
                place = places[item.before_id]
                self._session.refresh(place)
                line_no = place.line_no
                repository.make_room(self._session, document.id, line_no)
            row = BankTransaction(
                document_id=document.id,
                batch_id=document.batch_id,
                source_type=document.doc_type,
                line_no=line_no,
                currency=currency,
            )
            for name, value in values.items():
                _TRANSACTION_SPECS[name].store(row, value)
            self._session.add(row)
            self._session.flush()
            for name, value in values.items():
                field = FieldValue(
                    entity_type=EntityKind.BANK_TRANSACTION.value,
                    entity_id=row.id,
                    field_name=name,
                )
                self._update(field, value)
                self._session.add(field)
            self.changes.append(
                ({}, {"added": values}, {"transaction_id": row.id, "line_no": line_no})
            )

    def _new_values(self, index: int, item: NewTransaction) -> dict[str, str]:
        values = {}
        for name, spec in _TRANSACTION_SPECS.items():
            field = f"new_transactions.{index}.{name}"
            text = str(getattr(item, name) or "").strip()
            if not text:
                if spec.is_critical:
                    self._problem(field, "must not be empty")
                continue
            value = self._parse(spec, field, text)
            if value is None:
                continue
            if name == "amount" and parse_signed_amount(value) == 0:
                self._problem(field, "must be more than zero")
            values[name] = value
        return values

    def _currency(self) -> str:
        """The one of the other transactions if they agree, else the one of the batch."""
        rows = repository.transactions_of(self._session, self._document.id)
        found = {row.currency for row in rows}
        if len(found) == 1:
            return found.pop()
        return self._session.get_one(Batch, self._document.batch_id).currency

    def delete_transactions(self, ids: list[int]) -> None:
        if not ids:
            return
        rows = repository.transactions_by_id(self._session, self._document.id, ids)
        for row_id in ids:
            if row_id not in rows:
                self._problem(
                    f"deleted_transactions.{row_id}", "is not a transaction of this document"
                )
        if self._problems:
            return
        for row in rows.values():
            self._session.refresh(row)  # Added rows may have moved it.
            self.changes.append(
                (
                    {"deleted": _transaction_values(row)},
                    {},
                    {"transaction_id": row.id, "line_no": row.line_no},
                )
            )
        self.deleted_lines |= set(ids)


def _transaction_values(row: BankTransaction) -> dict[str, str | None]:
    return {name: spec.load(row) for name, spec in _TRANSACTION_SPECS.items()}


def _line_item(row: InvoiceLineItem) -> LineItem:
    return LineItem(row.description, row.quantity, row.unit_price_minor, row.amount_minor)


def _line_item_values(item: LineItem) -> dict[str, Any]:
    return {
        "description": item.description,
        "quantity": item.quantity,
        "unit_price": optional_amount(item.unit_price_minor),
        "amount": optional_amount(item.amount_minor),
    }


def _update_confidence(session: Session, document: Document, corrected: set[str]) -> None:
    """A corrected value is certain; the document's confidence is worked out again."""
    record = _record(session, document)
    if record is None or not corrected:
        return
    record_type, entity = record
    values = repository.field_values(session, record_type.kind, entity.id)
    for name in corrected:
        if name in values:
            values[name].confidence = 0.0 if values[name].final_value is None else 1.0
    document.overall_confidence = document_confidence(
        DocType(document.doc_type), {name: value.confidence for name, value in values.items()}
    )
