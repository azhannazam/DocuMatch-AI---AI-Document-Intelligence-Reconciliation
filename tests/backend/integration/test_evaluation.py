"""The evaluation harness end to end with stand-in engines: runner, stored runs, API, CLI."""

import hashlib
import importlib.util
import json
import tempfile
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from sqlalchemy import select

from app.config import REPO_ROOT, Settings
from app.db import Database
from app.evaluation.ground_truth import DatasetError
from app.evaluation.runner import EvaluationError, EvaluationResult, run_evaluation
from app.models import AuditEntry, DocType, EvalItem, EvalRun, Job
from app.pipelines.types import DateOrder, ExtractionAttempt, ExtractionResult, PageText
from app.services.evaluation import STOPPED_MESSAGE
from app.services.processing import Engines
from conftest import Env, MakeEnv, RunApp
from fakes import INVOICE_TEXT, FakeReader, attempt, fake_engines, record
from support import assert_error, make_settings, new_client, pdf, table

# Number, supplier, date, total as printed; the stand-in model reads b's total wrongly.
INVOICES = {
    "invoices/a.pdf": ("NW-1001", "Northwind Supplies Ltd", "2026-03-02", "100.00"),
    "invoices/b.pdf": ("CT-2002", "Contoso Trading Ltd", "2026-03-03", "250.00"),
    "invoices/c.pdf": ("FB-3003", "Fabrikam Plc", "2026-03-04", "75.00"),
    # An exact re-render of c: other bytes, same content.
    "invoices/c-copy.pdf": ("FB-3003", "Fabrikam Plc", "2026-03-04", "75.00"),
}
WRONG_TOTAL = "205.00"
# Two columns could hold the debits, so a person would confirm the suggested columns.
LISTING = table(
    "Date,Description,Debit,Withdrawals,Credit,Balance",
    "2026-03-10,NORTHWIND SUPPLIES NW-1001,100.00,100.00,,900.00",
    "2026-03-11,CONTOSO TRADING CT-2002,250.00,250.00,,650.00",
    "2026-03-12,COFFEE SHOP,4.50,4.50,,645.50",
)


