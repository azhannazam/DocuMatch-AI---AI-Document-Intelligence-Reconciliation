"""Running matching and validation for a batch, as background jobs.

Matching: ask the model about unclear descriptions, load, plan, store in one transaction if the data
did not change meanwhile (else load again), derive the statuses and validate, then ask the model to
explain ambiguous suggestions, each answer stored on its own. The write lock is never held while
the engines or the model work.
"""

import json
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import Database
from app.engines import matching as engine
from app.engines import validation as rules
from app.engines.types import (
    AiHint,
    Finding,
    InvoiceFact,
    MatchingPlan,
    MatchStatus,
    Proposal,
    TransactionFact,
    ValidationInput,
)
from app.errors import ApiError, ErrorCode
from app.models import (
    BankTransaction,
    Batch,
    ExceptionRecord,
    ExceptionStatus,
    JobType,
    MatchGroup,
    MatchingRun,
    MatchingRunStatus,
)
from app.pipelines.assist import (
    EXPLAIN_FILES,
    READ_FILES,
    MatchAssistant,
    MatchOption,
    MatchQuestion,
)
from app.pipelines.types import PipelineError
from app.repositories.audit import next_entity_id
from app.schemas.job import JobOut
from app.schemas.settings import MatchingSettings
from app.services import audit, facts, findings, statuses
from app.services import settings as settings_service
from app.services.audit import AI, SYSTEM, Action, Actor, EntityType
from app.services.batches import get_or_404 as get_batch
from app.services.batches import require_not_closed
from app.services.events import Change, EventHub
from app.services.facts import BatchFacts, Decisions
from app.services.job_queue import BatchJob, JobQueue, to_schema
from app.services.plan_store import store_plan
from app.timeutil import utc_now

logger = logging.getLogger(__name__)

_READ_PROMPT = READ_FILES[0]
_EXPLAIN_PROMPT = EXPLAIN_FILES[0]

# Loading again because the data changed meanwhile; after that the batch is too busy.
_MAX_TRIES = 5
_LINES_PER_QUESTION = 20
# Questions to the model per run. More would keep the batch busy for many minutes; the rest are
# asked at the next run.
MAX_EXPLANATIONS = 30
_DATA_KEPT_CHANGING = (
    "The data of the batch kept changing while matching ran. Run it again when nobody is editing."
)


class JobInterruptedError(Exception):
    """The application stops, or the job is no longer the current one."""


@dataclass(slots=True)
class _Progress:
    started: float = field(default_factory=time.perf_counter)
    ai_available: bool | None = None

    def ai(self, worked: bool) -> None:
        self.ai_available = worked if self.ai_available is None else self.ai_available and worked


@dataclass(frozen=True, slots=True)
class _Loaded:
    version: int
    config_json: str
    records: BatchFacts
    decisions: Decisions
    duplicates: tuple[Finding, ...]


