import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

from app.config import REPO_ROOT
from support import PASSWORD, make_settings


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