class DatasetEngines:
    """Reads each dataset file as its own text, and answers like a model that read it."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self.by_hash = {
            hashlib.sha256(content).hexdigest(): name for name, content in files.items()
        }
        self.calls = 0

    def engines(self) -> Engines:
        reader = FakeReader()
        engines = self

        class Reader:
            def read(
                self,
                path: Path,
                mime_type: str,
                image_dir: Path,
                on_page: Callable[[int, int], None],
            ) -> tuple[PageText, ...]:
                name = engines.by_hash[hashlib.sha256(path.read_bytes()).hexdigest()]
                reader.text = f"{INVOICE_TEXT}\nFile {name}"
                return reader.read(path, mime_type, image_dir, on_page)

        class Extractor:
            def extract(
                self,
                doc_type: DocType,
                pages: tuple[PageText, ...],
                batch_currency: str,
                date_order: DateOrder | None,
            ) -> tuple[ExtractionResult, tuple[ExtractionAttempt, ...]]:
                engines.calls += 1
                name = pages[0].text.rsplit("File ", 1)[1]
                number, supplier, day, total = INVOICES[name]
                wrong = name == "invoices/b.pdf"
                values = {
                    "invoice_number": number,
                    "supplier_name": supplier,
                    "invoice_date": day,
                    "currency": "GBP",
                    "total": WRONG_TOTAL if wrong else total,
                }
                issues = {"total": "Not sure."} if wrong else None
                return record(values, field_issues=issues), (attempt(),)

            def needs_review(
                self, doc_type: DocType, result: ExtractionResult, threshold: float
            ) -> bool:
                return any(field.issue for field in result.fields)

        return Engines(Reader(), Extractor())


def write_dataset(root: Path) -> dict[str, bytes]:
    """A tiny dataset: four invoices (one a duplicate copy) and a listing paying two of them."""
    files = {name: pdf(width=200 + number) for number, name in enumerate(INVOICES)}
    files["listing.csv"] = LISTING
    for name, content in files.items():
        path = root / "documents" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def invoice(name: str) -> dict[str, Any]:
        number, supplier, day, total = INVOICES[name]
        values = {"invoice_number": number, "supplier_name": supplier, "invoice_date": day}
        return {
            "file": name,
            "doc_type": "INVOICE",
            "invoice": values | {"currency": "GBP", "total_minor": round(float(total) * 100)},
        }

    def line(key: str, day: str, amount: int, description: str) -> dict[str, Any]:
        return {
            "key": key,
            "txn_date": day,
            "direction": "DEBIT",
            "amount_minor": amount,
            "description": description,
        }

    truth = {
        "dataset_name": "documatch-test",
        "dataset_version": root.name,
        "batch": {"currency": "GBP", "period_start": "2026-03-01", "period_end": "2026-03-31"},
        "documents": [
            *(invoice(name) for name in INVOICES),
            {
                "file": "listing.csv",
                "doc_type": "TRANSACTION_LISTING",
                "transactions": [
                    line("L-1", "2026-03-10", 10000, "NORTHWIND SUPPLIES NW-1001"),
                    line("L-2", "2026-03-11", 25000, "CONTOSO TRADING CT-2002"),
                    line("L-3", "2026-03-12", 450, "COFFEE SHOP"),
                ],
            },
        ],
        "duplicate_pairs": [
            {"files": ["invoices/c.pdf", "invoices/c-copy.pdf"], "kind": "EXACT_RERENDER"}
        ],
        "payments": [
            {
                "key": "P-1",
                "transactions": ["L-1"],
                "kind": "EXACT",
                "allocations": [{"invoice": "invoices/a.pdf", "amount_minor": 10000}],
            },
            {
                "key": "P-2",
                "transactions": ["L-2"],
                "kind": "EXACT",
                "allocations": [{"invoice": "invoices/b.pdf", "amount_minor": 25000}],
            },
        ],
    }
    (root / "ground_truth.json").write_text(json.dumps(truth), "utf-8")
    return files


@pytest.fixture
def datasets(tmp_path: Path) -> tuple[Path, DatasetEngines]:
    base = tmp_path / "datasets"
    files = write_dataset(base / "v1")
    return base, DatasetEngines(files)


def check_metrics(found: dict[str, Any]) -> None:
    """What the stand-ins produce: every value right but b's total, which is flagged."""
    assert found["invoice_number"] == {"value": 1.0, "numerator": 4, "denominator": 4}
    assert found["total_amount"] == {"value": 0.75, "numerator": 3, "denominator": 4}
    assert found["invoice_date"]["numerator"] == 4
    assert found["supplier_name"]["numerator"] == 4
    assert found["review_usefulness"] == {"value": 1.0, "numerator": 1, "denominator": 1}
    duplicates = found["duplicates"]
    assert (duplicates["tp"], duplicates["fp"], duplicates["fn"]) == (1, 0, 0)
    # Counted after processing, before the listing's columns were confirmed.
    assert found["human_review"] == {
        "value": 0.4,
        "numerator": 2,
        "denominator": 5,
        "by_status": {"EXTRACTED": 3, "MAPPING_REQUIRED": 1, "NEEDS_REVIEW": 1},
    }
    # a matched automatically, b suggested; the copies of c have no payment and get none.
    assert found["matching"] == {
        "value": 1.0,
        "numerator": 4,
        "denominator": 4,
        "precision": 1.0,
        "recall": 1.0,
        "auto_precision": 1.0,
        "auto_pairs": 1,
        "wrong_auto_pairs": 0,
        "duplicate_mixups": 0,
        "partial_multi": 0,
    }


