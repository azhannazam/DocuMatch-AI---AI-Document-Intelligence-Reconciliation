"""Which column of a spreadsheet means what, and importing its rows."""

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from app.db import Database
from app.errors import ApiError, ErrorCode, ErrorDetail, invalid_field
from app.models import ColumnMappingProfile, DocStatus, DocType, Document
from app.pipelines.confidence import statement_confidence
from app.pipelines.tabular import (
    DATE_FORMATS,
    hidden_tables,
    import_rows,
    read_sheets,
    suggest_mapping,
)
from app.pipelines.types import (
    AmountStyle,
    ColumnMapping,
    DateOrder,
    PipelineError,
    Sheet,
    StatementResult,
)
from app.repositories import profiles
from app.schemas.mapping import MappingConfirm, MappingOut, PreviewRow
from app.services import audit, batch_data, review_notes
from app.services.audit import Action, Actor, EntityType
from app.services.batches import get_or_404 as get_batch
from app.services.document_access import EDITABLE, get_for_change, get_or_404
from app.services.events import EventHub
from app.services.file_store import FileStore
from app.services.file_validation import SPREADSHEET_MIME_TYPES
from app.services.results import Findings, import_metadata, replace_records
from app.services.review_notes import ReviewNotes, UsedMapping
from app.timeutil import utc_now

logger = logging.getLogger(__name__)

_ALWAYS_REQUIRED = {"txn_date", "description"}
_AMOUNT_COLUMNS = {
    AmountStyle.SIGNED: {"amount"},
    AmountStyle.AMOUNT_PLUS_TYPE: {"amount", "type"},
    AmountStyle.DEBIT_CREDIT_COLUMNS: {"debit", "credit"},
}
_OPTIONAL = {"value_date", "reference", "balance"}
_PREVIEW_ROWS = 20
_MAPPABLE = EDITABLE | {DocStatus.MAPPING_REQUIRED}
_NEGATIVE_IS_DEBIT = "negative_is_debit"


@dataclass(frozen=True, slots=True)
class _Table:
    """A tabular document's file, and what is needed to interpret it."""

    path: Path
    mime_type: str
    date_order: DateOrder | None
    currency: str
    used: UsedMapping | None


