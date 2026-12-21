import json
import logging
from pathlib import Path

from app.logging_config import JsonFormatter, configure_logging, request_id_var


def test_log_lines_are_json_with_context(tmp_path: Path) -> None:
    remove = configure_logging("INFO", tmp_path / "logs")
    token = request_id_var.set("abcd1234")
    try:
        logging.getLogger("app.test").info("document_uploaded", extra={"document_id": 5})
    finally:
        request_id_var.reset(token)
        remove()
    line = (tmp_path / "logs" / "app.log").read_text(encoding="utf-8").splitlines()[-1]
    entry = json.loads(line)
    assert entry.pop("ts").endswith("Z")
    assert entry == {
        "level": "INFO",
        "logger": "app.test",
        "request_id": "abcd1234",
        "event": "document_uploaded",
        "document_id": 5,
    }


def test_exceptions_are_included() -> None:
    try:
        int("boom")
    except ValueError as error:
        record = logging.LogRecord(
            "x", logging.ERROR, "", 0, "failed", None, (type(error), error, error.__traceback__)
        )
    assert "ValueError: invalid literal" in json.loads(JsonFormatter().format(record))["exception"]
