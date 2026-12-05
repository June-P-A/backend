"""A destructive MCP tool only runs after a "yes" to a question this server really asked, once."""

from types import SimpleNamespace

import pytest
from fastmcp.exceptions import ToolError
from fastmcp.server.context import MODERN_PROTOCOL_VERSIONS
from mcp import types as mt

from june_backend.mcp_server.core import confirm

MESSAGE = "Delete transaction 42?"


def modern(answer=None, state=None):
    version = next(iter(MODERN_PROTOCOL_VERSIONS))
    return SimpleNamespace(
        request_context=SimpleNamespace(protocol_version=version), input_responses=answer, request_state=state
    )


def yes():
    return {"confirm": mt.ElicitResult(action="accept", content={"confirm": True})}


async def asked_state() -> str:
    with pytest.raises(confirm.NeedsConfirmation) as asked:
        await confirm.confirm_destructive(modern(), MESSAGE)
    return asked.value.result.request_state


async def test_a_yes_to_the_question_asked_goes_ahead_once():
    state = await asked_state()
    await confirm.confirm_destructive(modern(yes(), state), MESSAGE)
    with pytest.raises(ToolError):
        await confirm.confirm_destructive(modern(yes(), state), MESSAGE)  # replayed


async def test_a_state_the_client_made_up_is_refused():
    import hashlib

    forged = hashlib.sha256(MESSAGE.encode()).hexdigest()
    with pytest.raises(ToolError):
        await confirm.confirm_destructive(modern(yes(), forged), MESSAGE)


async def test_a_yes_for_another_message_is_refused():
    state = await asked_state()
    with pytest.raises(ToolError):
        await confirm.confirm_destructive(modern(yes(), state), "Delete transaction 43?")


def test_an_expired_question_is_refused():
    state = confirm._issue_state(MESSAGE, now=1000.0)
    assert not confirm._redeem_state(state, MESSAGE, now=1000.0 + confirm._STATE_TTL_SECONDS + 1)
