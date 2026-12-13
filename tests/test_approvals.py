"""The questions an agent asks before acting: showing them, and running only what the user really answered."""

from unittest.mock import AsyncMock
import json
from types import SimpleNamespace

import httpx
import pytest
from langchain.messages import AIMessage, HumanMessage
from test_ui_stream import FakeAgent, ask, threads, token  # noqa: F401  (threads is a fixture)

from june_backend.agent import close_interrupted_tool_calls
from june_backend.controllers import ui_stream
from june_backend.models.chat import Answer, UIMessage


def question(interrupt_id, value):
    return SimpleNamespace(id=interrupt_id, value=value)


EDIT = question(
    "q1",
    {
        "type": "tool_approval",
        "tool_call_id": "c1",
        "name": "update_transaction",
        "args": {"amount": "5"},
        "description": "x",
    },
)
DELETE = question(
    "q2",
    {
        "type": "mcp_elicitation",
        "tool_name": "delete_transaction",
        "requests": [{"key": "confirm", "message": "Delete Lunch?", "mode": "form", "requested_schema": {}}],
    },
)


async def run(monkeypatch, agent, *, message=True, resume=None):
    monkeypatch.setattr(ui_stream, "ready_agent", AsyncMock(return_value=agent))
    user = UIMessage(id="1", role="user", parts=[{"type": "text", "text": "hi"}]) if message else None
    answers = {key: Answer(**value) for key, value in (resume or {}).items()} or None
    lines = [line async for line in ui_stream.stream_ui_chat("t1", user, answers)]
    return [json.loads(line.removeprefix("data: ")) for line in lines[:-1]]


def error_text(chunks):
    return next(c for c in chunks if c["type"] == "error")["errorText"]


async def test_a_run_that_stops_for_approval_shows_the_questions(monkeypatch, threads):
    agent = FakeAgent([token("One moment.")], waiting_after=[EDIT, DELETE])
    chunks = await run(monkeypatch, agent)
    approvals = [c for c in chunks if c["type"] == "data-approval"]
    assert approvals == [
        {
            "type": "data-approval",
            "id": "q1",
            "data": {
                "interruptId": "q1",
                "kind": "action",
                "tool": "update_transaction",
                "args": {"amount": "5"},
                "decisions": ["approve", "edit", "reject"],
            },
        },
        {
            "type": "data-approval",
            "id": "q2",
            "data": {
                "interruptId": "q2",
                "kind": "confirm",
                "tool": "delete_transaction",
                "message": "Delete Lunch?",
                "decisions": ["approve", "reject"],
            },
        },
    ]
    assert chunks[-1]["type"] == "finish"  # the questions come before the end of the stream


async def test_answers_resume_the_run_and_continue_the_same_message(monkeypatch, threads):
    agent = FakeAgent([token("Done.")], waiting=[EDIT, DELETE])
    chunks = await run(
        monkeypatch,
        agent,
        message=False,
        resume={"q1": {"type": "edit", "args": {"amount": "6"}}, "q2": {"type": "reject", "message": "no"}},
    )
    assert agent.inputs[0].resume == {
        "q1": {"type": "edit", "edited_action": {"name": "update_transaction", "args": {"amount": "6"}}},
        "q2": {"responses": {"confirm": {"action": "decline"}}},
    }
    decided = {c["id"]: c["data"]["decision"] for c in chunks if c["type"] == "data-approval"}
    assert decided == {"q1": "edit", "q2": "reject"}  # the cards turn into the answers given
    assert chunks[0] == {"type": "start"}  # no new message id: it continues the one that asked
    assert threads.begun == []
    assert not [c for c in chunks if c["type"] == "error"]


async def test_approving_a_confirmation_accepts_it(monkeypatch, threads):
    agent = FakeAgent([], waiting=[DELETE])
    await run(monkeypatch, agent, message=False, resume={"q2": {"type": "approve"}})
    accepted = {"responses": {"confirm": {"action": "accept", "content": {"confirm": True}}}}
    assert agent.inputs[0].resume == {"q2": accepted}


