"""Runs a dataset through the real application in a workspace of its own (contract, section 5.3).

The workspace is a temporary data directory with its own SQLite database, built by the same
``build_container`` as the application. Documents go through the upload service, the document
processor and matching exactly as a user's would. The only step a person would take, confirming
the suggested columns of a listing, is taken automatically and recorded in the result.
"""

import hashlib
import json
import logging
import secrets
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.engines.types import ExceptionType, MatchStatus
from app.errors import ApiError, ErrorCode
from app.evaluation import metrics
from app.evaluation.environment import describe_environment, git_commit
from app.evaluation.ground_truth import MANIFEST, Dataset, load_dataset
from app.evaluation.metrics import (
    InvoiceValues,
    Observations,
    ObservedDocument,
    ObservedGroup,
    ObservedLine,
    Scores,
)
from app.models import (
    BankTransaction,
    DocStatus,
    DocType,
    Document,
    DocumentPage,
    EntityKind,
    ExceptionRecord,
    ExceptionStatus,
    ExtractionRun,
    FieldValue,
    Invoice,
    MatchGroup,
    MatchGroupItem,
    MatchingRun,
    MatchingRunStatus,
)
from app.pipelines.assist import EXPLAIN_FILES
from app.pipelines.normalise import amount_to_minor
from app.pipelines.types import TextSource
from app.repositories import jobs as job_repository
from app.schemas.batch import BatchCreate
from app.schemas.mapping import MappingConfirm
from app.schemas.user import AdminSetup
from app.services import settings as settings_service
from app.services.audit import SYSTEM, Actor
from app.services.file_validation import clean_filename, kind_of
from app.services.processing import Engines
from app.services.upload_receiver import ReceivedFile, ReceivedForm
from app.timeutil import utc_now

if TYPE_CHECKING:
    from app.container import Container

logger = logging.getLogger(__name__)

# 0..1 for the whole run. It may raise to stop the run; the workspace is removed all the same.
Progress = Callable[[float], None]

_POLL_SECONDS = 0.5
# Shares of the progress bar.
_UPLOADED = 0.05
_PROCESSED = 0.85
_MATCHED = 0.98
_MEASURED_GROUPS = (MatchStatus.AUTO_MATCHED.value, MatchStatus.SUGGESTED.value)


class EvaluationError(Exception):
    """The run could not finish. The message is for the person who started it."""


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    dataset_name: str
    dataset_version: str
    model_name: str
    prompt_version: str
    ocr_engine: str
    git_commit: str | None
    environment: dict[str, Any]
    n_documents: int
    started_at: str
    finished_at: str
    durations_seconds: dict[str, float]
    # How many listings needed their suggested columns confirmed.
    mappings_confirmed: int
    # Invoices the dataset gives no payment: a matcher that predicts nothing is right for these.
    invoices_without_payment: int
    scores: Scores
    mapping_confirmed_automatically: bool = True

    def environment_record(self, source: str) -> dict[str, Any]:
        """What ``eval_runs.environment_json`` holds: the machine and how the run went."""
        return self.environment | {
            "source": source,
            "durations_seconds": self.durations_seconds,
            "mapping_confirmed_automatically": self.mapping_confirmed_automatically,
            "mappings_confirmed": self.mappings_confirmed,
            "invoices_without_payment": self.invoices_without_payment,
        }

    def to_json(self, source: str) -> dict[str, Any]:
        return {
            "dataset_name": self.dataset_name,
            "dataset_version": self.dataset_version,
            "model_name": self.model_name,
            "prompt_version": self.prompt_version,
            "ocr_engine": self.ocr_engine,
            "git_commit": self.git_commit,
            "n_documents": self.n_documents,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "environment": self.environment_record(source),
            "metrics": self.scores.metrics_json(),
            "items": [
                {
                    "metric_group": item.metric_group.value,
                    "item_key": item.item_key,
                    "expected": item.expected,
                    "actual": item.actual,
                    "outcome": item.outcome.value,
                }
                for item in self.scores.items
            ],
        }


