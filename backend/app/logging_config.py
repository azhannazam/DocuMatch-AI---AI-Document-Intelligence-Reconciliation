"""Structured logging: one JSON object per line, to stdout and a rotating file.

Log calls name an event and pass identifiers through ``extra``. Never log document contents,
extracted values, filenames or credentials.
"""

import json
import logging
import sys
from collections.abc import Callable
from contextvars import ContextVar
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

request_id_var: ContextVar[str] = ContextVar("request_id", default="")

_CONTEXT_FIELDS = (
    "job_id",
    "batch_id",
    "document_id",
    "user_id",
    "method",
    "path",
    "status",
    "code",
    "count",
    "attempt",
    "error_type",
    "stack",
    "duration_ms",
)
_MAX_LOG_BYTES = 10 * 1024 * 1024
_BACKUP_COUNT = 5


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id_var.get() or None,
            "event": record.getMessage(),
        }
        entry.update(
            {name: getattr(record, name) for name in _CONTEXT_FIELDS if hasattr(record, name)}
        )
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def configure_logging(level: str, log_dir: Path) -> Callable[[], None]:
    """Install the handlers and return a function that removes them again."""
    log_dir.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.StreamHandler(sys.stdout),
        RotatingFileHandler(
            log_dir / "app.log",
            maxBytes=_MAX_LOG_BYTES,
            backupCount=_BACKUP_COUNT,
            encoding="utf-8",
        ),
    ]
    root = logging.getLogger()
    root.setLevel(level)
    for handler in handlers:
        handler.setFormatter(JsonFormatter())
        root.addHandler(handler)

    # Route Uvicorn through the same handlers. Its access log is replaced by our own, which has
    # request ids and omits query strings.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = name != "uvicorn.access"
    for name in ("httpx", "httpx2", "httpcore", "alembic", "PIL"):
        logging.getLogger(name).setLevel(logging.WARNING)

    def remove() -> None:
        for handler in handlers:
            root.removeHandler(handler)
            handler.close()

    return remove