def test_run_evaluation_in_its_own_workspace(
    tmp_path: Path, datasets: tuple[Path, DatasetEngines], monkeypatch: pytest.MonkeyPatch
) -> None:
    base, engines = datasets
    workspaces = tmp_path / "temporary"
    workspaces.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(workspaces))
    data_dir = tmp_path / "data"
    settings = make_settings(data_dir, eval_dataset_dir=base)
    progress: list[float] = []

    result = run_evaluation(base / "v1", settings, engines.engines(), progress.append)

    check_metrics(result.scores.metrics_json())
    assert engines.calls == 4
    assert progress == sorted(progress)
    assert progress[-1] == 1.0
    assert result.dataset_name == "documatch-test"
    assert result.n_documents == 5
    assert result.model_name == "fake:1b"
    assert result.prompt_version == "invoice-v1"
    assert result.ocr_engine == "TESSERACT"
    assert result.mapping_confirmed_automatically is True
    assert result.mappings_confirmed == 1
    assert set(result.durations_seconds) == {"upload", "processing", "matching"}
    assert {"cpu", "ram_gb", "gpu", "os", "python", "ollama"} <= set(result.environment)
    # What else decides the outcome, so that a run can be repeated.
    environment = result.environment
    assert environment["dataset_manifest_sha256"] is None  # This dataset has no manifest.
    assert environment["matching_settings"]["auto_match_min_score"] == 85
    assert environment["ocr_primary"] == settings.ocr_primary.value
    assert environment["llm_timeout_seconds"] == settings.llm_timeout_seconds
    assert environment["llm_max_concurrency"] == settings.llm_max_concurrency
    assert result.invoices_without_payment == 2
    # The workspace is gone, and the application's data directory was never made.
    assert list(workspaces.iterdir()) == []
    assert not data_dir.exists()
    groups = {item.metric_group.value for item in result.scores.items}
    assert groups == {
        "INVOICE_NUMBER",
        "TOTAL_AMOUNT",
        "INVOICE_DATE",
        "SUPPLIER_NAME",
        "DUPLICATE_DETECTION",
        "TRANSACTION_MATCHING",
        "HUMAN_REVIEW",
    }
    wrong = [
        item
        for item in result.scores.items
        if item.metric_group.value == "TOTAL_AMOUNT" and item.outcome.value == "INCORRECT"
    ]
    assert [(item.item_key, item.expected, item.actual) for item in wrong] == [
        ("invoices/b.pdf", "250.00", WRONG_TOTAL)
    ]


def test_a_broken_dataset_stops_before_any_work(tmp_path: Path) -> None:
    (tmp_path / "v1").mkdir()
    data_dir = tmp_path / "data"
    with pytest.raises(DatasetError, match=r"ground_truth\.json is missing"):
        run_evaluation(tmp_path / "v1", make_settings(data_dir), fake_engines())
    assert not data_dir.exists()


# --- In the application ---


@pytest.fixture
def eval_env(make_env: MakeEnv, datasets: tuple[Path, DatasetEngines]) -> Env:
    base, engines = datasets
    env = make_env(eval_dataset_dir=base)
    use = engines.engines()

    def runner(
        folder: Path, settings: Settings, _: Engines, progress: Callable[[float], None]
    ) -> EvaluationResult:
        return run_evaluation(folder, settings, use, progress)

    env.services.evaluation.runner = runner
    return env


def test_runs_through_the_api(eval_env: Env) -> None:
    env = eval_env
    assert env.viewer.get("/evaluation/datasets").json() == [
        {"version": "v1", "documents": 5, "available": True}
    ]
    assert env.viewer.get("/evaluation/runs").json()["items"] == []
    assert_error(env.viewer.post("/evaluation/runs", json={}), 403, "FORBIDDEN")
    assert_error(env.reviewer.post("/evaluation/runs"), 403, "FORBIDDEN")

    response = env.admin.post("/evaluation/runs", json={"dataset_version": "v1"})
    assert response.status_code == 202, response.text
    started = response.json()
    assert started["status"] == "RUNNING"
    assert started["progress"] == 0
    assert started["metrics"] is None
    assert started["source"] == "APP"
    assert started["n_documents"] == 5
    assert_error(env.admin.post("/evaluation/runs"), 409, "JOB_ALREADY_RUNNING")
    assert env.viewer.get(f"/evaluation/runs/{started['id']}").json()["progress"] == 0

    assert env.services.evaluation.run_pending() is True
    assert env.services.evaluation.run_pending() is False
    run = env.viewer.get(f"/evaluation/runs/{started['id']}").json()
    assert run["status"] == "SUCCEEDED", run
    assert run["progress"] is None
    assert run["finished_at"] is not None
    assert run["prompt_version"] == "invoice-v1"
    assert run["environment"]["source"] == "APP"
    assert run["environment"]["mapping_confirmed_automatically"] is True
    check_metrics(run["metrics"])
    listed = env.viewer.get("/evaluation/runs").json()
    assert [item["id"] for item in listed["items"]] == [run["id"]]
    assert listed["items"][0]["metrics"] == run["metrics"]

    items = f"/evaluation/runs/{run['id']}/items"
    everything = env.viewer.get(items, params={"page_size": 200}).json()
    assert everything["total"] > 20
    failed = env.viewer.get(
        items, params={"outcome": ["INCORRECT", "FP", "FN", "NOT_FLAGGED"], "page_size": 200}
    ).json()["items"]
    assert failed
    assert {item["outcome"] for item in failed} <= {"INCORRECT", "FP", "FN", "NOT_FLAGGED"}
    totals = env.viewer.get(
        items,
        params={
            "metric_group": ["TOTAL_AMOUNT", "INVOICE_DATE"],
            "outcome": "INCORRECT",
        },
    ).json()["items"]
    assert [(item["metric_group"], item["item_key"], item["actual"]) for item in totals] == [
        ("TOTAL_AMOUNT", "invoices/b.pdf", WRONG_TOTAL)
    ]
    assert_error(env.viewer.get(items, params={"outcome": "MAYBE"}), 400, "VALIDATION_ERROR")
    assert_error(env.viewer.get("/evaluation/runs/999/items"), 404, "NOT_FOUND")
    assert_error(env.viewer.get("/evaluation/runs/999"), 404, "NOT_FOUND")

    with env.services.db.read() as session:
        entry = session.scalars(
            select(AuditEntry).where(AuditEntry.action == "EVALUATION_RUN")
        ).one()
        job = session.scalars(select(Job).where(Job.job_type == "RUN_EVALUATION")).one()
    assert (entry.actor_type, entry.entity_type, entry.entity_id) == ("USER", "eval_run", run["id"])
    assert json.loads(entry.metadata_json or "{}")["dataset_version"] == "v1"
    assert (job.status, job.batch_id, job.progress) == ("SUCCEEDED", None, 1)

    # Another run may start once the first has ended.
    assert env.admin.post("/evaluation/runs").status_code == 202


