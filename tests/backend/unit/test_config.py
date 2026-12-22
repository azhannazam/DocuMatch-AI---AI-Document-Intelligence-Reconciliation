from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import REPO_ROOT, Settings


def test_env_file_is_in_the_repository_root() -> None:
    assert Settings.model_config["env_file"] == REPO_ROOT / ".env"
    assert (REPO_ROOT / ".env.example").is_file()


def test_example_file_is_valid(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("DATA_DIR", "SESSION_SECRET", "LOG_LEVEL"):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(_env_file=REPO_ROOT / ".env.example")
    assert settings.data_dir == REPO_ROOT / "data"
    assert settings.session_secret is None
    assert settings.max_upload_bytes == 25 * 1024 * 1024


def test_relative_data_dir_ignores_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATA_DIR", "./elsewhere")
    assert Settings(_env_file=None).data_dir == REPO_ROOT / "elsewhere"
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "absolute"))
    assert Settings(_env_file=None).data_dir == tmp_path / "absolute"


def test_log_level_ignores_case() -> None:
    assert Settings(_env_file=None, log_level="debug").log_level == "DEBUG"  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "values",
    [
        {"session_secret": "short"},
        {"max_upload_mb": 0},
        {"session_idle_hours": 0},
        {"ollama_base_url": "file:///etc/passwd"},
        {"log_level": "LOUD"},
    ],
)
def test_invalid_values_are_rejected(values: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)


def test_a_refused_secret_is_not_repeated_in_the_error() -> None:
    secret = "too-short-but-private"
    with pytest.raises(ValidationError) as caught:
        Settings(_env_file=None, session_secret=secret)
    assert secret not in str(caught.value)
