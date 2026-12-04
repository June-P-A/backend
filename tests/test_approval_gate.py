"""The Money Manager's changes wait for the user, using the real tool wiring (MCP tools, middleware, resume)."""

import pytest
from conftest import tool_call
from fastmcp import Context
from langchain.mcp import MCPAdapter
from langchain.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from test_agents import give

from june_backend.agent import run_config
from june_backend.agent.agents import ask_money_manager, build_coordinator, build_money_agent
from june_backend.agent.approvals import approval_part, pending, resume_command
from june_backend.agent.tools import allowed
from june_backend.mcp_server.core.confirm import confirm_destructive
from june_backend.mcp_server.core.factory import new_server
from june_backend.mcp_server.core.toolkit import Toolkit, ToolScopes
from june_backend.models.chat import Answer


@pytest.fixture
def effects():
    return {"read": 0, "recorded": 0, "updated": [], "deleted": 0}


@pytest.fixture
async def money_tools(effects):
    """Tools of each kind, built the way the finance server builds them."""
    server = new_server("finance", "test", secured=False)
    kit = Toolkit(server, ToolScopes(read="r", write="w", delete="d"), secured=False)

    @kit.read
    async def get_summary() -> str:
        effects["read"] += 1
        return "500"

    @kit.write
    async def record_transaction(title: str) -> str:
        effects["recorded"] += 1
        return f"recorded {title}"

    @kit.write
    async def update_transaction(amount: str) -> str:
        effects["updated"].append(amount)
        return f"updated to {amount}"

    @kit.destructive
    async def delete_transaction(ctx: Context) -> str:
        await confirm_destructive(ctx, "Delete Lunch (500)?")
        effects["deleted"] += 1
        return "deleted"

    async with MCPAdapter(server) as adapter:
        names = ["get_summary", "record_transaction", "update_transaction", "delete_transaction"]
        yield allowed(await adapter.list_tools(), names)


def world(monkeypatch, scripted, tools, *money_steps):
    """A coordinator that asks the Money Manager once, whose model does `money_steps` in order."""
    coordinator = scripted(
        AIMessage(content="", tool_calls=[tool_call("ask_money_manager", {"task": "do it"}, "c1")]),
        AIMessage(content="All settled."),
    )
    give(monkeypatch, coordinator=coordinator, money=scripted(*money_steps))
    return build_coordinator([ask_money_manager(build_money_agent(tools))], InMemorySaver())


def calls(name, args=None):
    return AIMessage(content="", tool_calls=[tool_call(name, args or {}, f"{name}-1")])


async def advance(agent, payload, config):
    async for _ in agent.astream(payload, config, stream_mode="updates", subgraphs=True, version="v2"):
        pass
    return await pending(agent, config)


async def start(agent, config):
    return await advance(agent, {"messages": [HumanMessage(content="go")]}, config)


async def answer(agent, config, waiting, **answers):
    resume = resume_command(waiting, {waiting[0].id: Answer(**answers)})
    return await advance(agent, resume, config)


async def final_text(agent, config):
    return (await agent.aget_state(config)).values["messages"][-1].text


async def test_changes_that_can_be_edited_wait_for_approval_and_then_run_once(monkeypatch, scripted, money_tools, effects):
    agent = world(monkeypatch, scripted, money_tools, calls("update_transaction", {"amount": "5"}), AIMessage(content="Done."))
    config = run_config("t")
    waiting = await start(agent, config)
    assert [approval_part(w)["data"]["kind"] for w in waiting] == ["action"]
    assert approval_part(waiting[0])["data"]["args"] == {"amount": "5"}
    assert effects["updated"] == []  # asked first

    assert await answer(agent, config, waiting, type="approve") == []
    assert effects["updated"] == ["5"]
    assert await final_text(agent, config) == "All settled."


async def test_the_user_can_change_what_is_done(monkeypatch, scripted, money_tools, effects):
    agent = world(monkeypatch, scripted, money_tools, calls("update_transaction", {"amount": "5"}), AIMessage(content="Done."))
    config = run_config("t")
    waiting = await start(agent, config)
    await answer(agent, config, waiting, type="edit", args={"amount": "7"})
    assert effects["updated"] == ["7"]


async def test_a_rejected_change_does_nothing_and_the_agent_is_told(monkeypatch, scripted, money_tools, effects):
    money = scripted(calls("update_transaction", {"amount": "5"}), AIMessage(content="The user said no."))
    coordinator = scripted(
        AIMessage(content="", tool_calls=[tool_call("ask_money_manager", {"task": "do it"}, "c1")]),
        AIMessage(content="Understood, nothing changed."),
    )
    give(monkeypatch, coordinator=coordinator, money=money)
    agent = build_coordinator([ask_money_manager(build_money_agent(money_tools))], InMemorySaver())
    config = run_config("t")
    waiting = await start(agent, config)
    await answer(agent, config, waiting, type="reject", message="wrong amount")
    assert effects["updated"] == []
    told = money.seen[-1][-1]
    assert told.status == "error" and "wrong amount" in told.text


async def test_deleting_asks_for_confirmation_and_runs_only_when_approved(monkeypatch, scripted, money_tools, effects):
    agent = world(monkeypatch, scripted, money_tools, calls("delete_transaction"), AIMessage(content="Deleted."))
    config = run_config("t")
    waiting = await start(agent, config)
    part = approval_part(waiting[0])["data"]
    assert (part["kind"], part["message"]) == ("confirm", "Delete Lunch (500)?")
    assert effects["deleted"] == 0
    assert await answer(agent, config, waiting, type="approve") == []
    assert effects["deleted"] == 1


async def test_declining_a_confirmation_deletes_nothing(monkeypatch, scripted, money_tools, effects):
    agent = world(monkeypatch, scripted, money_tools, calls("delete_transaction"), AIMessage(content="Cancelled."))
    config = run_config("t")
    waiting = await start(agent, config)
    assert await answer(agent, config, waiting, type="reject") == []
    assert effects["deleted"] == 0
    assert await final_text(agent, config) == "All settled."


async def test_reading_and_recording_need_no_approval(monkeypatch, scripted, money_tools, effects):
    agent = world(
        monkeypatch,
        scripted,
        money_tools,
        calls("get_summary"),
        calls("record_transaction", {"title": "Lunch"}),
        AIMessage(content="Done."),
    )
    assert await start(agent, run_config("t")) == []
    assert (effects["read"], effects["recorded"]) == (1, 1)


async def test_an_old_answer_cannot_be_used_twice(monkeypatch, scripted, money_tools, effects):
    agent = world(monkeypatch, scripted, money_tools, calls("update_transaction", {"amount": "5"}), AIMessage(content="Done."))
    config = run_config("t")
    waiting = await start(agent, config)
    await answer(agent, config, waiting, type="approve")
    with pytest.raises(Exception, match="Nothing is waiting"):
        resume_command(await pending(agent, config), {waiting[0].id: Answer(type="approve")})
    assert effects["updated"] == ["5"]