class MappingService:
    def __init__(self, db: Database, files: FileStore, events: EventHub) -> None:
        self._db = db
        self._files = files
        self._events = events

    # --- For processing ---

    def import_automatically(
        self,
        path: Path,
        mime_type: str,
        date_order: DateOrder | None,
        used: UsedMapping | None,
        currency: str,
    ) -> tuple[StatementResult, ReviewNotes] | None:
        """Import without asking, or return None when somebody has to match the columns."""
        sheets = read_sheets(path, mime_type)
        chosen = self._choose(sheets, date_order, used)
        if chosen is None:
            return None
        sheet, mapping = chosen
        result = import_rows(sheet, mapping.to_mapping())
        issues = _import_issues(sheets, sheet, result, hidden_tables(path, mime_type))
        return result, ReviewNotes.of_import(result, mapping, currency, issues)

    def _choose(
        self, sheets: tuple[Sheet, ...], date_order: DateOrder | None, used: UsedMapping | None
    ) -> tuple[Sheet, UsedMapping] | None:
        for sheet in sheets:
            if used is not None and sheet.name == used.sheet and _fits(sheet, used.columns):
                return sheet, used
        for sheet in sheets:
            saved = self._saved_mapping(sheet)
            if saved is not None:
                return sheet, saved
        for sheet in sheets:
            suggestion, unclear = suggest_mapping(sheet, date_order)
            if suggestion is not None and not unclear:
                return sheet, UsedMapping.of(sheet.name, suggestion, None)
        return None

    def _saved_mapping(self, sheet: Sheet) -> UsedMapping | None:
        """The profile saved for these headers, expressed in the headers of this very file."""
        with self._db.read() as session:
            profile = profiles.for_signature(session, sheet.header_signature)
            if profile is None or profile.date_format is None or profile.amount_style is None:
                return None
            stored = json.loads(profile.mapping_json)
            negative_is_debit = stored.pop(_NEGATIVE_IS_DEBIT, True)
            headers = {_header_key(header): header for header in sheet.headers}
            columns = {target: headers.get(_header_key(name)) for target, name in stored.items()}
            found = {target: header for target, header in columns.items() if header is not None}
            if len(found) != len(stored):
                return None
            return UsedMapping(
                sheet=sheet.name,
                columns=found,
                date_format=profile.date_format,
                amount_style=AmountStyle(profile.amount_style),
                negative_is_debit=negative_is_debit,
                profile_name=profile.name,
            )

    # --- For the API ---

    def get_mapping(self, document_id: int, sheet_name: str | None) -> MappingOut:
        with self._db.read() as session:
            table = self._table(session, get_or_404(session, document_id))
        sheets = _read(table)
        used = table.used
        wanted = sheet_name or (used.sheet if used else None)
        sheet = next((sheet for sheet in sheets if sheet.name == wanted), None)
        if sheet is None:
            if sheet_name is not None:
                raise invalid_field("sheet", "is not a sheet of this file")
            sheet = sheets[0]

        unclear: list[str] = []
        mapping = used if used and used.sheet == sheet.name and _fits(sheet, used.columns) else None
        mapping = mapping or self._saved_mapping(sheet)
        if mapping is None:
            suggestion, unclear = suggest_mapping(sheet, table.date_order)
            if suggestion is not None:
                mapping = UsedMapping.of(sheet.name, suggestion, None)
        return MappingOut(
            sheets=[sheet.name for sheet in sheets],
            sheet=sheet.name,
            header_row=sheet.header_row,
            headers=list(sheet.headers),
            preview=[
                PreviewRow(row=number, cells=list(cells))
                for number, cells in sheet.rows[:_PREVIEW_ROWS]
            ],
            columns=mapping.columns if mapping else {},
            date_format=(mapping.date_format or None) if mapping else None,
            amount_style=mapping.amount_style if mapping else None,
            negative_is_debit=mapping.negative_is_debit if mapping else True,
            unclear=unclear,
            profile_name=mapping.profile_name if mapping else None,
        )

    def confirm_mapping(self, actor: Actor, document_id: int, request: MappingConfirm) -> None:
        """Import the rows with the given mapping, replacing any earlier ones."""
        with self._db.read() as session:
            document = get_for_change(session, document_id, request.version, _MAPPABLE)
            table = self._table(session, document)
        # Reading the file can take seconds, so it happens outside the write transaction.
        sheets = _read(table)
        sheet = next((sheet for sheet in sheets if sheet.name == request.sheet), None)
        if sheet is None:
            raise invalid_field("sheet", "is not a sheet of this file")
        mapping = _checked_mapping(sheet, request)
        result = import_rows(sheet, mapping)
        if not result.rows:
            first = result.skipped[0] if result.skipped else None
            reason = f" Row {first.row}: {first.reason}" if first else ""
            raise ApiError(
                ErrorCode.VALIDATION_ERROR,
                f"No rows can be read with these columns.{reason}",
                [ErrorDetail("columns", "no rows can be read")],
            )

        used = UsedMapping.of(sheet.name, mapping, request.save_as_profile)
        hidden = hidden_tables(table.path, table.mime_type)
        notes = ReviewNotes.of_import(
            result, used, table.currency, _import_issues(sheets, sheet, result, hidden)
        )
        with self._db.write() as session:
            # Checked again: the document may have changed while the file was read.
            document = get_for_change(session, document_id, request.version, _MAPPABLE)
            batch_data.require_not_approved(session, document)
            before = {"status": document.status}
            if request.save_as_profile is not None:
                _save_profile(session, actor, request.save_as_profile, sheet, mapping)
            findings = Findings(
                DocType(document.doc_type),
                statement=result,
                notes=notes,
                confidence=statement_confidence(result, ()),
            )
            review_notes.write(document, replace_records(session, document, findings, actor))
            document.status = (
                DocStatus.NEEDS_REVIEW if notes.issues else DocStatus.EXTRACTED
            ).value
            document.verified_by = None
            document.verified_at = None
            document.version += 1
            session.flush()
            audit.record(
                session,
                actor,
                Action.MAPPING_CONFIRMED,
                EntityType.DOCUMENT,
                document.id,
                batch_id=document.batch_id,
                before=before,
                after={
                    "status": document.status,
                    "sheet": used.sheet,
                    "columns": used.columns,
                    "date_format": used.date_format,
                    "amount_style": used.amount_style,
                    "negative_is_debit": used.negative_is_debit,
                },
                metadata=import_metadata(result, notes),
            )
            batch_data.settle(session, self._events, document.batch_id)
            self._events.announce_document(session, document, 1)
        logger.info(
            "mapping_confirmed", extra={"document_id": document_id, "count": len(result.rows)}
        )

    def _table(self, session: Session, document: Document) -> _Table:
        if document.mime_type not in SPREADSHEET_MIME_TYPES:
            raise ApiError(
                ErrorCode.INVALID_STATE_TRANSITION, "Only XLSX and CSV files have columns to match."
            )
        path = self._files.locate(document.stored_path)
        if path is None:
            raise ApiError(ErrorCode.NOT_FOUND, "The stored file is missing.")
        batch = get_batch(session, document.batch_id)
        return _Table(
            path=path,
            mime_type=document.mime_type,
            date_order=DateOrder(batch.date_order) if batch.date_order else None,
            currency=batch.currency,
            used=review_notes.read(document).mapping,
        )


