import logging
from collections.abc import Iterable, Mapping
from typing import Any, ClassVar

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pymongo.errors import PyMongoError

logger = logging.getLogger(__name__)

# Locations FastAPI prefixes to validation errors; they mean nothing to API clients.
_REQUEST_PARTS = {"body", "query", "path", "header", "cookie"}
_UNAVAILABLE_MESSAGE = "The service is temporarily unavailable. Please try again shortly."
_INTERNAL_MESSAGE = "Something went wrong on our side. Please try again."


class DomainError(Exception):
    """Base for errors raised by the service/repository layers and mapped to HTTP responses.

    The message is shown to end users, so it must be safe and written for them.
    `field` names the request field the error is about, when there is one.
    """

    status_code: ClassVar[int] = 500
    code: ClassVar[str] = "domain_error"

    def __init__(self, message: str, *, field: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.field = field


class NotFoundError(DomainError):
    status_code = 404
    code = "not_found"


class ConflictError(DomainError):
    status_code = 409
    code = "conflict"


class BusinessRuleError(DomainError):
    status_code = 422
    code = "business_rule"


def _error_response(
    status_code: int, code: str, message: str, fields: list[dict[str, str]] | None = None
) -> JSONResponse:
    body: dict[str, Any] = {"error": {"code": code, "message": message, "fields": fields}}
    return JSONResponse(status_code=status_code, content=jsonable_encoder(body))


def _field_path(location: tuple[Any, ...]) -> str:
    parts = [str(part) for part in location]
    if parts and parts[0] in _REQUEST_PARTS:
        parts = parts[1:]
    return ".".join(parts) or "request"


def _clean_message(message: str) -> str:
    return message.removeprefix("Value error, ").removeprefix("Assertion failed, ")


async def _handle_domain_error(_: Request, exc: DomainError) -> JSONResponse:
    fields = [{"field": exc.field, "message": exc.message}] if exc.field else None
    return _error_response(exc.status_code, exc.code, exc.message, fields)


def validation_fields(errors: Iterable[Mapping[str, Any]]) -> list[dict[str, str]]:
    """Turn Pydantic/FastAPI validation errors into `{field, message}` pairs without the input values."""
    return [
        {"field": _field_path(error["loc"]), "message": _clean_message(error["msg"])}
        for error in errors
    ]


async def _handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    return _error_response(422, "validation_error", "Some fields are invalid.", validation_fields(exc.errors()))


async def _handle_database_error(request: Request, exc: PyMongoError) -> JSONResponse:
    logger.exception("Database error on %s %s", request.method, request.url.path, exc_info=exc)
    return _error_response(503, "service_unavailable", _UNAVAILABLE_MESSAGE)


async def _handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
    return _error_response(500, "internal_error", _INTERNAL_MESSAGE)


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(DomainError, _handle_domain_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(PyMongoError, _handle_database_error)
    app.add_exception_handler(Exception, _handle_unexpected_error)