def run_evaluation(
    dataset_dir: Path,
    settings: Settings,
    engines: Engines,
    progress: Progress = lambda _: None,
) -> EvaluationResult:
    """Run the dataset in ``dataset_dir`` with ``engines`` and measure the result.

    Only the paths of ``settings`` are replaced; its limits and model settings apply as they are.
    """
    # Imported here because the application's container itself starts evaluations.
    from app.container import build_container  # noqa: PLC0415

    dataset = load_dataset(dataset_dir)
    started_at = utc_now()
    # The code as it was when the run began, not as it is after a long run.
    commit = git_commit()
    with tempfile.TemporaryDirectory(prefix="documatch-eval-", ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp).resolve()
        workspace = workspace_settings(settings, folder, len(dataset.truth.documents))
        container = build_container(workspace, engines)
        try:
            run = _Run(container, dataset, progress)
            run.upload()
            run.process()
            run.confirm_mappings()
            run.match()
            observed, facts = run.observe()
        finally:
            container.close()
    scores = metrics.compute(dataset.truth, observed)
    progress(1.0)
    return EvaluationResult(
        dataset_name=dataset.truth.dataset_name,
        dataset_version=dataset.truth.dataset_version,
        model_name=", ".join(facts.models) or settings.ollama_model,
        prompt_version="+".join(facts.prompts) or "none",
        ocr_engine=_ocr_engine(facts.ocr_engines),
        git_commit=commit,
        environment=describe_environment(settings.ollama_base_url)
        | {
            "dataset_manifest_sha256": _manifest_digest(dataset),
            "matching_settings": facts.matching_settings,
            "ocr_primary": settings.ocr_primary.value,
            "llm_timeout_seconds": settings.llm_timeout_seconds,
            "llm_max_concurrency": settings.llm_max_concurrency,
        },
        n_documents=len(dataset.truth.documents),
        started_at=started_at,
        finished_at=utc_now(),
        durations_seconds=run.durations,
        mappings_confirmed=run.mappings_confirmed,
        invoices_without_payment=sum(
            not payments for payments in dataset.truth.payments_of_invoice().values()
        ),
        scores=scores,
    )


def workspace_settings(settings: Settings, folder: Path, documents: int) -> Settings:
    """The application's settings with every path inside ``folder``."""
    values = settings.model_dump() | {
        "data_dir": folder / "data",
        # A secret of its own, so that nothing of the application's is read or written.
        "session_secret": secrets.token_urlsafe(48),
        # Jobs run in the runner's thread, one after another.
        "job_workers": 0,
        "max_files_per_batch": max(settings.max_files_per_batch, documents),
    }
    # model_validate, unlike the constructor, reads no environment and no .env file.
    workspace = Settings.model_validate(values)
    if not workspace.db_path.resolve().is_relative_to(folder):
        raise AssertionError("The evaluation workspace must not share the application's data.")
    return workspace


def _ocr_engine(engines: set[str]) -> str:
    if not engines:
        return "none (text layers only)"
    names = sorted(engines)
    return names[0] if len(names) == 1 else f"mixed: {', '.join(names)}"


@dataclass(slots=True)
class _Facts:
    models: list[str]
    prompts: list[str]
    ocr_engines: set[str]
    matching_settings: dict[str, Any]


def _manifest_digest(dataset: Dataset) -> str | None:
    path = dataset.root / MANIFEST
    if not path.is_file():
        return None
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


