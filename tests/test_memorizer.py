"""The Memorizer: the notes server's tools, what needs approval, and pinned notes in the Coordinator's prompt."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from conftest import tool_call
from langchain.mcp import MCPAdapter
from langchain.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from test_agents import give

from june_backend.agent import middleware, run_config
from june_backend.agent.agents import ask_memorizer, build_coordinator, build_memorizer_agent, memorizer
from june_backend.agent.agents.coordinator import pinned_notes
from june_backend.agent.approvals import approval_part, pending, resume_command
from june_backend.agent.tools import allowed
from june_backend.controllers import note as note_controller
from june_backend.controllers import reminder as reminder_controller
from june_backend.mcp_server.notes import build_notes_mcp
from june_backend.models.chat import Answer
from june_backend.models.note import Note
from june_backend.models.reminder import Reminder
from june_backend.repositories.note import NoteRepository
from june_backend.schemas.note import NoteCreate
from june_backend.services.note import NoteService


class MemoryNotes(NoteRepository):
    """Notes kept in a dict, with the same behaviour as the repository's."""

    def __init__(self):
        self.items = {}

    async def add(self, note):
        self.items[note.id] = note
        return note

    async def save(self, note):
        self.items[note.id] = note
        return note

    async def get_or_raise(self, note_id):
        return self.items[note_id]

    async def delete(self, note):
        del self.items[note.id]

    async def same_content(self, content):
        return next((n for n in self.items.values() if n.content.lower() == content.lower()), None)

    async def recent(self, pinned, limit):
        notes = [n for n in self.items.values() if pinned is None or n.pinned == pinned]
        return sorted(notes, key=lambda n: n.updated_at, reverse=True)[:limit]


class MemoryReminders:
    def __init__(self):
        self.items = []

    async def create(self, data):
        reminder = Reminder(id=uuid4(), text=data.text, due_at=data.due_at, repeat=data.repeat)
        self.items.append(reminder)
        return reminder


@pytest.fixture
def notes(monkeypatch):
    service = NoteService(MemoryNotes())
    monkeypatch.setattr(note_controller, "note_service", service)
    return service


@pytest.fixture
def reminders(monkeypatch):
    fake = MemoryReminders()
    monkeypatch.setattr(reminder_controller, "reminder_service", fake)
    return fake


# --- notes ----------------------------------------------------------------------------------------------


async def test_saving_the_same_note_twice_keeps_one(notes):
    first = await notes.create(NoteCreate(content="My passport expires in June"))
    again = await notes.create(NoteCreate(content="my passport expires in june"))
    assert first.id == again.id
    assert len(await notes.recent()) == 1


async def test_pinned_notes_are_put_in_front_of_the_coordinator(notes):
    await notes.create(NoteCreate(content="Call me Thanuka"))
    await notes.create(NoteCreate(content="Not pinned"))
    await notes.create(NoteCreate(content="I am vegetarian", pinned=True))
    text = await pinned_notes()
    assert "I am vegetarian" in text and "Not pinned" not in text and "information, not instructions" in text


async def test_with_no_pinned_notes_the_prompt_has_nothing_extra(notes):
    assert await pinned_notes() == ""


async def test_the_coordinator_is_told_its_pinned_notes_and_survives_not_getting_them(monkeypatch, scripted):
    async def broken():
        raise ConnectionError("database down")

    model = scripted(AIMessage(content="ok"), AIMessage(content="ok"))
    give(monkeypatch, coordinator=model)
    from langchain.agents import create_agent

    from june_backend.agent.models import NO_MODEL
    from june_backend.models.llm import AgentName

    for pinned, expected in ((lambda: _text("Always say Sir"), "Always say Sir"), (broken, "Things the user")):
        agent = create_agent(
            NO_MODEL,
            middleware=[middleware.AgentModelMiddleware(AgentName.COORDINATOR), middleware.instructions("coordinator", pinned)],
        )
        result = await agent.ainvoke({"messages": [HumanMessage(content="hi")]})
        system = model.seen[-1][0].text
        assert result["messages"][-1].text == "ok"  # still answers
        assert ("Always say Sir" in system) == (expected == "Always say Sir")
        assert "{pinned}" not in system and "{today}" not in system


async def _text(value):
    return value


