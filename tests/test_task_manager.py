"""The Task Manager asks before it changes the calendar, using the real calendar tools and the real approval flow."""

import pytest
from conftest import tool_call
from langchain.mcp import MCPAdapter
from langchain.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from test_agents import give

from june_backend.agent import run_config
from june_backend.agent.agents import ask_task_manager, build_coordinator, build_task_agent, task
from june_backend.agent.approvals import approval_part, pending, resume_command
from june_backend.agent.tools import allowed
from june_backend.controllers import calendar as controller
from june_backend.mcp_server.calendar import build_calendar_mcp
from june_backend.models.chat import Answer
from june_backend.schemas.calendar import EventResponse, FreeSlot

START, END = "2026-11-03T15:00:00+05:30", "2026-11-03T16:00:00+05:30"


class FakeCalendar:
    """Stands in for the controller functions the tools call; records what reached the calendar."""

    def __init__(self):
        self.events = {"e1": event("e1", "Dentist")}
        self.created, self.updated, self.deleted = [], [], []

    async def list_events(self, query):
        return list(self.events.values())

    async def find_free_slots(self, start, end, minutes):
        return [FreeSlot(when="Tuesday 03 November 2026, 09:00–17:00 (+0530)", start=start, end=end, minutes=minutes)]

    async def get_event(self, event_id):
        return self.events[event_id]

    async def create_event(self, data):
        self.created.append(data)
        return event("new", data.summary)

    async def update_event(self, event_id, data):
        self.updated.append((event_id, data))
        return self.events[event_id]

    async def delete_event(self, event_id):
        self.deleted.append(event_id)


def event(event_id, summary):
    return EventResponse(id=event_id, summary=summary, when="Tuesday 03 November 2026, 15:00–16:00 (+0530)", start=START, end=END, all_day=False)


@pytest.fixture
def fake(monkeypatch):
    calendar = FakeCalendar()
    for name in ("list_events", "find_free_slots", "get_event", "create_event", "update_event", "delete_event"):
        monkeypatch.setattr(controller, name, getattr(calendar, name))
    return calendar


@pytest.fixture
async def tools(fake):
    async with MCPAdapter(build_calendar_mcp(secured=False)) as adapter:
        yield allowed(await adapter.list_tools(), task.TOOLS)


def world(monkeypatch, scripted, tools, *steps):
    coordinator = scripted(
        AIMessage(content="", tool_calls=[tool_call("ask_task_manager", {"task": "do it"}, "c1")]),
        AIMessage(content="All settled."),
    )
    give(monkeypatch, coordinator=coordinator, task=scripted(*steps))
    return build_coordinator([ask_task_manager(build_task_agent(tools))], InMemorySaver())


async def advance(agent, payload, config):
    async for _ in agent.astream(payload, config, stream_mode="updates", subgraphs=True, version="v2"):
        pass
    return await pending(agent, config)


async def start(agent):
    config = run_config("t")
    return config, await advance(agent, {"messages": [HumanMessage(content="go")]}, config)


def calls(name, args):
    return AIMessage(content="", tool_calls=[tool_call(name, args, f"{name}-1")])


async def test_the_task_manager_gets_every_calendar_tool(tools):
    assert {t.name for t in tools} == set(task.TOOLS)


async def test_looking_at_the_calendar_needs_no_approval(monkeypatch, scripted, tools):
    agent = world(
        monkeypatch,
        scripted,
        tools,
        calls("list_events", {"start": "2026-11-03T00:00:00+05:30", "end": "2026-11-04T00:00:00+05:30"}),
        calls("find_free_slots", {"start": "2026-11-03T00:00:00+05:30", "end": "2026-11-04T00:00:00+05:30", "minutes": 30}),
        AIMessage(content="Done."),
    )
    _, waiting = await start(agent)
    assert waiting == []


async def test_adding_an_event_waits_for_approval_and_the_user_can_change_it(monkeypatch, scripted, tools, fake):
    args = {"summary": "Meeting", "start": START, "end": END}
    agent = world(monkeypatch, scripted, tools, calls("create_event", args), AIMessage(content="Done."))
    config, waiting = await start(agent)
    shown = approval_part(waiting[0])["data"]
    assert (shown["kind"], shown["tool"], shown["args"]["summary"]) == ("action", "create_event", "Meeting")
    assert fake.created == []  # nothing on the calendar yet

    edited = {**args, "summary": "Team meeting"}
    assert await advance(agent, resume_command(waiting, {waiting[0].id: Answer(type="edit", args=edited)}), config) == []
    assert [e.summary for e in fake.created] == ["Team meeting"]


async def test_a_rejected_event_is_never_added(monkeypatch, scripted, tools, fake):
    agent = world(monkeypatch, scripted, tools, calls("create_event", {"summary": "Meeting", "start": START, "end": END}), AIMessage(content="Ok."))
    config, waiting = await start(agent)
    await advance(agent, resume_command(waiting, {waiting[0].id: Answer(type="reject")}), config)
    assert fake.created == []


async def test_moving_an_event_asks_first(monkeypatch, scripted, tools, fake):
    args = {"event_id": "e1", "start": START, "end": END}
    agent = world(monkeypatch, scripted, tools, calls("update_event", args), AIMessage(content="Done."))
    config, waiting = await start(agent)
    assert approval_part(waiting[0])["data"]["kind"] == "action" and fake.updated == []
    await advance(agent, resume_command(waiting, {waiting[0].id: Answer(type="approve")}), config)
    assert [event_id for event_id, _ in fake.updated] == ["e1"]


async def test_deleting_an_event_asks_to_confirm_naming_it(monkeypatch, scripted, tools, fake):
    agent = world(monkeypatch, scripted, tools, calls("delete_event", {"event_id": "e1"}), AIMessage(content="Done."))
    config, waiting = await start(agent)
    shown = approval_part(waiting[0])["data"]
    assert shown["kind"] == "confirm" and "Dentist" in shown["message"] and "15:00" in shown["message"]
    await advance(agent, resume_command(waiting, {waiting[0].id: Answer(type="reject")}), config)
    assert fake.deleted == []


def test_the_calendar_server_has_its_own_scopes():
    from june_backend.mcp_server import SERVER_BUILDERS
    from june_backend.mcp_server.calendar import SCOPES

    assert "calendar" in SERVER_BUILDERS
    assert (SCOPES.read, SCOPES.write, SCOPES.delete) == ("calendar:read", "calendar:write", "calendar:delete")
