import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from app.config import REPO_ROOT
from conftest import Env
from support import PASSWORD, audit_entries, chain_status, image, listed, make_settings


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / "scripts" / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_create_admin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    script = load("create_admin")
    monkeypatch.setattr(script, "Settings", lambda: make_settings(tmp_path / "data"))
    answers = {"Username: ": "owner", "Display name: ": "Olive"}
    monkeypatch.setattr("builtins.input", answers.__getitem__)

    monkeypatch.setattr(script.getpass, "getpass", lambda _: "short")
    assert script.main() == 1
    assert "password" in capsys.readouterr().out
    typed = iter([PASSWORD, PASSWORD + "x"])
    monkeypatch.setattr(script.getpass, "getpass", lambda _: next(typed))
    assert script.main() == 1
    assert "do not match" in capsys.readouterr().out

    monkeypatch.setattr(script.getpass, "getpass", lambda _: PASSWORD)
    assert script.main() == 0
    assert "'owner' created" in capsys.readouterr().out
    assert script.main() == 1
    assert "already exists" in capsys.readouterr().out


def test_check_env(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    script = load("check_env")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:9")
    assert script.main() in {0, 1}
    output = capsys.readouterr().out
    for name in ("Python", "Node.js", "Tesseract", "Ollama", "Free disk"):
        assert name in output


def test_check_env_needs_no_node_in_the_container(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    script = load("check_env")
    monkeypatch.setenv("DOCUMATCH_CONTAINER", "1")
    monkeypatch.setattr(script.shutil, "which", lambda _: None)
    assert script._check_tools() is (script.sys.version_info >= script.MIN_PYTHON)
    assert "not needed in the backend container" in capsys.readouterr().out


def test_seed_demo_loads_the_sample_data_once(
    env: Env, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    script = load("seed_demo")
    samples = script.sample_files()
    assert {path.suffix for path in samples} == {".pdf", ".jpg", ".xlsx"}
    monkeypatch.setattr(script, "Settings", lambda: make_settings(env.data_dir))
    db = env.services.db
    earlier = len(audit_entries(db))

    assert script.main([]) == 0
    assert f"Files queued for processing: {len(samples)}." in capsys.readouterr().out
    batches = listed(env.admin, "/batches")
    assert [(batch["name"], batch["currency"]) for batch in batches] == [("Demo", "USD")]
    documents = listed(env.admin, f"/batches/{batches[0]['id']}/documents")
    assert sorted(document["original_filename"] for document in documents) == [
        path.name for path in samples
    ]
    assert {document["status"] for document in documents} == {"QUEUED"}
    assert not list((env.data_dir / "tmp").iterdir())
    assert chain_status(db).valid
    admin_id = env.admin.get("/auth/me").json()["id"]
    assert {entry.actor_user_id for entry in audit_entries(db)[earlier:]} == {admin_id}

    # The running application picks the work up.
    assert env.run_jobs() == len(samples)

    assert script.main([]) == 0
    assert "already exists" in capsys.readouterr().out
    assert len(listed(env.admin, "/batches")) == 1


def test_seed_demo_needs_a_database_and_an_administrator(
    tmp_path: Path, env: Env, capsys: pytest.CaptureFixture[str]
) -> None:
    script = load("seed_demo")
    assert script.seed(make_settings(tmp_path / "empty")) == 1
    assert "Start the application first" in capsys.readouterr().out
    assert not (tmp_path / "empty").exists()

    assert script.seed(make_settings(env.data_dir), username="reviewer") == 1
    assert "no active administrator named 'reviewer'" in capsys.readouterr().out
    assert listed(env.admin, "/batches") == []


def test_seed_demo_reports_files_it_cannot_load(
    tmp_path: Path, env: Env, capsys: pytest.CaptureFixture[str]
) -> None:
    script = load("seed_demo")
    folder = tmp_path / "samples"
    folder.mkdir()
    (folder / "notes.txt").write_text("not a document")
    assert script.seed(make_settings(env.data_dir), "admin", folder) == 1
    assert "can be loaded. Nothing was changed" in capsys.readouterr().out
    assert listed(env.admin, "/batches") == []

    (folder / "scan.png").write_bytes(image())
    assert script.seed(make_settings(env.data_dir), "admin", folder) == 0
    output = capsys.readouterr().out
    assert "Files queued for processing: 1." in output
    assert "Not loaded: notes.txt" in output
