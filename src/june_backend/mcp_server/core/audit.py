import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from fastmcp.server.dependencies import get_access_token
from fastmcp.server.middleware import Middleware, MiddlewareContext

logger = logging.getLogger("june_backend.mcp_audit")


class AuditMiddleware(Middleware):
    """Logs who called which tool and whether it worked. Arguments and results are never logged."""

    async def on_call_tool(self, context: MiddlewareContext, call_next: Callable[..., Awaitable[Any]]) -> Any:
        token = get_access_token()
        caller = token.client_id if token else "in-process"
        started = time.perf_counter()
        outcome = "ok"
        try:
            return await call_next(context)
        except Exception:
            outcome = "error"
            raise
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "tool=%s caller=%s outcome=%s duration_ms=%.0f",
                context.message.name,
                caller,
                outcome,
                elapsed_ms,
            )