class MatchingService:
    def __init__(
        self,
        db: Database,
        queue: JobQueue,
        events: EventHub,
        assistant: MatchAssistant | None,
    ) -> None:
        self._db = db
        self._queue = queue
        self._events = events
        self._assistant = assistant
        self._model_name = assistant.model if assistant is not None else ""

    # --- For the API ---

    def start_matching(self, actor: Actor, batch_id: int) -> JobOut:
        with self._db.write() as session:
            batch = get_batch(session, batch_id)
            require_not_closed(batch)
            job = self._queue.enqueue_batch_job(
                session, batch_id, JobType.RUN_MATCHING, {"started_by": actor.user_id}
            )
            run = MatchingRun(
                id=next_entity_id(session, MatchingRun, EntityType.MATCHING_RUN),
                batch_id=batch_id,
                config_json=settings_service.load(session).model_dump_json(),
                status=MatchingRunStatus.RUNNING.value,
                started_by=actor.user_id,
                started_at=utc_now(),
                data_version=batch.data_version,
            )
            session.add(run)
            session.flush()
            job.payload_json = json.dumps({"started_by": actor.user_id, "run_id": run.id})
            audit.record(
                session,
                actor,
                Action.MATCHING_RUN_STARTED,
                EntityType.MATCHING_RUN,
                run.id,
                batch_id=batch_id,
                after={"status": run.status},
                metadata={"job_id": job.id},
            )
            return to_schema(job)

    def start_validation(self, actor: Actor, batch_id: int) -> JobOut:
        with self._db.write() as session:
            require_not_closed(get_batch(session, batch_id))
            job = self._queue.enqueue_batch_job(
                session, batch_id, JobType.RUN_VALIDATION, {"started_by": actor.user_id}
            )
            audit.record(
                session,
                actor,
                Action.VALIDATION_RUN_STARTED,
                EntityType.JOB,
                job.id,
                batch_id=batch_id,
            )
            return to_schema(job)

    # --- For the worker ---

    def process(self, claimed: BatchJob) -> None:
        """Run a claimed job to its end. Every failure is stored, none is raised."""
        try:
            if claimed.job_type is JobType.RUN_MATCHING:
                self._match(claimed)
            else:
                self._validate(claimed)
        except JobInterruptedError:
            logger.info("job_interrupted", extra=claimed.log_context)
        except Exception as error:
            logger.exception("batch_job_failed", extra=claimed.log_context)
            message = (
                "This batch could not be checked because a file could not be read or written. "
                "Check the free disk space and try again."
                if isinstance(error, OSError)
                else "Something went wrong while checking this batch. Try again; if it fails "
                "again, report the problem."
            )
            with self._db.write() as session:
                job = self._queue.lock_batch_job(session, claimed)
                if job is not None:
                    self._queue.finish_batch_job(session, job, message)

    def _match(self, claimed: BatchJob) -> None:
        progress = _Progress()
        self._read_descriptions(claimed, progress)
        self._queue.report_batch_progress(claimed, 0.3)
        to_explain: dict[int, Proposal] = {}
        loaded: _Loaded | None = None
        for _ in range(_MAX_TRIES):
            loaded = self._load(claimed.batch_id, with_decisions=True)
            data = loaded.records.matching_input(
                loaded.decisions.approved, loaded.decisions.rejected
            )
            config = settings_service.engine_config(
                MatchingSettings.model_validate_json(loaded.config_json)
            )
            plan = engine.plan_matches(data, config)
            _stop_if_abandoned(claimed)
            stored = self._store(claimed, loaded, plan, progress)
            if stored is not None:
                to_explain = stored
                break
        else:
            self._fail(claimed, _DATA_KEPT_CHANGING)
            return
        self._queue.report_batch_progress(claimed, 0.7)
        self._explain(claimed, loaded, to_explain, progress)
        with self._db.write() as session:
            job = self._queue.lock_batch_job(session, claimed)
            if job is None:
                raise JobInterruptedError
            run = _run_of(session, claimed)
            stats = json.loads(run.stats_json or "{}") | {
                "ai_available": progress.ai_available,
                "duration_ms": round((time.perf_counter() - progress.started) * 1000),
            }
            run.stats_json = json.dumps(stats)
            self._queue.finish_batch_job(session, job)
        logger.info("matching_completed", extra=claimed.log_context)

    def _load(self, batch_id: int, *, with_decisions: bool) -> _Loaded:
        with self._db.read() as session:
            batch = session.get(Batch, batch_id)
            if batch is None:
                raise JobInterruptedError
            current = settings_service.load(session)
            records = facts.load_records(session, batch)
            decisions = (
                facts.decisions(session, batch_id) if with_decisions else Decisions((), frozenset())
            )
            documents = facts.document_facts(session, batch)
            texts = facts.page_texts(session, batch_id)
            version = batch.data_version
            currency, start, end = batch.currency, batch.period_start, batch.period_end
        # Near-identical texts (DUP-4) depend on the documents only, so they can be worked out
        # here, without the write lock.
        everything = rules.validate(
            ValidationInput(
                currency=currency,
                period_start=start,
                period_end=end,
                documents=documents,
                invoices=records.invoices,
                transactions=records.transactions,
                receipts=records.receipts,
                groups=(),
                twins={},
                counterparties={},
                has_matching=False,
                texts=texts,
            ),
            settings_service.engine_config(current),
        )
        duplicates = tuple(item for item in everything if item.rule_code == findings.DUP_4)
        return _Loaded(version, current.model_dump_json(), records, decisions, duplicates)

    def _store(
        self, claimed: BatchJob, loaded: _Loaded, plan: MatchingPlan, progress: _Progress
    ) -> dict[int, Proposal] | None:
        """None when the data changed since it was loaded."""
        with self._db.write() as session:
            if self._queue.lock_batch_job(session, claimed) is None:
                raise JobInterruptedError
            batch = session.get_one(Batch, claimed.batch_id)
            if batch.data_version != loaded.version or (
                facts.decisions(session, batch.id) != loaded.decisions
            ):
                return None
            run = _run_of(session, claimed)
            receipts = {receipt.id: receipt for receipt in loaded.records.receipts}
            stored = store_plan(session, batch.id, run.id, plan, receipts)
            run.status = MatchingRunStatus.SUCCEEDED.value
            run.data_version = loaded.version
            run.config_json = loaded.config_json
            run.finished_at = utc_now()
            session.flush()
            settings = MatchingSettings.model_validate_json(loaded.config_json)
            statuses.recompute_statuses(session, batch.id, settings)
            findings.validate_batch(session, batch, duplicates=loaded.duplicates)
            stats = _stats(session, batch.id) | {
                "kept": stored.kept,
                "ai_available": progress.ai_available,
                "duration_ms": round((time.perf_counter() - progress.started) * 1000),
            }
            run.stats_json = json.dumps(stats)
            audit.record(
                session,
                SYSTEM,
                Action.MATCHING_RUN_COMPLETED,
                EntityType.MATCHING_RUN,
                run.id,
                batch_id=batch.id,
                after={"status": run.status} | stats,
                metadata={
                    "job_id": claimed.id,
                    "created": stored.created,
                    "removed": stored.removed,
                    "data_version": loaded.version,
                },
            )
            self._events.announce(session, Change(batch.id))
            return stored.to_explain

    def _fail(self, claimed: BatchJob, message: str) -> None:
        with self._db.write() as session:
            job = self._queue.lock_batch_job(session, claimed)
            if job is not None:
                self._queue.finish_batch_job(session, job, message)

    # --- The model ---

    def _read_descriptions(self, claimed: BatchJob, progress: _Progress) -> None:
        """Ask once per line what the model reads in descriptions that rules cannot place."""
        with self._db.read() as session:
            batch = session.get(Batch, claimed.batch_id)
            if batch is None:
                raise JobInterruptedError
            config = settings_service.engine_config(settings_service.load(session))
            records = facts.load_records(session, batch)
            decisions = facts.decisions(session, batch.id)
        asked = engine.transactions_to_ask(
            records.matching_input(decisions.approved, decisions.rejected), config
        )
        if not asked:
            return
        if self._assistant is None:
            progress.ai(worked=False)
            return
        lines = {line.id: line for line in records.transactions}
        wanted = [lines[number] for number in asked if number in lines]
        for start in range(0, len(wanted), _LINES_PER_QUESTION):
            _stop_if_abandoned(claimed)
            chunk = wanted[start : start + _LINES_PER_QUESTION]
            try:
                hints = self._assistant.read_descriptions(
                    [(line.id, _description(line)) for line in chunk]
                )
            except PipelineError as error:
                logger.warning(
                    "descriptions_not_read", extra=claimed.log_context | {"code": error.code}
                )
                progress.ai(worked=False)
                return
            progress.ai(worked=True)
            self._store_hints(claimed, chunk, hints)

    def _store_hints(
        self, claimed: BatchJob, chunk: Sequence[TransactionFact], hints: dict[int, AiHint]
    ) -> None:
        with self._db.write() as session:
            if self._queue.lock_batch_job(session, claimed) is None:
                raise JobInterruptedError
            rows = {
                row.id: row
                for row in session.scalars(
                    select(BankTransaction).where(
                        BankTransaction.id.in_([line.id for line in chunk])
                    )
                )
            }
            stored = 0
            for line in chunk:
                row = rows.get(line.id)
                # Only if the text is still the one the model read.
                if row is None or (row.description, row.reference) != (
                    line.description,
                    line.reference,
                ):
                    continue
                hint = hints.get(line.id) or AiHint()
                row.ai_hints_json = json.dumps(
                    {
                        "counterparty": hint.counterparty,
                        "references": list(hint.references),
                        "model_name": self._model_name,
                        "prompt_version": _READ_PROMPT,
                    },
                    ensure_ascii=False,
                )
                stored += 1
            if stored:
                audit.record(
                    session,
                    AI,
                    Action.DESCRIPTIONS_READ,
                    EntityType.BATCH,
                    claimed.batch_id,
                    batch_id=claimed.batch_id,
                    after={"transactions": [line.id for line in chunk if line.id in rows]},
                    metadata={"model_name": self._model_name, "prompt_version": _READ_PROMPT},
                )

    def _explain(
        self,
        claimed: BatchJob,
        loaded: _Loaded | None,
        proposals: dict[int, Proposal],
        progress: _Progress,
    ) -> None:
        if not proposals or loaded is None:
            return
        if self._assistant is None:
            progress.ai(worked=False)
            return
        invoices = {invoice.id: invoice for invoice in loaded.records.invoices}
        lines = {line.id: line for line in loaded.records.transactions}
        for group_id, proposal in sorted(proposals.items())[:MAX_EXPLANATIONS]:
            _stop_if_abandoned(claimed)
            question = _question(proposal, invoices, lines, loaded.decisions)
            if question is None:
                continue
            try:
                answer = self._assistant.explain(question)
            except PipelineError as error:
                logger.warning(
                    "explanation_not_given", extra=claimed.log_context | {"code": error.code}
                )
                progress.ai(worked=False)
                return
            progress.ai(worked=True)
            if answer:
                self._store_explanation(claimed, group_id, answer)

    def _store_explanation(self, claimed: BatchJob, group_id: int, answer: str) -> None:
        with self._db.write() as session:
            if self._queue.lock_batch_job(session, claimed) is None:
                raise JobInterruptedError
            group = session.get(MatchGroup, group_id)
            if group is None or group.status != MatchStatus.SUGGESTED or group.ai_rationale:
                return
            group.ai_rationale = answer[:600]
            audit.record(
                session,
                AI,
                Action.MATCH_EXPLAINED,
                EntityType.MATCH,
                group.id,
                batch_id=group.batch_id,
                after={"ai_rationale": group.ai_rationale},
                metadata={"model_name": self._model_name, "prompt_version": _EXPLAIN_PROMPT},
            )
            self._events.announce(session, Change(group.batch_id))

    # --- Validation ---

    def _validate(self, claimed: BatchJob) -> None:
        for _ in range(_MAX_TRIES):
            loaded = self._load(claimed.batch_id, with_decisions=False)
            _stop_if_abandoned(claimed)
            with self._db.write() as session:
                job = self._queue.lock_batch_job(session, claimed)
                if job is None:
                    raise JobInterruptedError
                batch = session.get_one(Batch, claimed.batch_id)
                if batch.data_version != loaded.version:
                    continue
                outcome = findings.validate_batch(session, batch, duplicates=loaded.duplicates)
                audit.record(
                    session,
                    SYSTEM,
                    Action.VALIDATION_RUN_COMPLETED,
                    EntityType.JOB,
                    claimed.id,
                    batch_id=batch.id,
                    after={
                        "raised": outcome.raised,
                        "resolved": outcome.resolved,
                        "reopened": outcome.reopened,
                    },
                )
                self._queue.finish_batch_job(session, job)
                return
        self._fail(claimed, _DATA_KEPT_CHANGING)


