"""Error codes and the single error envelope used by every response."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect

from app.logging_config import request_id_var


class ErrorCode(StrEnum):
    VALIDATION_ERROR = "VALIDATION_ERROR"
    UNSUPPORTED_FILE_TYPE = "UNSUPPORTED_FILE_TYPE"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    TOO_MANY_PAGES = "TOO_MANY_PAGES"
    TOO_MANY_FILES = "TOO_MANY_FILES"
    CORRUPT_FILE = "CORRUPT_FILE"
    NOT_AUTHENTICATED = "NOT_AUTHENTICATED"
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS"
    FORBIDDEN = "FORBIDDEN"
    CSRF_HEADER_MISSING = "CSRF_HEADER_MISSING"
    NOT_FOUND = "NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    DUPLICATE_UPLOAD = "DUPLICATE_UPLOAD"
    BATCH_CLOSED = "BATCH_CLOSED"
    INVALID_STATE_TRANSITION = "INVALID_STATE_TRANSITION"
    OVER_ALLOCATION = "OVER_ALLOCATION"
    JOB_ALREADY_RUNNING = "JOB_ALREADY_RUNNING"
    OPEN_EXCEPTIONS = "OPEN_EXCEPTIONS"
    RULE_VIOLATION_REQUIRES_JUSTIFICATION = "RULE_VIOLATION_REQUIRES_JUSTIFICATION"
    SETUP_ALREADY_COMPLETE = "SETUP_ALREADY_COMPLETE"
    USERNAME_TAKEN = "USERNAME_TAKEN"
    RATE_LIMITED = "RATE_LIMITED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


HTTP_STATUS: Mapping[ErrorCode, int] = {
    ErrorCode.VALIDATION_ERROR: 400,
    ErrorCode.UNSUPPORTED_FILE_TYPE: 400,
    ErrorCode.FILE_TOO_LARGE: 400,
    ErrorCode.TOO_MANY_PAGES: 400,
    ErrorCode.TOO_MANY_FILES: 400,
    ErrorCode.CORRUPT_FILE: 400,
    ErrorCode.NOT_AUTHENTICATED: 401,
    ErrorCode.INVALID_CREDENTIALS: 401,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.CSRF_HEADER_MISSING: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.METHOD_NOT_ALLOWED: 405,
    ErrorCode.DUPLICATE_UPLOAD: 409,
    ErrorCode.BATCH_CLOSED: 409,
    ErrorCode.INVALID_STATE_TRANSITION: 409,
    ErrorCode.OVER_ALLOCATION: 409,
    ErrorCode.JOB_ALREADY_RUNNING: 409,
    ErrorCode.OPEN_EXCEPTIONS: 409,
    ErrorCode.RULE_VIOLATION_REQUIRES_JUSTIFICATION: 422,
    ErrorCode.SETUP_ALREADY_COMPLETE: 409,
    ErrorCode.USERNAME_TAKEN: 409,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.INTERNAL_ERROR: 500,
}

INTERNAL_ERROR_MESSAGE = "Something went wrong. Quote the request id if you report this."


@dataclass(frozen=True, slots=True)
class ErrorDetail:
    field: str
    issue: str


class ApiError(Exception):
    """An expected failure that is reported to the client."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        details: Sequence[ErrorDetail] = (),
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers


def not_found(what: str) -> ApiError:
    return ApiError(ErrorCode.NOT_FOUND, f"{what} not found.")


def invalid_field(field: str, issue: str) -> ApiError:
    return ApiError(
        ErrorCode.VALIDATION_ERROR, "Some fields are not valid.", [ErrorDetail(field, issue)]
    )


def error_response(
    code: ErrorCode,
    message: str,
    details: Sequence[ErrorDetail] = (),
    *,
    status: int | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        {
            "error": {
                "code": code.value,
                "message": message,
                "details": [{"field": d.field, "issue": d.issue} for d in details],
                "request_id": request_id_var.get(),
            }
        },
        status_code=status or HTTP_STATUS[code],
        headers=headers,
    )


def _on_api_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiError)  # noqa: S101 - narrows the type for mypy
    return error_response(exc.code, exc.message, exc.details, headers=exc.headers)


def _on_validation_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101
    details = []
    for error in exc.errors():
        # The first element is where the value came from (body, query, path). Integers are
        # list indexes or, for malformed JSON, character offsets.
        path = [part for part in error["loc"][1:] if isinstance(part, str)]
        issue = "is not valid JSON" if error["type"] == "json_invalid" else str(error["msg"])
        details.append(
            ErrorDetail(".".join(path) or str(error["loc"][0]), issue.removeprefix("Value error, "))
        )
    return error_response(ErrorCode.VALIDATION_ERROR, "Some fields are not valid.", details)


def _on_http_exception(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, HTTPException)  # noqa: S101
    code, message = {
        401: (ErrorCode.NOT_AUTHENTICATED, "Please log in."),
        403: (ErrorCode.FORBIDDEN, "You do not have permission to do this."),
        404: (ErrorCode.NOT_FOUND, "Not found."),
        405: (ErrorCode.METHOD_NOT_ALLOWED, "This method is not supported here."),
    }.get(exc.status_code, (ErrorCode.VALIDATION_ERROR, "The request could not be read."))
    return error_response(code, message, status=exc.status_code, headers=exc.headers)


def _on_disconnect(_: Request, __: Exception) -> JSONResponse:
    return error_response(ErrorCode.VALIDATION_ERROR, "The client closed the connection.")


def register_error_handlers(app: FastAPI) -> None:
    """Unexpected exceptions are handled by ``RequestContextMiddleware`` instead."""
    app.add_exception_handler(ApiError, _on_api_error)
    app.add_exception_handler(RequestValidationError, _on_validation_error)
    app.add_exception_handler(HTTPException, _on_http_exception)
    app.add_exception_handler(ClientDisconnect, _on_disconnect)