@dataclass(slots=True)
class _Run:
    """The steps of one run against the workspace's services."""

    container: "Container"
    dataset: Dataset
    progress: Progress
    actor: Actor = SYSTEM
    batch_id: int = 0
    document_of: dict[str, int] = field(default_factory=dict)
    # Files the upload refused as copies of an earlier file: the application found that duplicate.
    refused_copies: set[tuple[str, str]] = field(default_factory=set)
    refused: set[str] = field(default_factory=set)
    # Status and type after processing, before any columns are confirmed.
    processed: dict[str, tuple[str, str]] = field(default_factory=dict)
    mappings_confirmed: int = 0
    durations: dict[str, float] = field(default_factory=dict)

    def upload(self) -> None:
        started = time.monotonic()
        account = AdminSetup(
            username="evaluation",
            display_name="Evaluation",
            password=secrets.token_urlsafe(24),
        )
        user = self.container.users.create_admin_from_command_line(account)
        self.actor = Actor.user(user.id)
        facts = self.dataset.truth.batch
        batch = self.container.batches.create_batch(
            self.actor,
            BatchCreate(
                name=f"Evaluation {self.dataset.truth.dataset_name} "
                f"{self.dataset.truth.dataset_version}",
                currency=facts.currency,
                period_start=_iso(facts.period_start),
                period_end=_iso(facts.period_end),
                date_order=facts.date_order,
            ),
        )
        self.batch_id = batch.id
        first_with: dict[str, str] = {}
        listed = self.dataset.truth.documents
        for number, doc in enumerate(listed, 1):
            digest = self._upload_one(doc.file, first_with)
            first_with.setdefault(digest, doc.file)
            self.progress(_UPLOADED * number / len(listed))
        self.durations["upload"] = _since(started)

    def _upload_one(self, file: str, first_with: dict[str, str]) -> str:
        """Upload one file as the upload endpoint would. Returns its SHA-256."""
        temporary = self.container.files.new_temp_path()
        shutil.copyfile(self.dataset.path_of(file), temporary)
        with temporary.open("rb") as content:
            digest = hashlib.file_digest(content, "sha256").hexdigest()
        name = clean_filename(Path(file).name)
        received = ReceivedFile(name, path=temporary, size=temporary.stat().st_size, sha256=digest)
        try:
            received.kind = kind_of(name)
        except ApiError as rejection:
            received.rejection = rejection
        try:
            form = ReceivedForm(files=[received])
            result = self.container.documents.ingest(self.actor, self.batch_id, form)
            self.document_of[file] = result.accepted[0].document_id
        except ApiError as error:
            logger.info("evaluation_upload_refused", extra={"code": error.code})
            self.refused.add(file)
            if error.code == ErrorCode.DUPLICATE_UPLOAD and digest in first_with:
                self.refused_copies.add(metrics.pair(file, first_with[digest]))
        finally:
            temporary.unlink(missing_ok=True)
        return digest

    def process(self) -> None:
        started = time.monotonic()
        self._work(_UPLOADED, _PROCESSED)
        with self.container.db.read() as session:
            for file, document in self._documents(session).items():
                self.processed[file] = (document.status, document.doc_type)
        self.durations["processing"] = _since(started)

    def confirm_mappings(self) -> None:
        """Accept the suggested columns of every listing that waits for them."""
        waiting = [
            file
            for file, (status, _) in self.processed.items()
            if status == DocStatus.MAPPING_REQUIRED
        ]
        for file in waiting:
            document_id = self.document_of[file]
            mapping = self.container.mappings.get_mapping(document_id, None)
            if not mapping.columns or mapping.amount_style is None or not mapping.date_format:
                continue  # Nothing complete to confirm: it stays as a person would find it.
            with self.container.db.read() as session:
                version = session.get_one(Document, document_id).version
            request = MappingConfirm(
                version=version,
                sheet=mapping.sheet,
                columns=mapping.columns,
                date_format=mapping.date_format,
                amount_style=mapping.amount_style,
                negative_is_debit=mapping.negative_is_debit,
            )
            try:
                self.container.mappings.confirm_mapping(self.actor, document_id, request)
            except ApiError as error:
                logger.info("evaluation_mapping_refused", extra={"code": error.code})
                continue
            self.mappings_confirmed += 1

    def match(self) -> None:
        started = time.monotonic()
        self.container.matching.start_matching(self.actor, self.batch_id)
        self._work(_PROCESSED, _MATCHED)
        with self.container.db.read() as session:
            run = session.scalars(
                select(MatchingRun)
                .where(MatchingRun.batch_id == self.batch_id)
                .order_by(MatchingRun.id.desc())
            ).first()
            if run is None or run.status != MatchingRunStatus.SUCCEEDED:
                raise EvaluationError(
                    "Matching did not finish, so the run has no matching results. "
                    "See the application log for the reason."
                )
        self.durations["matching"] = _since(started)

    def _work(self, start: float, end: float) -> None:
        """Run the batch's jobs until none is left, waiting for any that retry later."""
        total: int | None = None
        while True:
            ran = self.container.worker.run_one()
            with self.container.db.read() as session:
                active = len(job_repository.active_in_batch(session, self.batch_id))
            total = max(total or 0, active)
            self.progress(start + (end - start) * (1 - active / total if total else 1))
            if not active:
                return
            if not ran:
                time.sleep(_POLL_SECONDS)

    def _documents(self, session: Session) -> dict[str, Document]:
        by_id = {document_id: file for file, document_id in self.document_of.items()}
        found = session.scalars(select(Document).where(Document.batch_id == self.batch_id))
        return {by_id[document.id]: document for document in found}

    def observe(self) -> tuple[Observations, _Facts]:
        """What the application produced, read in one snapshot."""
        with self.container.db.read() as session:
            documents = self._documents(session)
            file_of = {document.id: file for file, document in documents.items()}
            invoices = list(
                session.scalars(select(Invoice).where(Invoice.batch_id == self.batch_id))
            )
            file_of_invoice = {invoice.id: file_of[invoice.document_id] for invoice in invoices}
            values = _invoice_values(session, invoices)
            observed_documents: dict[str, ObservedDocument] = {}
            for file, (status, doc_type) in self.processed.items():
                document = documents.get(file)
                invoice = values.get(document.id) if document else None
                observed_documents[file] = ObservedDocument(status, doc_type, invoice)
            for file in self.refused:
                observed_documents[file] = ObservedDocument(
                    DocStatus.FAILED.value, DocType.UNKNOWN.value
                )
            lines = list(
                session.scalars(
                    select(BankTransaction).where(BankTransaction.batch_id == self.batch_id)
                )
            )
            payment_of_line = metrics.identify_lines(
                self.dataset.truth,
                [
                    ObservedLine(
                        line.id,
                        file_of[line.document_id],
                        line.txn_date,
                        line.direction,
                        line.amount_minor,
                        line.description,
                    )
                    for line in lines
                ],
            )
            observed = Observations(
                documents=observed_documents,
                duplicate_pairs=frozenset(
                    self.refused_copies | _duplicate_pairs(session, self.batch_id, file_of_invoice)
                ),
                groups=_groups(session, self.batch_id, file_of_invoice, payment_of_line),
            )
            facts = _facts(session, self.batch_id, list(documents.values()), lines)
        return observed, facts