def _read(table: _Table) -> tuple[Sheet, ...]:
    try:
        return read_sheets(table.path, table.mime_type)
    except PipelineError as error:
        raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, error.message) from error


def _header_key(header: str) -> str:
    return " ".join(header.casefold().split())


def _fits(sheet: Sheet, columns: Mapping[str, str]) -> bool:
    return set(columns.values()) <= set(sheet.headers)


def _import_issues(
    sheets: tuple[Sheet, ...], imported: Sheet, result: StatementResult, hidden: tuple[str, ...]
) -> tuple[str, ...]:
    issues = []
    others = [sheet.name for sheet in sheets if sheet is not imported]
    if others:
        issues.append(
            f'Only the sheet "{imported.name}" was imported. Not imported: {", ".join(others)}.'
        )
    if hidden:
        issues.append(f"Hidden sheets were not imported: {', '.join(hidden)}.")
    if not result.rows and not result.issues:
        issues.append("No transactions were found.")
    return tuple(issues)


def _checked_mapping(sheet: Sheet, request: MappingConfirm) -> ColumnMapping:
    required = _ALWAYS_REQUIRED | _AMOUNT_COLUMNS[request.amount_style]
    known = _ALWAYS_REQUIRED | _OPTIONAL | set().union(*_AMOUNT_COLUMNS.values())
    problems = [
        ErrorDetail(f"columns.{target}", "is not a known column")
        for target in request.columns.keys() - known
    ]
    # The form may still hold choices for another amount style; they have no meaning here.
    columns = {
        target: header
        for target, header in request.columns.items()
        if target in required | _OPTIONAL and header
    }
    problems += [
        ErrorDetail(f"columns.{target}", "choose a column")
        for target in sorted(required - columns.keys())
    ]
    owner: dict[str, str] = {}
    for target, header in columns.items():
        if header not in sheet.headers:
            problems.append(ErrorDetail(f"columns.{target}", "is not a column of this sheet"))
        elif header in owner:
            problems.append(
                ErrorDetail(f"columns.{target}", f"the same column is used for {owner[header]}")
            )
        owner[header] = target
    if request.date_format not in DATE_FORMATS:
        problems.append(ErrorDetail("date_format", f"must be one of {', '.join(DATE_FORMATS)}"))
    if problems:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Some fields are not valid.", problems)
    return ColumnMapping(
        columns, request.date_format, request.amount_style, request.negative_is_debit
    )


def _save_profile(
    session: Session, actor: Actor, name: str, sheet: Sheet, mapping: ColumnMapping
) -> None:
    if profiles.name_is_taken(session, name):
        raise invalid_field("save_as_profile", "a profile with this name already exists")
    session.add(
        ColumnMappingProfile(
            name=name,
            header_signature=sheet.header_signature,
            mapping_json=json.dumps(
                mapping.columns | {_NEGATIVE_IS_DEBIT: mapping.negative_is_debit},
                ensure_ascii=False,
            ),
            date_format=mapping.date_format,
            amount_style=mapping.amount_style.value,
            created_by=actor.user_id,
            created_at=utc_now(),
        )
    )
    session.flush()
