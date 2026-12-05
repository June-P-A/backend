"""Human confirmation for destructive tools. It fails closed: no clear "yes", no action.

MCP clients ask for confirmation in two ways. Older ones answer a question the server sends mid-call
(`ctx.elicit`). Clients on the 2026-07-28 protocol have no such back-channel, so the server returns an
`InputRequiredResult` and the client retries the call with the answer attached.
"""

import hashlib
import hmac
import secrets
import time

from fastmcp import Context
from fastmcp.exceptions import ToolError
from fastmcp.server.context import MODERN_PROTOCOL_VERSIONS
from mcp import types as mt

from june_backend import config

_ANSWER = "confirm"
_CANCELLED = "Cancelled by the user. Nothing was changed."
_UNSUPPORTED = "This client can't ask for confirmation, so this action is disabled."


class NeedsConfirmation(Exception):
    """Carries the question back to a client that answers by retrying the call."""

    def __init__(self, result: mt.InputRequiredResult) -> None:
        super().__init__("confirmation required")
        self.result = result


def _is_modern(ctx: Context) -> bool:
    request = ctx.request_context
    return request is not None and request.protocol_version in MODERN_PROTOCOL_VERSIONS


# How long a question may wait for its answer.
_STATE_TTL_SECONDS = 300
# Signs each question's state, so an answer only counts for a question this server really asked. Derived from
# the MCP key when there is one, so every server instance agrees; otherwise random for this process.
_SIGNING_KEY = (
    hashlib.sha256(b"june-mcp-confirm:" + config.MCP_API_KEY.encode()).digest()
    if config.MCP_API_KEY
    else secrets.token_bytes(32)
)
# Questions already answered (nonce -> expiry), so one "yes" can't be replayed.
_used: dict[str, float] = {}


def _signature(nonce: str, expires: int, message: str) -> str:
    data = f"{nonce}.{expires}.".encode() + hashlib.sha256(message.encode()).digest()
    return hmac.new(_SIGNING_KEY, data, hashlib.sha256).hexdigest()


def _issue_state(message: str, now: float | None = None) -> str:
    nonce = secrets.token_urlsafe(16)
    expires = int((now or time.time()) + _STATE_TTL_SECONDS)
    return f"{nonce}.{expires}.{_signature(nonce, expires, message)}"


def _redeem_state(state: str | None, message: str, now: float | None = None) -> bool:
    """True once for a state this server issued for `message`, before it expires."""
    now = now or time.time()
    for nonce, expiry in list(_used.items()):
        if expiry < now:
            del _used[nonce]
    try:
        nonce, expires_text, signature = (state or "").split(".")
        expires = int(expires_text)
    except ValueError:
        return False
    if expires < now or nonce in _used:
        return False
    if not hmac.compare_digest(signature, _signature(nonce, expires, message)):
        return False
    _used[nonce] = expires
    return True


def _question(message: str) -> mt.ElicitRequest:
    schema = {
        "type": "object",
        "properties": {_ANSWER: {"type": "boolean", "title": "Confirm"}},
        "required": [_ANSWER],
    }
    return mt.ElicitRequest(params=mt.ElicitRequestFormParams(message=message, requestedSchema=schema))


async def confirm_destructive(ctx: Context, message: str) -> None:
    """Return only when the user explicitly approved `message`; otherwise raise `ToolError`.

    `message` must name exactly what will change: on a retry the answer only counts if it was given
    for the same message, so a client can't swap in a different target after the user said yes.
    """
    if _is_modern(ctx):
        answers = ctx.input_responses
        answer = answers.get(_ANSWER) if answers else None
        if answer is None:
            raise NeedsConfirmation(
                mt.InputRequiredResult(
                    input_requests={_ANSWER: _question(message)},
                    request_state=_issue_state(message),
                )
            )
        approved = (
            isinstance(answer, mt.ElicitResult)
            and answer.action == "accept"
            and (answer.content or {}).get(_ANSWER) is True
            and _redeem_state(ctx.request_state, message)
        )
    else:
        try:
            result = await ctx.elicit(message, response_type=bool)
        except Exception:
            raise ToolError(_UNSUPPORTED) from None
        approved = getattr(result, "data", None) is True

    if not approved:
        raise ToolError(_CANCELLED)