def test_a_missing_dataset_or_model_is_refused(eval_env: Env, datasets: tuple[Path, Any]) -> None:
    env = eval_env
    error = assert_error(
        env.admin.post("/evaluation/runs", json={"dataset_version": "v9"}),
        409,
        "INVALID_STATE_TRANSITION",
    )
    assert '"v9" does not exist' in error["message"]
    assert_error(
        env.admin.post("/evaluation/runs", json={"dataset_version": "../v1"}),
        400,
        "VALIDATION_ERROR",
    )
    for version in ("C:/x", "..", "/etc"):
        assert_error(
            env.admin.post("/evaluation/runs", json={"dataset_version": version}),
            400,
            "VALIDATION_ERROR",
        )
    env.services.evaluation.model_available = lambda: False
    error = assert_error(env.admin.post("/evaluation/runs"), 409, "INVALID_STATE_TRANSITION")
    assert "is not available" in error["message"]

    base, _ = datasets
    (base / "v1" / "ground_truth.json").unlink()
    error = assert_error(env.admin.post("/evaluation/runs"), 409, "INVALID_STATE_TRANSITION")
    assert "No evaluation dataset" in error["message"]
    assert env.viewer.get("/evaluation/datasets").json() == [
        {"version": "v1", "documents": 0, "available": False}
    ]
    assert env.viewer.get("/evaluation/runs").json()["total"] == 0


def test_a_dataset_problem_names_no_server_path(eval_env: Env, datasets: tuple[Path, Any]) -> None:
    base, _ = datasets
    (base / "v1" / "ground_truth.json").write_text("{not json", "utf-8")
    error = assert_error(
        eval_env.admin.post("/evaluation/runs", json={"dataset_version": "v1"}),
        409,
        "INVALID_STATE_TRANSITION",
    )
    assert "v1/ground_truth.json cannot be read" in error["message"]
    assert str(base) not in error["message"]
    assert base.as_posix() not in error["message"]


def test_a_failed_run_keeps_its_reason(eval_env: Env) -> None:
    env = eval_env

    def failing(*_: Any) -> EvaluationResult:
        raise EvaluationError("Matching did not finish.")

    env.services.evaluation.runner = failing
    run_id = env.admin.post("/evaluation/runs").json()["id"]
    env.services.evaluation.run_pending()
    run = env.viewer.get(f"/evaluation/runs/{run_id}").json()
    assert (run["status"], run["error_message"], run["metrics"]) == (
        "FAILED",
        "Matching did not finish.",
        None,
    )


def test_stopping_the_application_fails_the_run(eval_env: Env) -> None:
    env = eval_env
    service = env.services.evaluation

    def stopped_midway(
        folder: Path, settings: Settings, engines: Engines, progress: Callable[[float], None]
    ) -> EvaluationResult:
        progress(0.5)
        service.request_stop()
        progress(0.6)
        raise AssertionError("progress must raise once the application stops")

    service.runner = stopped_midway
    run_id = env.admin.post("/evaluation/runs").json()["id"]
    service.run_pending()
    run = env.viewer.get(f"/evaluation/runs/{run_id}").json()
    assert (run["status"], run["error_message"]) == ("FAILED", STOPPED_MESSAGE)