async def test_rejecting_an_action_passes_the_reason_on(monkeypatch, threads):
    agent = FakeAgent([], waiting=[EDIT])
    await run(monkeypatch, agent, message=False, resume={"q1": {"type": "reject", "message": "wrong one"}})
    assert agent.inputs[0].resume == {"q1": {"type": "reject", "message": "wrong one"}}


@pytest.mark.parametrize(
    ("answers", "problem"),
    [
        ({"other": {"type": "approve"}}, "out of date"),
        ({"q1": {"type": "approve"}}, "out of date"),  # q2 is also waiting and was not answered
        ({"q1": {"type": "approve"}, "q2": {"type": "edit", "args": {}}}, "approved or rejected"),
        ({"q1": {"type": "edit"}, "q2": {"type": "approve"}}, "changed values"),
    ],
)
async def test_wrong_answers_run_nothing(monkeypatch, threads, answers, problem):
    agent = FakeAgent([token("must not run")], waiting=[EDIT, DELETE])
    chunks = await run(monkeypatch, agent, message=False, resume=answers)
    assert agent.inputs == []
    assert problem in error_text(chunks)


async def test_answers_with_nothing_waiting_run_nothing(monkeypatch, threads):
    agent = FakeAgent([token("must not run")])
    chunks = await run(monkeypatch, agent, message=False, resume={"q1": {"type": "approve"}})
    assert agent.inputs == []
    assert "Nothing is waiting" in error_text(chunks)


async def test_a_new_message_waits_while_an_approval_is_pending(monkeypatch, threads):
    agent = FakeAgent([token("must not run")], waiting=[EDIT], waiting_after=[EDIT])
    chunks = await run(monkeypatch, agent)
    assert agent.inputs == [] and threads.begun == []
    assert "approve or reject" in error_text(chunks)
    assert [c["id"] for c in chunks if c["type"] == "data-approval"] == ["q1"]  # still shown


async def test_a_question_the_app_cannot_show_is_left_out(monkeypatch, threads):
    agent = FakeAgent([], waiting_after=[question("q9", {"type": "something_new"})])
    chunks = await run(monkeypatch, agent)
    assert not [c for c in chunks if c["type"] == "data-approval"]


async def test_a_waiting_thread_is_not_repaired_as_if_it_were_cut_off():
    agent = FakeAgent([], state_messages=[AIMessage(content="", tool_calls=[ask("c1")])], waiting=[EDIT])
    await close_interrupted_tool_calls(agent, {})
    assert agent.repairs == []


def test_questions_are_added_to_a_saved_thread():
    saved = [HumanMessage(content="hi", id="h"), AIMessage(content="", tool_calls=[ask("c1")], id="a")]
    messages = ui_stream.to_ui_messages(saved)
    shown = ui_stream.with_approvals(messages, [EDIT])
    assert [part["type"] for part in shown[-1].parts][-2:] == ["tool-ask_money_manager", "data-approval"]
    assert ui_stream.with_approvals(messages, []) is messages


async def test_a_model_that_cannot_be_reached_is_explained(monkeypatch, threads):
    try:
        raise RuntimeError("wrapper") from httpx.ConnectError("All connection attempts failed")
    except RuntimeError as exc:
        error = exc
    chunks = await run(monkeypatch, FakeAgent([], error=error))
    assert "Ollama is running" in error_text(chunks)


async def test_run_chat_collects_the_reply_and_the_questions_still_open(monkeypatch, threads):
    monkeypatch.setattr(ui_stream, "ready_agent", AsyncMock(return_value=FakeAgent([token("Hel"), token("lo")], waiting_after=[EDIT])))
    user = UIMessage(id="1", role="user", parts=[{"type": "text", "text": "hi"}])
    outcome = await ui_stream.run_chat("t1", user)
    assert (outcome.text, outcome.errors, [q["id"] for q in outcome.questions]) == ("Hello", [], ["q1"])


async def test_run_chat_has_no_open_questions_once_they_are_answered(monkeypatch, threads):
    monkeypatch.setattr(ui_stream, "ready_agent", AsyncMock(return_value=FakeAgent([token("Done.")], waiting=[EDIT])))
    outcome = await ui_stream.run_chat("t1", resume={"q1": Answer(type="approve")})
    assert (outcome.text, outcome.questions) == ("Done.", [])
