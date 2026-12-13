"""Pins the AI SDK stream format the frontend depends on."""

from unittest.mock import AsyncMock
import json
from types import SimpleNamespace

import pytest
from langchain.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage

from june_backend.agent import claim, is_running
from june_backend.controllers import ui_stream
from june_backend.exceptions import BusinessRuleError
from june_backend.models.chat import UIMessage


class FakeAgent:
    def __init__(self, events, error=None, state_messages=None, waiting=(), waiting_after=()):
        self._events = events
        self._error = error
        self._state_messages = state_messages or []
        self.waiting = list(waiting)  # questions waiting for the user before the run
        self._waiting_after = list(waiting_after)  # and after it
        self.inputs = []
        self.repairs = []

    async def aget_state(self, config):
        tasks = [SimpleNamespace(interrupts=tuple(self.waiting))]
        return SimpleNamespace(values={"messages": self._state_messages}, next=("tools",), tasks=tasks)

    async def aupdate_state(self, config, values, as_node=None):
        self.repairs.append((values, as_node))

    async def astream(self, payload, **kwargs):
        self.inputs.append(payload)
        self.waiting = self._waiting_after
        for event in self._events:
            yield event
        if self._error:
            raise self._error


class FakeThreads:
    def __init__(self):
        self.begun = []

    async def begin(self, thread_id, message):
        self.begun.append((thread_id, message))


@pytest.fixture
def threads(monkeypatch):
    fake = FakeThreads()
    monkeypatch.setattr(ui_stream, "thread_service", fake)
    return fake


def token(text, node="model", ns=()):
    return {"type": "messages", "ns": ns, "data": (AIMessageChunk(content=text), {"langgraph_node": node})}


def update(node, *messages, ns=()):
    return {"type": "updates", "ns": ns, "data": {node: {"messages": list(messages)}}}


def ask(call_id, name="ask_money_manager"):
    return {"name": name, "args": {"task": "x"}, "id": call_id, "type": "tool_call"}


async def collect(monkeypatch, agent, thread_id="t1"):
    monkeypatch.setattr(ui_stream, "ready_agent", AsyncMock(return_value=agent))
    user = UIMessage(id="1", role="user", parts=[{"type": "text", "text": "hi"}])
    lines = [line async for line in ui_stream.stream_ui_chat(thread_id, user)]
    assert lines[-1] == "data: [DONE]\n\n"
    return [json.loads(line.removeprefix("data: ")) for line in lines[:-1]]


def without_ids(chunks):
    return [{k: v for k, v in c.items() if k not in {"id", "messageId"}} for c in chunks]


async def test_text_reply(monkeypatch, threads):
    chunks = await collect(monkeypatch, FakeAgent([token("Hel"), token("lo")]))
    assert without_ids(chunks) == [
        {"type": "start"},
        {"type": "start-step"},
        {"type": "text-start"},
        {"type": "text-delta", "delta": "Hel"},
        {"type": "text-delta", "delta": "lo"},
        {"type": "text-end"},
        {"type": "finish-step"},
        {"type": "finish"},
    ]


async def test_tool_call_and_result(monkeypatch, threads):
    events = [
        update("model", AIMessage(content="", tool_calls=[ask("c1")])),
        update("tools", ToolMessage(content='{"total": 5}', tool_call_id="c1")),
        token("Done"),
    ]
    chunks = await collect(monkeypatch, FakeAgent(events))
    assert without_ids(chunks) == [
        {"type": "start"},
        {"type": "start-step"},
        {"type": "tool-input-available", "toolCallId": "c1", "toolName": "ask_money_manager", "input": {"task": "x"}},
        {"type": "finish-step"},
        {"type": "tool-output-available", "toolCallId": "c1", "output": {"total": 5}},
        {"type": "start-step"},
        {"type": "text-start"},
        {"type": "text-delta", "delta": "Done"},
        {"type": "text-end"},
        {"type": "finish-step"},
        {"type": "finish"},
    ]


async def test_parallel_tool_results_share_one_step(monkeypatch, threads):
    events = [
        update("model", AIMessage(content="", tool_calls=[ask("c1"), ask("c2")])),
        update("tools", ToolMessage(content="one", tool_call_id="c1")),
        update("tools", ToolMessage(content="two", tool_call_id="c2")),
        token("Both"),
    ]
    chunks = await collect(monkeypatch, FakeAgent(events))
    kinds = [c["type"] for c in chunks]
    assert kinds.count("tool-output-available") == 2
    assert kinds.count("start-step") == 2  # the opening one, and one for the answer after the tools
    assert kinds.count("finish-step") == 2


