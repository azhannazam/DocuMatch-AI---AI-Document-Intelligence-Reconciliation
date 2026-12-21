"""Pure ASGI middleware. Starlette's BaseHTTPMiddleware would buffer streamed bodies."""

import logging
import re
import secrets
import time

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.errors import INTERNAL_ERROR_MESSAGE, ApiError, ErrorCode, error_response
from app.logging_config import request_id_var

logger = logging.getLogger("app.request")

SESSION_COOKIE_STATE = "session_cookie_header"

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_MAX_JSON_BYTES = 1024 * 1024
_UPLOAD_PATH = re.compile(r"/api/v1/batches/\d+/documents")

_DEFAULT_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
    "Cache-Control": "no-store",
}


class RequestContextMiddleware:
    """Outermost layer: request id, security headers, session cookie, access log, and the
    response for unexpected errors.
    """

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        request_id = secrets.token_hex(4)
        request_id_var.set(request_id)
        started = time.perf_counter()
        status = 0

        async def send_with_headers(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                for name, value in _DEFAULT_HEADERS.items():
                    headers.setdefault(name, value)
                cookie = scope.get("state", {}).get(SESSION_COOKIE_STATE)
                if cookie:
                    headers.append("Set-Cookie", cookie)
            await send(message)

        try:
            await self._app(scope, receive, send_with_headers)
        except Exception:
            logger.exception("unhandled_error", extra={"path": scope["path"]})
            if status:  # Too late for an error response; the server will drop the connection.
                raise
            response = error_response(ErrorCode.INTERNAL_ERROR, INTERNAL_ERROR_MESSAGE)
            await response(scope, receive, send_with_headers)
        finally:
            logger.info(
                "http_request",
                extra={
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )


class RequestGuardMiddleware:
    """Requires the CSRF header on writes and limits body sizes, before any routing."""

    def __init__(self, app: ASGIApp, max_upload_request_bytes: int) -> None:
        self._app = app
        self._max_upload_bytes = max_upload_request_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in _SAFE_METHODS:
            await self._app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        if headers.get("x-requested-with") != "documatch":
            response = error_response(
                ErrorCode.CSRF_HEADER_MISSING,
                "The header X-Requested-With: documatch is required.",
            )
            await response(scope, receive, send)
            return

        if _UPLOAD_PATH.fullmatch(scope["path"]):
            limit = self._max_upload_bytes
            too_large = ApiError(
                ErrorCode.FILE_TOO_LARGE,
                f"One request may contain at most {limit // (1024 * 1024)} MB. "
                "Upload fewer files at a time.",
            )
        else:
            limit = _MAX_JSON_BYTES
            too_large = ApiError(ErrorCode.VALIDATION_ERROR, "The request body is too large.")

        declared = headers.get("content-length", "")
        if declared.isdecimal() and int(declared) > limit:
            await error_response(too_large.code, too_large.message)(scope, receive, send)
            return
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:
                raise too_large
            return message

        await self._app(scope, limited_receive, send)
