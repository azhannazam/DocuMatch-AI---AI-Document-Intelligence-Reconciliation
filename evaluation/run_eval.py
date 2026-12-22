"""Run the AI evaluation from the command line (Phase 4 contract, section 5.5).

Usage, from the repository root:
    backend\\.venv\\Scripts\\python evaluation\\run_eval.py [--dataset-version v1] [--no-store]

Uses the settings from .env and the real model. The dataset runs in a temporary workspace of its
own; your data is only touched to store the finished run, so that the dashboard shows it, and not
at all with --no-store. The application may keep running meanwhile. Writes
evaluation/results/<run-id>.json and .md.
"""

import argparse
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.clients.ollama import OllamaClient
from app.config import Settings
from app.db import Database
from app.evaluation import storage
from app.evaluation.ground_truth import DatasetError, dataset_folder, list_datasets
from app.evaluation.runner import EvaluationError, EvaluationResult, run_evaluation
from app.pipelines.types import PipelineError
from app.services.engines import build_engines
from app.services.processing import Engines

RESULTS_DIR = REPO_ROOT / "evaluation" / "results"
FAILED_OUTCOMES = {"INCORRECT", "FP", "FN"}
_PROGRESS_STEP = 0.05
_TITLES = {
    "invoice_number": "Invoice number accuracy",
    "total_amount": "Total amount accuracy",
    "invoice_date": "Invoice date accuracy",
    "supplier_name": "Supplier name accuracy (similarity >= 90)",
    "duplicates": "Duplicate precision (recall below)",
    "matching": "Matching accuracy (per invoice)",
    "human_review": "Documents needing review",
    "review_usefulness": "Wrong invoices sent for review",
}
_EXTRA_RATIOS = ("precision", "recall", "auto_precision")
SYNTHETIC_NOTE = (
    "All documents are synthetic. These results may not transfer to real documents, whose "
    "layouts, scan quality and wording vary far more."
)


class StopError(Exception):
    """Ends the command with a message for the user."""


def prepare_engines(settings: Settings) -> Engines:
    """The real OCR and model engines, once the model is known to be there."""
    client = OllamaClient(
        settings.ollama_base_url,
        settings.ollama_model,
        timeout_seconds=settings.llm_timeout_seconds,
    )
    if not client.status().model_present:
        raise StopError(
            f"The model {settings.ollama_model} is not available at {settings.ollama_base_url}. "
            "Start Ollama and pull the model first."
        )
    return build_engines(settings, client)


def run_id(started: datetime, model: str) -> str:
    """``YYYYMMDD-HHMMSS-<model>``, fit for a file name."""
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", model).strip("-.") or "model"
    return f"{started:%Y%m%d-%H%M%S}-{safe}"


def percent(value: float | None) -> str:
    return "not measured" if value is None else f"{value * 100:.1f} %"