async def test_tool_error(monkeypatch, threads):
    failed = ToolMessage(content="bad input", tool_call_id="c1", status="error")
    chunks = await collect(monkeypatch, FakeAgent([update("tools", failed)]))
    assert {"type": "tool-output-error", "toolCallId": "c1", "errorText": "bad input"} in chunks


async def test_another_agents_words_are_hidden_but_its_tool_calls_are_shown(monkeypatch, threads):
    inner = ("tools:abc",)
    events = [
        token("secret thinking", ns=inner),
        update("model", AIMessage(content="private words", tool_calls=[ask("i1", "get_summary")]), ns=inner),
        update("tools", ToolMessage(content="inner result", tool_call_id="i1"), ns=inner),
        update("ModelCallLimitMiddleware.before_model", AIMessage(content="inner limit"), ns=inner),
        token("Visible"),
    ]
    chunks = await collect(monkeypatch, FakeAgent(events))
    text = json.dumps(chunks)
    assert "secret thinking" not in text
    assert "private words" not in text
    assert "inner limit" not in text
    assert "Visible" in text
    call = {"type": "tool-input-available", "toolCallId": "i1", "toolName": "get_summary", "input": {"task": "x"}}
    assert call in chunks
    assert {"type": "tool-output-available", "toolCallId": "i1", "output": "inner result"} in chunks


async def test_an_answer_from_a_limit_is_shown(monkeypatch, threads):
    limit = AIMessage(content="Model call limits exceeded: run limit (10/10)")
    chunks = await collect(monkeypatch, FakeAgent([update("ModelCallLimitMiddleware.before_model", limit)]))
    assert [c["type"] for c in chunks][:4] == ["start", "start-step", "text-start", "text-delta"]
    assert "Model call limits exceeded" in json.dumps(chunks)


async def test_nodes_with_nothing_to_say_are_ignored(monkeypatch, threads):
    events = [{"type": "updates", "ns": (), "data": {"SomeMiddleware.after_model": None}}, token("Hi")]
    chunks = await collect(monkeypatch, FakeAgent(events))
    assert "Hi" in json.dumps(chunks)


async def test_agent_failure_hides_details_and_still_finishes(monkeypatch, threads):
    chunks = await collect(monkeypatch, FakeAgent([token("Hi")], error=RuntimeError("secret detail")))
    assert {"type": "error", "errorText": "The agent failed to produce a response."} in chunks
    assert "secret detail" not in json.dumps(chunks)
    assert chunks[-1] == {"type": "finish"}


async def test_a_message_written_for_the_user_is_shown_as_is(monkeypatch, threads):
    error = BusinessRuleError("No model is chosen for the coordinator yet. Choose one in the model settings.")
    chunks = await collect(monkeypatch, FakeAgent([], error=error))
    assert {"type": "error", "errorText": error.message} in chunks


async def test_only_the_new_message_is_sent_and_the_thread_is_recorded(monkeypatch, threads):
    agent = FakeAgent([token("Hi")])
    await collect(monkeypatch, agent, thread_id="abc")
    assert agent.inputs == [{"messages": [HumanMessage(content="hi")]}]
    assert threads.begun == [("abc", "hi")]


async def test_a_cut_off_tool_call_is_answered_before_the_new_message(monkeypatch, threads):
    agent = FakeAgent(
        [token("Hi")],
        state_messages=[HumanMessage(content="x"), AIMessage(content="", tool_calls=[ask("c1")])],
    )
    await collect(monkeypatch, agent)
    [(values, as_node)] = agent.repairs
    assert [m.tool_call_id for m in values["messages"]] == ["c1"]
    assert as_node == "tools"


async def test_a_second_run_on_a_busy_thread_is_refused(monkeypatch, threads):
    agent = FakeAgent([token("Hi")])
    assert claim("busy")
    try:
        chunks = await collect(monkeypatch, agent, thread_id="busy")
    finally:
        ui_stream.release("busy")
    assert agent.inputs == []
    assert [c["type"] for c in chunks] == ["start", "error", "finish"]


async def test_the_thread_is_free_again_after_a_run_even_a_failed_one(monkeypatch, threads):
    await collect(monkeypatch, FakeAgent([], error=RuntimeError("boom")), thread_id="t9")
    assert not is_running("t9")
