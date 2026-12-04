from datetime import datetime

import pytest
from conftest import ScriptedModel, tool_call
from langchain.agents import create_agent
from langchain.messages import AIMessage, HumanMessage, ToolMessage
from langchain.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from june_backend import config
from june_backend.agent import middleware, run_config
from june_backend.agent.agents import ask_money_manager, build_coordinator, build_money_agent
from june_backend.agent.models import NO_MODEL
from june_backend.agent.tools import allowed
from june_backend.models.llm import AgentName


class Failing(ScriptedModel):
    def _generate(self, *args, **kwargs):
        raise ConnectionError("server down")


def give(monkeypatch, **by_agent):
    """Choose the (model, fallback) each agent gets, as the settings would."""

    async def models_for(agent):
        chosen = by_agent[agent.value]
        return chosen if isinstance(chosen, tuple) else (chosen, None)

    monkeypatch.setattr(middleware, "models_for", models_for)


@tool
async def get_summary(start_date: str = "", end_date: str = "") -> str:
    """Totals for a date range."""
    return '{"outflow": 500}'


async def test_the_coordinator_asks_the_money_manager(monkeypatch, scripted):
    task = "Total spending between 2026-10-01 and 2026-10-31"
    coordinator_model = scripted(
        AIMessage(content="", tool_calls=[tool_call("ask_money_manager", {"task": task}, "c1")]),
        AIMessage(content="Sir, you spent 500 LKR."),
    )
    money_model = scripted(
        AIMessage(content="", tool_calls=[tool_call("get_summary", {}, "m1")]),
        AIMessage(content="Spending: 500 LKR."),
    )
    give(monkeypatch, coordinator=coordinator_model, money=money_model)
    coordinator = build_coordinator([ask_money_manager(build_money_agent([get_summary]))], InMemorySaver())
    config_ = run_config("t1")

    result = await coordinator.ainvoke({"messages": [HumanMessage(content="October spending?")]}, config_)
    assert result["messages"][-1].text == "Sir, you spent 500 LKR."

    # The Money Manager saw its instructions and the task, and nothing of the conversation.
    first_money_call = money_model.seen[0]
    assert [m.type for m in first_money_call] == ["system", "human"]
    assert first_money_call[1].text == task
    assert str(datetime.now().year) in first_money_call[0].text  # it is told today's date
    assert "Money Manager" in first_money_call[0].text

    # The Coordinator got only the answer back, and its saved conversation holds only its own steps.
    assert coordinator_model.seen[1][-1].text == "Spending: 500 LKR."
    state = await coordinator.aget_state(config_)
    assert [m.type for m in state.values["messages"]] == ["human", "ai", "tool", "ai"]


async def test_the_coordinator_can_answer_without_asking_anyone(monkeypatch, scripted):
    model = scripted(AIMessage(content="Good evening, Sir."))
    give(monkeypatch, coordinator=model, money=scripted())
    coordinator = build_coordinator([ask_money_manager(build_money_agent([get_summary]))], InMemorySaver())
    result = await coordinator.ainvoke({"messages": [HumanMessage(content="hi")]}, run_config("t1"))
    assert result["messages"][-1].text == "Good evening, Sir."
    assert "{today}" not in model.seen[0][0].text
    assert str(datetime.now().year) in model.seen[0][0].text
    assert "ask_money_manager" in model.seen[0][0].text


async def test_a_tool_that_does_not_say_what_it_does_is_never_given_to_an_agent():
    def with_hints(name, **hints):
        tool_ = get_summary.model_copy(update={"name": name})
        tool_.metadata = {"mcp": {"tool": {"annotations": hints}}}
        return tool_

    tools = [
        with_hints("list_money_sources", read_only_hint=True),
        with_hints("record_transaction", destructive_hint=False),
        with_hints("delete_transaction", destructive_hint=True),
        with_hints("search_transactions"),  # no hints at all: not trusted
        with_hints("not_wanted", read_only_hint=True),
    ]
    names = ["list_money_sources", "record_transaction", "delete_transaction", "search_transactions"]
    assert [t.name for t in allowed(tools, names)] == ["list_money_sources", "record_transaction", "delete_transaction"]


async def test_an_agent_uses_its_fallback_when_its_model_fails(monkeypatch, scripted):
    give(monkeypatch, money=(Failing(replies=iter([])), scripted(AIMessage(content="from the spare"))))
    agent = create_agent(NO_MODEL, tools=[], middleware=[middleware.AgentModelMiddleware(AgentName.MONEY)])
    result = await agent.ainvoke({"messages": [HumanMessage(content="hi")]})
    assert result["messages"][-1].text == "from the spare"


