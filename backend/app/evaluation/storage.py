"""Keeping evaluation results in ``eval_runs`` and ``eval_items``."""

import json
from typing import Literal

from sqlalchemy import insert
from sqlalchemy.orm import Session

from app.evaluation.runner import EvaluationResult
from app.models import EvalItem, EvalRun, EvalRunStatus
from app.services import audit
from app.services.audit import Action, Actor, EntityType

Source = Literal["APP", "CLI"]


def new_run(
    session: Session,
    *,
    dataset_name: str,
    dataset_version: str,
    model_name: str,
    n_documents: int,
    started_at: str,
    source: Source,
) -> EvalRun:
    """A run that has started. What is only known at the end is filled in by ``complete``."""
    run = EvalRun(
        dataset_name=dataset_name,
        dataset_version=dataset_version,
        model_name=model_name,
        prompt_version="",
        ocr_engine="",
        n_documents=n_documents,
        status=EvalRunStatus.RUNNING.value,
        started_at=started_at,
        environment_json=json.dumps({"source": source}),
    )
    session.add(run)
    session.flush()
    return run


def complete(session: Session, run: EvalRun, result: EvaluationResult, source: Source) -> None:
    run.dataset_name = result.dataset_name
    run.dataset_version = result.dataset_version
    run.model_name = result.model_name
    run.prompt_version = result.prompt_version
    run.ocr_engine = result.ocr_engine
    run.git_commit = result.git_commit
    run.n_documents = result.n_documents
    run.metrics_json = json.dumps(result.scores.metrics_json())
    run.environment_json = json.dumps(result.environment_record(source))
    run.status = EvalRunStatus.SUCCEEDED.value
    run.finished_at = result.finished_at
    run.error_message = None
    session.flush()
    if result.scores.items:
        session.execute(
            insert(EvalItem),
            [
                {
                    "eval_run_id": run.id,
                    "metric_group": item.metric_group.value,
                    "item_key": item.item_key,
                    "expected": item.expected,
                    "actual": item.actual,
                    "outcome": item.outcome.value,
                }
                for item in result.scores.items
            ],
        )


def fail(run: EvalRun, message: str, finished_at: str) -> None:
    run.status = EvalRunStatus.FAILED.value
    run.error_message = message
    run.finished_at = finished_at


def store_result(session: Session, result: EvaluationResult, source: Source) -> EvalRun:
    """Keep a finished run, such as one made on the command line."""
    run = new_run(
        session,
        dataset_name=result.dataset_name,
        dataset_version=result.dataset_version,
        model_name=result.model_name,
        n_documents=result.n_documents,
        started_at=result.started_at,
        source=source,
    )
    complete(session, run, result, source)
    record_end(session, audit.SYSTEM, run, source)
    return run


def record_end(session: Session, actor: Actor, run: EvalRun, source: Source) -> None:
    audit.record(
        session,
        actor,
        Action.EVALUATION_RUN,
        EntityType.EVAL_RUN,
        run.id,
        after={"status": run.status, "error_message": run.error_message},
        metadata={
            "dataset_version": run.dataset_version,
            "model": run.model_name,
            "outcome": run.status,
            "source": source,
        },
    )
