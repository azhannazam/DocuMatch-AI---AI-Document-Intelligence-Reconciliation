import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

from app.pipelines import ocr

SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"


@pytest.fixture
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("download_models", SCRIPTS / "download_models.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    path = list(sys.path)
    spec.loader.exec_module(module)
    sys.path[:] = path
    return module


def test_nothing_to_do(
    script: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(ocr, "paddle_models_present", lambda: True)
    monkeypatch.setattr(script, "_download", lambda: pytest.fail("downloaded again"))
    assert script.main() == 0
    assert "ollama pull" in capsys.readouterr().out


def test_paddle_is_not_installed(script: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ocr, "paddle_models_present", lambda: False)
    monkeypatch.setattr(script.importlib.util, "find_spec", lambda _: None)
    assert script.main() == 1


@pytest.mark.parametrize(("arrives", "code"), [(True, 0), (False, 1), (None, 1)])
def test_download(
    script: ModuleType, monkeypatch: pytest.MonkeyPatch, arrives: bool | None, code: int
) -> None:
    present = [False]

    def download() -> None:
        if arrives is None:
            raise OSError("no network")
        present[0] = arrives

    monkeypatch.setattr(ocr, "paddle_models_present", lambda: present[0])
    monkeypatch.setattr(script.importlib.util, "find_spec", lambda _: object())
    monkeypatch.setattr(script, "_download", download)
    assert script.main() == code