def _invoice_values(session: Session, invoices: list[Invoice]) -> dict[int, InvoiceValues]:
    """By document id. Nobody corrects anything in the workspace, so ``final_value`` is the
    application's own result. ``ai_value`` is not used: where the pipeline replaced the model's
    answer with what is printed on the document, it holds the model's raw answer, which is not
    what the application shows, stores or matches on.
    """
    by_entity = {invoice.id: invoice.document_id for invoice in invoices}
    rows = session.scalars(
        select(FieldValue).where(
            FieldValue.entity_type == EntityKind.INVOICE,
            FieldValue.entity_id.in_(by_entity),
        )
    )
    fields: dict[int, dict[str, str | None]] = {}
    for row in rows:
        value = row.ai_value if row.was_corrected else row.final_value
        fields.setdefault(by_entity[row.entity_id], {})[row.field_name] = value
    return {
        document_id: InvoiceValues(
            invoice_number=found.get("invoice_number"),
            supplier_name=found.get("supplier_name"),
            invoice_date=found.get("invoice_date"),
            total_minor=amount_to_minor(found.get("total")),
        )
        for document_id, found in fields.items()
    }


def _duplicate_pairs(
    session: Session, batch_id: int, file_of_invoice: dict[int, str]
) -> set[tuple[str, str]]:
    findings = session.scalars(
        select(ExceptionRecord).where(
            ExceptionRecord.batch_id == batch_id,
            ExceptionRecord.exception_type == ExceptionType.DUPLICATE_INVOICE,
            # Resolved by the system: the finding no longer applies.
            ExceptionRecord.status != ExceptionStatus.RESOLVED,
        )
    )
    return {
        metrics.pair(file_of_invoice[finding.entity_id], file_of_invoice[finding.related_entity_id])
        for finding in findings
        if finding.entity_id in file_of_invoice and finding.related_entity_id in file_of_invoice
    }


def _groups(
    session: Session,
    batch_id: int,
    file_of_invoice: dict[int, str],
    payment_of_line: dict[int, str],
) -> tuple[ObservedGroup, ...]:
    groups = list(
        session.scalars(
            select(MatchGroup)
            .where(MatchGroup.batch_id == batch_id, MatchGroup.status.in_(_MEASURED_GROUPS))
            .order_by(MatchGroup.id)
        )
    )
    members: dict[int, list[MatchGroupItem]] = {}
    for item in session.scalars(
        select(MatchGroupItem).where(MatchGroupItem.match_group_id.in_([g.id for g in groups]))
    ):
        members.setdefault(item.match_group_id, []).append(item)
    return tuple(
        ObservedGroup(
            status=group.status,
            score=group.score,
            invoices=frozenset(
                file_of_invoice[item.invoice_id]
                for item in members.get(group.id, [])
                if item.invoice_id is not None
            ),
            payments=frozenset(
                payment_of_line[item.bank_transaction_id]
                for item in members.get(group.id, [])
                if item.bank_transaction_id is not None
            ),
        )
        for group in groups
    )


def _facts(
    session: Session, batch_id: int, documents: list[Document], lines: list[BankTransaction]
) -> _Facts:
    ids = [document.id for document in documents]
    runs = list(session.scalars(select(ExtractionRun).where(ExtractionRun.document_id.in_(ids))))
    models = {run.model_name for run in runs}
    prompts = {run.prompt_version for run in runs}
    for line in lines:
        hints = json.loads(line.ai_hints_json) if line.ai_hints_json else {}
        models.add(hints.get("model_name") or "")
        prompts.add(hints.get("prompt_version") or "")
    explained = session.scalar(
        select(MatchGroup.id).where(
            MatchGroup.batch_id == batch_id, MatchGroup.ai_rationale.is_not(None)
        )
    )
    if explained is not None:
        prompts.add(EXPLAIN_FILES[0])
    engines = set(
        session.scalars(
            select(DocumentPage.ocr_engine).where(
                DocumentPage.document_id.in_(ids),
                DocumentPage.text_source == TextSource.OCR,
                DocumentPage.ocr_engine.is_not(None),
            )
        )
    )
    return _Facts(
        sorted(models - {""}),
        sorted(prompts - {""}),
        {engine for engine in engines if engine},
        settings_service.load(session).model_dump(mode="json"),
    )


def _iso(day: date | None) -> str | None:
    return None if day is None else day.isoformat()


def _since(started: float) -> float:
    return round(time.monotonic() - started, 1)
