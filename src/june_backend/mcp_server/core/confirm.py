"""Human confirmation for destructive tools. It fails closed: no clear "yes", no action.

MCP clients ask for confirmation in two ways. Older ones answer a question the server sends mid-call
(`ctx.elicit`). Clients on the 2026-07-28 protocol have no such back-channel, so the server returns an
`InputRequiredResult` and the client retries the call with the answer attached.
"""

import hashlib

from fastmcp import Context
from fastmcp.exceptions import ToolError
from fastmcp.server.context import MODERN_PROTOCOL_VERSIONS
from mcp import types as mt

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


def _fingerprint(message: str) -> str:
    return hashlib.sha256(message.encode()).hexdigest()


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
                    request_state=_fingerprint(message),
                )
            )
        approved = (
            isinstance(answer, mt.ElicitResult)
            and answer.action == "accept"
            and (answer.content or {}).get(_ANSWER) is True
            and ctx.request_state == _fingerprint(message)
        )
    else:
        try:
            result = await ctx.elicit(message, response_type=bool)
        except Exception:
            raise ToolError(_UNSUPPORTED) from None
        approved = getattr(result, "data", None) is True

    if not approved:
        raise ToolError(_CANCELLED)
