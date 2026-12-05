"""Who may call the REST API: only June's own web app, which sends the shared service key with every request.

The web app checks the user's login itself and then calls this backend from its server, so browsers never talk
to the backend and it needs no public address. Written as plain ASGI middleware so streamed chat replies pass
through untouched.
"""

import hmac
import json
import logging
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from june_backend import config

logger = logging.getLogger(__name__)

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

HEADER = b"x-june-service-key"
_LOCAL_CLIENTS = {"127.0.0.1", "::1", "localhost"}


async def _error(send: Send, status: int, code: str, message: str) -> None:
    body = json.dumps({"error": {"code": code, "message": message, "fields": None}}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
        }
    )
    await send({"type": "http.response.body", "body": body})


def check_service_key(key: str | None, *, production: bool) -> None:
    """Refuse to start in production without a long enough key; in development, say what is missing."""
    if key and len(key) >= config.SERVICE_KEY_MIN_LENGTH:
        return
    problem = (
        f"JUNE_SERVICE_KEY must be at least {config.SERVICE_KEY_MIN_LENGTH} characters"
        if key
        else "JUNE_SERVICE_KEY is not set"
    )
    if production:
        raise RuntimeError(f"{problem}. Without it anyone who can reach the backend can read and change everything.")
    logger.warning("%s: the API only answers requests from this computer.", problem)


class ServiceKeyMiddleware:
    """`/api/*` requests need the `X-June-Service-Key` header. Without a key set (development only), requests
    from this computer are let through and everything else is refused."""

    def __init__(self, app: ASGIApp, key: str | None) -> None:
        self.app = app
        self._key = key.encode() if key and len(key) >= config.SERVICE_KEY_MIN_LENGTH else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":
            # No WebSocket routes exist; close any attempt rather than let it skip the key check.
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return
        if self._key is not None:
            given = dict(scope.get("headers") or []).get(HEADER, b"")
            allowed = hmac.compare_digest(given, self._key)
        else:
            allowed = (scope.get("client") or ("", 0))[0] in _LOCAL_CLIENTS
        if not allowed:
            logger.warning("Refused a request to %s without a valid service key", scope["path"])
            await _error(send, 401, "unauthorized", "This API only answers June's own web app.")
            return
        await self.app(scope, receive, send)


class _TooLarge(Exception):
    pass


class BodySizeLimitMiddleware:
    """Refuses request bodies larger than `limit` bytes with 413, whether or not they say their size."""

    def __init__(self, app: ASGIApp, limit: int) -> None:
        self.app = app
        self._limit = limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > self._limit:
            await _error(send, 413, "too_large", "That request is too large.")
            return

        received = 0
        started = False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self._limit:
                    raise _TooLarge
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except _TooLarge:
            if not started:
                await _error(send, 413, "too_large", "That request is too large.")
