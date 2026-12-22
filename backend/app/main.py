"""Application factory. Run with ``uvicorn app.main:app``."""

import logging
import signal
import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from types import FrameType

from fastapi import FastAPI

from app.api import docs
from app.api.v1 import (
    audit,
    auth,
    batches,
    documents,
    evaluation,
    exports,
    jobs,
    reconciliation,
    system,
    users,
)
from app.api.v1 import settings as settings_api
from app.config import Settings
from app.container import build_container
from app.errors import register_error_handlers
from app.logging_config import configure_logging
from app.middleware import RequestContextMiddleware, RequestGuardMiddleware
from app.schemas.system import ErrorEnvelope
from app.services.events import EventHub
from app.services.processing import Engines

logger = logging.getLogger(__name__)

API_PREFIX = "/api/v1"
# Caps one upload request at this many files of the maximum size. The web UI sends one each.
_FULL_SIZE_FILES_PER_REQUEST = 20
_MULTIPART_OVERHEAD_BYTES = 1024 * 1024
# SIGBREAK is Ctrl+Break on Windows.
_STOP_SIGNALS = [
    signal.Signals[name]
    for name in ("SIGINT", "SIGTERM", "SIGBREAK")
    if name in signal.Signals.__members__
]


@contextmanager
def _streams_end_on_signal(events: EventHub) -> Iterator[None]:
    """End event streams as soon as the server is told to stop.

    Uvicorn waits for open requests before it shuts the application down, and an event stream
    never finishes by itself.
    """
    if threading.current_thread() is not threading.main_thread():
        yield  # Signals only reach the main thread. This happens in tests.
        return
    previous = {number: signal.getsignal(number) for number in _STOP_SIGNALS}

    def stop(number: int, frame: FrameType | None) -> None:
        events.close()
        handler = previous[signal.Signals(number)]
        if callable(handler):
            handler(number, frame)

    try:
        for number, handler in previous.items():
            if callable(handler):
                signal.signal(number, stop)
        yield
    finally:
        for number, handler in previous.items():
            if callable(handler):
                signal.signal(number, handler)


def create_app(settings: Settings | None = None, engines: Engines | None = None) -> FastAPI:
    """Build an application. Nothing is written to disk until it starts. ``engines`` replaces OCR
    and the language model, for tests.
    """
    config = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        remove_logging = configure_logging(config.log_level, config.data_dir / "logs")
        try:
            container = build_container(config, engines)
            app.state.container = container
            container.start()
            logger.info("application_started")
            try:
                with _streams_end_on_signal(container.events):
                    yield
            finally:
                container.close()
                logger.info("application_stopped")
        finally:
            remove_logging()

    app = FastAPI(
        title="DocuMatch AI",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=f"{API_PREFIX}/openapi.json",
        redirect_slashes=False,
        responses={"4XX": {"model": ErrorEnvelope}, "5XX": {"model": ErrorEnvelope}},
    )
    register_error_handlers(app)
    # The last one added runs first.
    app.add_middleware(
        RequestGuardMiddleware,
        max_upload_request_bytes=_FULL_SIZE_FILES_PER_REQUEST * config.max_upload_bytes
        + _MULTIPART_OVERHEAD_BYTES,
    )
    app.add_middleware(RequestContextMiddleware)
    for router in (
        system.router,
        auth.router,
        users.router,
        batches.router,
        documents.router,
        jobs.router,
        reconciliation.router,
        settings_api.router,
        exports.router,
        audit.router,
        evaluation.router,
        docs.router,
    ):
        app.include_router(router, prefix=API_PREFIX)
    return app


app = create_app()
