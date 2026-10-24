"""Turns everything a tool can raise into a short, safe message the model can act on.

FastMCP hides the details of unexpected exceptions, but it does so before middleware runs, so
the original exception type is already gone by then. Tools are therefore wrapped with `guarded`,
which maps errors inside the tool; the middleware only cleans up argument-validation errors,
which FastMCP raises outside the tool.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from functools import wraps
from typing import Any

from fastmcp.exceptions import ToolError
from fastmcp.exceptions import ValidationError as ArgumentError
from fastmcp.server.middleware import Middleware, MiddlewareContext
from fastmcp.server.middleware.rate_limiting import RateLimitError
from pydantic import ValidationError
from pymongo.errors import PyMongoError

from june_backend.exceptions import DomainError, validation_fields
from june_backend.mcp_server.core.confirm import NeedsConfirmation

logger = logging.getLogger(__name__)

TOOL_TIMEOUT_SECONDS = 15
# Tools that wait for a person to confirm get longer; the limit still stops a stuck connection.
CONFIRM_TIMEOUT_SECONDS = 300
_FIND_IDS_HINT = "Use the list or search tools to find valid ids."
_UNAVAILABLE = "The database is temporarily unavailable. Try again shortly."
_TIMEOUT = "The request took too long. Nothing may have been saved; check before retrying."
_RATE_LIMITED = "Too many requests. Wait a few seconds and try again."
_INTERNAL = "Something went wrong. If this was a change, check the current data before retrying."


def _invalid_fields(exc: ValidationError) -> ToolError:
    fields = "; ".join(f"{item['field']}: {item['message']}" for item in validation_fields(exc.errors()))
    return ToolError(f"Invalid input - {fields}")


def to_tool_error(exc: Exception, tool: str) -> ToolError:
    """Map an exception to the message the model sees. Unknown errors are logged, never shown."""
    if isinstance(exc, ToolError):
        return exc
    if isinstance(exc, DomainError):
        message = exc.message if exc.message.endswith((".", "!", "?")) else f"{exc.message}."
        hint = f" {_FIND_IDS_HINT}" if exc.status_code == 404 else ""
        return ToolError(f"{message}{hint}")
    if isinstance(exc, ValidationError):
        return _invalid_fields(exc)
    if isinstance(exc, TimeoutError):
        logger.warning("MCP tool %s timed out", tool)
        return ToolError(_TIMEOUT)
    if isinstance(exc, PyMongoError):
        logger.exception("MCP tool %s hit a database error", tool, exc_info=exc)
        return ToolError(_UNAVAILABLE)
    logger.exception("MCP tool %s failed", tool, exc_info=exc)
    return ToolError(_INTERNAL)


def guarded[**P](
    timeout: float = TOOL_TIMEOUT_SECONDS,
) -> Callable[[Callable[P, Awaitable[Any]]], Callable[P, Awaitable[Any]]]:
    """Wrap a tool body so every failure becomes a safe `ToolError` and slow calls time out."""

    def decorate(tool: Callable[P, Awaitable[Any]]) -> Callable[P, Awaitable[Any]]:
        @wraps(tool)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> Any:
            try:
                async with asyncio.timeout(timeout):
                    return await tool(*args, **kwargs)
            except NeedsConfirmation as pending:
                # Newer MCP clients answer confirmations by retrying the call, so hand the ask back.
                return pending.result
            except Exception as exc:
                raise to_tool_error(exc, tool.__name__) from None

        return wrapper

    return decorate


class ToolErrorMiddleware(Middleware):
    """Replaces FastMCP errors raised outside the tool body: argument validation (whose text echoes the
    rejected input values) and rate limiting."""

    async def on_call_tool(self, context: MiddlewareContext, call_next: Callable[..., Awaitable[Any]]) -> Any:
        try:
            return await call_next(context)
        except RateLimitError:
            raise ToolError(_RATE_LIMITED) from None
        except ArgumentError as exc:
            if isinstance(exc.__cause__, ValidationError):
                raise _invalid_fields(exc.__cause__) from None
            raise ToolError("Invalid input.") from None