def markdown(result: EvaluationResult, identifier: str) -> str:
    environment = result.environment
    hardware = ", ".join(
        str(part)
        for part in (
            environment.get("cpu"),
            f"{environment['ram_gb']} GB RAM" if environment.get("ram_gb") else None,
            environment.get("gpu") or "no NVIDIA GPU found",
        )
        if part
    )
    lines = [
        f"# Evaluation {identifier}",
        "",
        f"- Dataset: {result.dataset_name} {result.dataset_version} "
        f"({result.n_documents} documents)",
        f"- Model: {result.model_name}",
        f"- Prompt version: {result.prompt_version}",
        f"- OCR engine: {result.ocr_engine}",
        f"- Hardware: {hardware or 'unknown'}",
        f"- Operating system: {environment.get('os') or 'unknown'}, Python "
        f"{environment.get('python')}, Ollama {environment.get('ollama') or 'unknown'}",
        f"- Date: {result.started_at} to {result.finished_at}",
        f"- Git commit: {result.git_commit or 'unknown'}",
        f"- Durations (s): {json.dumps(result.durations_seconds)}",
        f"- Listing columns confirmed automatically: {result.mappings_confirmed}",
        "",
        "## Metrics",
        "",
        "The figures measure the whole system, not the model alone: they compare the values the "
        "application produced before any human correction, including its checks against the "
        "document text, with the ground truth.",
        "",
        "| Metric | Value | Numerator | Denominator | Details |",
        "|---|---|---|---|---|",
    ]
    for key, metric in result.scores.metrics_json().items():
        details = [
            f"{name} {percent(metric[name])}" for name in _EXTRA_RATIOS if name in metric
        ] + [
            f"{name} {value}"
            for name, value in metric.items()
            if name not in {"value", "numerator", "denominator", *_EXTRA_RATIOS}
        ]
        lines.append(
            f"| {_TITLES.get(key, key)} | {percent(metric['value'])} | {metric['numerator']} | "
            f"{metric['denominator']} | {'; '.join(details)} |"
        )
    failed = [item for item in result.scores.items if item.outcome.value in FAILED_OUTCOMES]
    matching = result.scores.metrics_json()["matching"]
    errors = matching["denominator"] - matching["numerator"]
    lines += [
        "",
        "How matching is counted:",
        "",
        "- An invoice is right when its predicted payments equal the true ones. A matcher that "
        "predicts nothing is therefore right for every invoice without a true payment: "
        f"{result.invoices_without_payment} of the {_invoice_count(result)} invoices here.",
        "- Without an automatic match, an invoice's highest-scoring suggestion counts; of equal "
        "scores, the one with the lowest id.",
        "- Exact copies of an invoice count as separate invoices in matching (with no payment of "
        "their own).",
        f"- {matching['duplicate_mixups']} of the {errors} per-invoice errors are a payment "
        "given to the other copy of a duplicate pair; neither copy can be told apart from the "
        "documents, so both count as wrong.",
        f"- {matching['partial_multi']} invoices are counted right although the same payment "
        "also pays an invoice that got no suggestion.",
    ]
    lines += ["", "## Failed items", ""]
    if failed:
        lines += ["| Metric | Item | Expected | Actual | Outcome |", "|---|---|---|---|---|"]
        lines += [
            f"| {item.metric_group.value} | {_cell(item.item_key)} | {_cell(item.expected)} | "
            f"{_cell(item.actual)} | {item.outcome.value} |"
            for item in failed
        ]
    else:
        lines.append("None.")
    lines += ["", SYNTHETIC_NOTE, ""]
    return "\n".join(lines)


def _invoice_count(result: EvaluationResult) -> int:
    count: int = result.scores.metrics_json()["matching"]["denominator"]
    return count


def _cell(text: str | None) -> str:
    return "" if text is None else text.replace("|", "\\|").replace("\n", " ")


def _newest_version(settings: Settings) -> str:
    usable = [info for info in list_datasets(settings.eval_dataset_dir) if info.available]
    if not usable:
        raise StopError(
            f"No usable dataset in {settings.eval_dataset_dir}. Generate one with "
            "evaluation/generate_dataset.py."
        )
    return usable[0].version


def _store(settings: Settings, result: EvaluationResult) -> int:
    """Into the application's database, which may be in use: WAL and busy retries allow that."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(settings.db_path)
    try:
        db.migrate()
        with db.write() as session:
            return storage.store_result(session, result, "CLI").id
    finally:
        db.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the DocuMatch AI evaluation.")
    parser.add_argument("--dataset-version", help="a folder of EVAL_DATASET_DIR; the newest")
    parser.add_argument(
        "--no-store", action="store_true", help="write the result files only, not the database"
    )
    arguments = parser.parse_args(argv)
    settings = Settings()
    shown = -1.0

    def progress(fraction: float) -> None:
        nonlocal shown
        if fraction - shown >= _PROGRESS_STEP or fraction >= 1:
            shown = fraction
            print(f"  {fraction * 100:3.0f} %", flush=True)

    try:
        version = arguments.dataset_version or _newest_version(settings)
        folder = dataset_folder(settings.eval_dataset_dir, version)
        engines = prepare_engines(settings)
        started = datetime.now(UTC)
        print(f"Evaluating dataset {version} with {settings.ollama_model}. This takes a while.")
        result = run_evaluation(folder, settings, engines, progress)
    except (StopError, DatasetError, EvaluationError) as error:
        print(error)
        return 1
    except PipelineError as error:
        print(error.message)
        return 1

    identifier = run_id(started, result.model_name)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    content: dict[str, Any] = {"run_id": identifier, **result.to_json("CLI")}
    json_path = RESULTS_DIR / f"{identifier}.json"
    json_path.write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n", "utf-8")
    md_path = RESULTS_DIR / f"{identifier}.md"
    md_path.write_text(markdown(result, identifier), "utf-8")

    print()
    for key, metric in result.scores.metrics_json().items():
        print(
            f"  {_TITLES.get(key, key):<44} {percent(metric['value']):>13}  "
            f"({metric['numerator']} / {metric['denominator']})"
        )
    print(f"\nWritten {json_path} and {md_path}")
    if not arguments.no_store:
        print(f"Stored as evaluation run {_store(settings, result)} in {settings.db_path}")
    print(SYNTHETIC_NOTE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