def test_a_run_cut_off_by_a_restart_is_failed(
    run_app: RunApp, eval_env: Env, tmp_path: Path, datasets: tuple[Path, Any]
) -> None:
    env = eval_env
    run_id = env.admin.post("/evaluation/runs").json()["id"]

    restarted = run_app(data_dir=tmp_path / "data", eval_dataset_dir=datasets[0])
    viewer = new_client(restarted)
    response = viewer.post(
        "/auth/login", json={"username": "viewer", "password": "correct horse battery"}
    )
    assert response.status_code == 200, response.text
    run = viewer.get(f"/evaluation/runs/{run_id}").json()
    assert (run["status"], run["error_message"]) == ("FAILED", STOPPED_MESSAGE)
    with Database(tmp_path / "data" / "app.db").read() as session:
        job = session.scalars(select(Job).where(Job.job_type == "RUN_EVALUATION")).one()
        assert (job.status, job.last_error) == ("FAILED", STOPPED_MESSAGE)
        actors = session.scalars(
            select(AuditEntry.actor_type).where(AuditEntry.action == "EVALUATION_RUN")
        ).all()
        assert actors == ["SYSTEM"]
    # Not repeated: nothing is left to run.
    assert restarted.state.container.evaluation.run_pending() is False


# --- Command line ---


def load_cli() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "run_eval", REPO_ROOT / "evaluation" / "run_eval.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_command_line(
    tmp_path: Path,
    datasets: tuple[Path, DatasetEngines],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    base, engines = datasets
    cli = load_cli()
    data_dir = tmp_path / "data"
    results = tmp_path / "results"
    monkeypatch.setattr(cli, "Settings", lambda: make_settings(data_dir, eval_dataset_dir=base))
    monkeypatch.setattr(cli, "prepare_engines", lambda _: engines.engines())
    monkeypatch.setattr(cli, "RESULTS_DIR", results)

    assert cli.main(["--no-store"]) == 0
    assert not data_dir.exists()
    written = sorted(path.name for path in results.iterdir())
    assert len(written) == 2
    assert written[0].endswith("-fake-1b.json")
    content = json.loads((results / written[0]).read_text("utf-8"))
    check_metrics(content["metrics"])
    assert content["environment"]["source"] == "CLI"
    assert content["run_id"] == written[0].removesuffix(".json")
    report = (results / written[1]).read_text("utf-8")
    for expected in (
        "Invoice number accuracy",
        "| 3 | 4 |",
        "invoices/b.pdf",
        "synthetic",
        "before any human correction, including its checks against the document text",
        "without a true payment: 2 of the 4 invoices",
        "the one with the lowest id",
        "Exact copies of an invoice count as separate invoices",
        "0 of the 0 per-invoice errors are a payment given to the other copy",
        "0 invoices are counted right although the same payment",
    ):
        assert expected in report
    output = capsys.readouterr().out
    assert "100 %" in output
    assert "75.0 %" in output

    assert cli.main(["--dataset-version", "v1"]) == 0
    with Database(data_dir / "app.db").read() as session:
        run = session.scalars(select(EvalRun)).one()
        assert run.status == "SUCCEEDED"
        assert json.loads(run.environment_json or "{}")["source"] == "CLI"
        assert session.scalars(select(EvalItem).where(EvalItem.eval_run_id == run.id)).first()
        assert session.scalars(
            select(AuditEntry.actor_type).where(AuditEntry.action == "EVALUATION_RUN")
        ).all() == ["SYSTEM"]

    assert cli.main(["--dataset-version", "v7"]) == 1
    assert "ground_truth.json is missing" in capsys.readouterr().out
    for version in ("../x", "C:/x", str(base / "v1")):
        assert cli.main(["--dataset-version", version]) == 1
        assert "is not a dataset version" in capsys.readouterr().out


def test_the_commit_is_taken_when_the_run_begins(
    tmp_path: Path, datasets: tuple[Path, DatasetEngines], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.evaluation import runner

    base, engines = datasets
    progress: list[float] = []
    monkeypatch.setattr(runner, "git_commit", lambda: "late" if progress else "early")
    result = run_evaluation(
        base / "v1", make_settings(tmp_path / "data"), engines.engines(), progress.append
    )
    assert result.git_commit == "early"