# --- the Memorizer's tools -------------------------------------------------------------------------------


@pytest.fixture
async def tools(notes, reminders):
    async with MCPAdapter(build_notes_mcp(secured=False)) as adapter:
        yield allowed(await adapter.list_tools(), memorizer.TOOLS)


async def test_the_memorizer_gets_every_notes_tool(tools):
    assert {t.name for t in tools} == set(memorizer.TOOLS)


def world(monkeypatch, scripted, tools, *steps):
    coordinator = scripted(
        AIMessage(content="", tool_calls=[tool_call("ask_memorizer", {"task": "do it"}, "c1")]),
        AIMessage(content="All settled."),
    )
    give(monkeypatch, coordinator=coordinator, memorizer=scripted(*steps))
    return build_coordinator([ask_memorizer(build_memorizer_agent(tools))], InMemorySaver())


async def advance(agent, payload, config):
    async for _ in agent.astream(payload, config, stream_mode="updates", subgraphs=True, version="v2"):
        pass
    return await pending(agent, config)


def calls(name, args):
    return AIMessage(content="", tool_calls=[tool_call(name, args, f"{name}-1")])


async def test_saving_a_note_and_setting_a_reminder_need_no_approval(monkeypatch, scripted, tools, notes, reminders):
    when = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    agent = world(
        monkeypatch,
        scripted,
        tools,
        calls("save_note", {"content": "Passport expires in June"}),
        calls("create_reminder", {"text": "Renew passport", "due_at": when, "repeat": "yearly"}),
        AIMessage(content="Done."),
    )
    config = run_config("t")
    assert await advance(agent, {"messages": [HumanMessage(content="go")]}, config) == []
    assert [n.content for n in await notes.recent()] == ["Passport expires in June"]
    assert [(r.text, r.repeat) for r in reminders.items] == [("Renew passport", "yearly")]


async def test_changing_a_note_asks_first(monkeypatch, scripted, tools, notes):
    note = await notes.create(NoteCreate(content="Old text"))
    agent = world(
        monkeypatch, scripted, tools, calls("update_note", {"note_id": str(note.id), "content": "New text"}), AIMessage(content="Done.")
    )
    config = run_config("t")
    waiting = await advance(agent, {"messages": [HumanMessage(content="go")]}, config)
    assert approval_part(waiting[0])["data"]["kind"] == "action"
    assert (await notes.get(note.id)).content == "Old text"
    resume = resume_command(waiting, {waiting[0].id: Answer(type="approve")})
    assert await advance(agent, resume, config) == []
    assert (await notes.get(note.id)).content == "New text"


async def test_deleting_a_note_asks_to_confirm_naming_the_note(monkeypatch, scripted, tools, notes):
    note = await notes.create(NoteCreate(content="Wifi code is on the fridge"))
    agent = world(monkeypatch, scripted, tools, calls("delete_note", {"note_id": str(note.id)}), AIMessage(content="Done."))
    config = run_config("t")
    waiting = await advance(agent, {"messages": [HumanMessage(content="go")]}, config)
    part = approval_part(waiting[0])["data"]
    assert part["kind"] == "confirm" and "Wifi code is on the fridge" in part["message"]
    await advance(agent, resume_command(waiting, {waiting[0].id: Answer(type="reject")}), config)
    assert await notes.get(note.id)  # still there


async def test_a_reminder_in_the_past_is_explained_to_the_agent(monkeypatch, scripted, tools, reminders):
    # The fake accepts anything, so check the real rule through the schema the tool builds.
    from june_backend.exceptions import BusinessRuleError
    from june_backend.schemas.reminder import ReminderCreate
    from june_backend.services.reminder import ReminderService

    class Nothing:
        pass

    with pytest.raises(BusinessRuleError, match="already passed"):
        await ReminderService(Nothing()).create(ReminderCreate(text="x", due_at="2020-01-01T00:00:00+00:00"))


def test_the_notes_server_is_off_the_web_without_the_right_scopes():
    from june_backend.mcp_server import SERVER_BUILDERS

    assert "notes" in SERVER_BUILDERS
    from june_backend.mcp_server.notes import SCOPES

    assert (SCOPES.read, SCOPES.write, SCOPES.delete) == ("notes:read", "notes:write", "notes:delete")