def _description(line: TransactionFact) -> str:
    return f"{line.description} {line.reference}" if line.reference else line.description


def _question(
    proposal: Proposal,
    invoices: dict[int, InvoiceFact],
    lines: dict[int, TransactionFact],
    decisions: Decisions,
) -> MatchQuestion | None:
    invoice = next((invoices[key] for key in sorted(proposal.invoices) if key in invoices), None)
    if invoice is None:
        return None
    options = tuple(
        MatchOption(invoices[candidate.invoice_id], lines[candidate.transaction_id])
        for candidate in proposal.ambiguous[:3]
        if candidate.invoice_id in invoices and candidate.transaction_id in lines
    )
    if not options:
        return None
    approved = []
    for group in decisions.approved:
        first_invoice = next((invoices.get(key) for key in sorted(group.invoices)), None)
        first_line = next((lines.get(key) for key in sorted(group.transactions)), None)
        if (
            first_invoice is not None
            and first_line is not None
            and invoice.supplier_norm
            and first_invoice.supplier_norm == invoice.supplier_norm
        ):
            approved.append(MatchOption(first_invoice, first_line))
    return MatchQuestion(invoice=invoice, options=options, approved=tuple(approved[:5]))


def _run_of(session: Session, claimed: BatchJob) -> MatchingRun:
    run = session.get(MatchingRun, claimed.run_id) if claimed.run_id is not None else None
    if run is None:
        raise ApiError(ErrorCode.INTERNAL_ERROR, "The matching run of this job is missing.")
    return run


def _stats(session: Session, batch_id: int) -> dict[str, Any]:
    counts = dict(
        session.execute(
            select(MatchGroup.status, func.count())
            .where(MatchGroup.batch_id == batch_id)
            .group_by(MatchGroup.status)
        )
        .tuples()
        .all()
    )
    open_exceptions = session.scalar(
        select(func.count()).where(
            ExceptionRecord.batch_id == batch_id, ExceptionRecord.status == ExceptionStatus.OPEN
        )
    )
    return {
        "auto_matched": counts.get(MatchStatus.AUTO_MATCHED, 0),
        "suggested": counts.get(MatchStatus.SUGGESTED, 0),
        "exceptions_open": open_exceptions or 0,
    }


def _stop_if_abandoned(claimed: BatchJob) -> None:
    if claimed.abandoned.is_set():
        raise JobInterruptedError
