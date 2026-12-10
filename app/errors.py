"""One error shape for every failure: {"error": {"code", "message", "details"}}.
Status codes are how machines read us; the message is how humans do."""
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.responses import CanonicalJSONResponse

log = logging.getLogger("app.errors")


class ApiError(Exception):
    status = 400
    code = "bad_request"

    def __init__(self, message: str, *, details: dict | None = None,
                 headers: dict | None = None, status: int | None = None, code: str | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}
        self.headers = headers or {}
        if status is not None:
            self.status = status
        if code is not None:
            self.code = code


class Unauthorized(ApiError):
    status, code = 401, "unauthorized"


class PaymentRequired(ApiError):
    status, code = 402, "payment_required"


class Conflict(ApiError):
    status, code = 409, "conflict"


class IdempotencyConflict(ApiError):
    status, code = 422, "idempotency_key_reused"


class QuotaExceeded(ApiError):
    status, code = 429, "quota_exceeded"


class ServiceUnavailable(ApiError):
    status, code = 503, "not_configured"


def error_body(code: str, message: str, details: dict | list | None = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details or {}}}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError):
        return CanonicalJSONResponse(error_body(exc.code, exc.message, exc.details),
                                     status_code=exc.status, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        # Only plain strings go out: pydantic's raw errors can hold non-JSON objects.
        problems = [{"field": ".".join(str(p) for p in e.get("loc", ())), "message": e.get("msg", "")}
                    for e in exc.errors()]
        return CanonicalJSONResponse(error_body("validation_error", "Request body or headers are invalid.", problems),
                                     status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        return CanonicalJSONResponse(error_body("http_error", str(exc.detail)),
                                     status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception):
        log.exception("unhandled error: %s", type(exc).__name__)
        return CanonicalJSONResponse(error_body("internal_error", "Something went wrong on our side."),
                                     status_code=500)
