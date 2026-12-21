"""Application factory. Run with ``uvicorn app.main:app``."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import docs
from app.api.v1 import auth, batches, documents, system, users
from app.config import Settings
from app.container import build_container
from app.errors import register_error_handlers
from app.logging_config import configure_logging
from app.middleware import RequestContextMiddleware, RequestGuardMiddleware
from app.schemas.system import ErrorEnvelope

logger = logging.getLogger(__name__)

API_PREFIX = "/api/v1"
# Caps one upload request at this many files of the maximum size. The web UI sends one each.
_FULL_SIZE_FILES_PER_REQUEST = 20
_MULTIPART_OVERHEAD_BYTES = 1024 * 1024


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build an application. Nothing is written to disk until it starts."""
    config = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        remove_logging = configure_logging(config.log_level, config.data_dir / "logs")
        try:
            container = build_container(config)
            app.state.container = container
            logger.info("application_started")
            try:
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
        docs.router,
    ):
        app.include_router(router, prefix=API_PREFIX)
    return app


app = create_app()