async def test_without_a_fallback_the_failure_is_raised(monkeypatch):
    give(monkeypatch, money=Failing(replies=iter([])))
    agent = create_agent(NO_MODEL, tools=[], middleware=[middleware.AgentModelMiddleware(AgentName.MONEY)])
    with pytest.raises(ConnectionError):
        await agent.ainvoke({"messages": [HumanMessage(content="hi")]})


async def test_a_model_changed_in_the_settings_applies_to_the_next_run(monkeypatch, scripted):
    first, second = scripted(AIMessage(content="old")), scripted(AIMessage(content="new"))
    chosen = {"money": first}

    async def models_for(agent):
        return chosen[agent.value], None

    monkeypatch.setattr(middleware, "models_for", models_for)
    agent = create_agent(NO_MODEL, tools=[], middleware=[middleware.AgentModelMiddleware(AgentName.MONEY)])
    ask = {"messages": [HumanMessage(content="hi")]}
    assert (await agent.ainvoke(ask))["messages"][-1].text == "old"
    chosen["money"] = second
    assert (await agent.ainvoke(ask))["messages"][-1].text == "new"


async def test_an_empty_tool_result_reaches_the_model_as_text(monkeypatch, scripted):
    @tool(response_format="content_and_artifact")
    def list_money_sources() -> tuple[str, dict]:
        """List accounts."""
        return "", {"structured_content": {"result": []}}

    model = scripted(
        AIMessage(content="", tool_calls=[tool_call("list_money_sources", {}, "m1")]),
        AIMessage(content="You have no accounts."),
    )
    give(monkeypatch, money=model)
    await build_money_agent([list_money_sources]).ainvoke({"messages": [HumanMessage(content="accounts?")]})
    assert model.seen[1][-1].text == "[]"


async def test_a_tool_that_raises_is_reported_to_the_model_and_the_run_goes_on(monkeypatch, scripted):
    @tool
    def get_summary(start_date: str = "") -> str:
        """Totals."""
        raise ValueError("The date range is invalid")

    model = scripted(
        AIMessage(content="", tool_calls=[tool_call("get_summary", {}, "m1")]),
        AIMessage(content="The date range was invalid."),
    )
    give(monkeypatch, money=model)
    result = await build_money_agent([get_summary]).ainvoke({"messages": [HumanMessage(content="x")]})
    seen = model.seen[1][-1]
    assert (seen.status, seen.text) == ("error", "The date range is invalid")
    assert result["messages"][-1].text == "The date range was invalid."


async def test_a_money_agent_that_loops_is_stopped(monkeypatch, scripted):
    looping = [AIMessage(content="", tool_calls=[tool_call("get_summary", {}, f"m{i}")]) for i in range(100)]
    model = scripted(*looping)
    give(monkeypatch, money=model)
    result = await build_money_agent([get_summary]).ainvoke({"messages": [HumanMessage(content="x")]})
    assert len(model.seen) == 12
    assert "limit" in result["messages"][-1].text.lower()


async def test_the_coordinator_gets_the_answer_even_when_the_money_agent_was_stopped(monkeypatch, scripted):
    looping = [AIMessage(content="", tool_calls=[tool_call("get_summary", {}, f"m{i}")]) for i in range(100)]
    coordinator_model = scripted(
        AIMessage(content="", tool_calls=[tool_call("ask_money_manager", {"task": "x"}, "c1")]),
        AIMessage(content="Sorry, Sir, that didn't work."),
    )
    give(monkeypatch, coordinator=coordinator_model, money=scripted(*looping))
    coordinator = build_coordinator([ask_money_manager(build_money_agent([get_summary]))], InMemorySaver())
    result = await coordinator.ainvoke({"messages": [HumanMessage(content="x")]}, run_config("t1"))
    assert "limit" in coordinator_model.seen[1][-1].text.lower()
    assert result["messages"][-1].text == "Sorry, Sir, that didn't work."


def test_the_date_line_names_the_day_the_time_and_the_zone(monkeypatch):
    line = middleware.today()
    assert str(datetime.now().year) in line
    assert datetime.now().strftime("%A") in line


def test_the_timezone_setting(monkeypatch):
    monkeypatch.delenv("JUNE_TIMEZONE", raising=False)
    assert config._timezone() is None
    monkeypatch.setenv("JUNE_TIMEZONE", "Asia/Colombo")
    assert config._timezone().key == "Asia/Colombo"
    monkeypatch.setenv("JUNE_TIMEZONE", "Not/AZone")
    with pytest.raises(RuntimeError, match="not a timezone name"):
        config._timezone()


def test_today_follows_the_chosen_timezone(monkeypatch):
    from zoneinfo import ZoneInfo

    monkeypatch.setattr(config, "TIMEZONE", ZoneInfo("Pacific/Kiritimati"))  # UTC+14
    assert "+14" in middleware.today() or "LINT" in middleware.today()
