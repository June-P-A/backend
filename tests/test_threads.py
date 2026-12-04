import asyncio
from contextlib import suppress

import pytest
from langchain.agents import create_agent
from conftest import tool_call
from langchain.messages import AIMessage, HumanMessage, ToolMessage
from langchain.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from june_backend.agent import claim, close_interrupted_tool_calls, is_running, release, run_config
from june_backend.agent.middleware import run_limits
from june_backend.agent.threads import unanswered_tool_calls


def build_agent(model, tools, saver, model_calls=10, tool_calls=10):
    return create_agent(
        model, tools=tools, checkpointer=saver, middleware=run_limits(model_calls, tool_calls), name="coordinator"
    )


def calls(*ids):
    return AIMessage(content="", tool_calls=[tool_call("t", {}, i) for i in ids])


def test_run_config_names_the_thread():
    assert run_config("abc")["configurable"] == {"thread_id": "abc"}


def test_a_thread_can_only_be_claimed_once_until_released():
    assert claim("x1")
    assert is_running("x1")
    assert not claim("x1")
    release("x1")
    assert not is_running("x1")
    assert claim("x1")
    release("x1")


def test_unanswered_tool_calls():
    assert unanswered_tool_calls([]) == []
    assert unanswered_tool_calls([HumanMessage(content="hi")]) == []
    assert unanswered_tool_calls([HumanMessage(content="hi"), AIMessage(content="hello")]) == []
    open_calls = unanswered_tool_calls([HumanMessage(content="hi"), calls("a", "b")])
    assert [m.tool_call_id for m in open_calls] == ["a", "b"]
    assert all(m.status == "error" for m in open_calls)
    partly = [HumanMessage(content="hi"), calls("a", "b"), ToolMessage(content="ok", tool_call_id="a")]
    assert [m.tool_call_id for m in unanswered_tool_calls(partly)] == ["b"]


def test_answered_tool_calls_are_left_alone():
    done = [calls("a"), ToolMessage(content="ok", tool_call_id="a"), AIMessage(content="done")]
    assert unanswered_tool_calls(done) == []


async def test_a_thread_remembers_earlier_turns(scripted):
    model = scripted(AIMessage(content="Hi Thanuka"), AIMessage(content="You are Thanuka"))
    agent = build_agent(model, [], InMemorySaver())
    config = run_config("t1")
    await agent.ainvoke({"messages": [HumanMessage(content="I am Thanuka")]}, config)
    await agent.ainvoke({"messages": [HumanMessage(content="Who am I?")]}, config)
    assert [m.text for m in model.seen[1]] == ["I am Thanuka", "Hi Thanuka", "Who am I?"]


async def test_threads_do_not_share_messages(scripted):
    model = scripted(AIMessage(content="one"), AIMessage(content="two"))
    agent = build_agent(model, [], InMemorySaver())
    await agent.ainvoke({"messages": [HumanMessage(content="first")]}, run_config("a"))
    await agent.ainvoke({"messages": [HumanMessage(content="second")]}, run_config("b"))
    assert [m.text for m in model.seen[1]] == ["second"]


async def test_a_run_cut_off_during_a_tool_leaves_a_valid_conversation(scripted):
    started = asyncio.Event()

    @tool
    async def slow_write(x: int) -> str:
        """Slow write."""
        started.set()
        await asyncio.sleep(30)
        return "ok"

    model = scripted(
        AIMessage(content="", tool_calls=[tool_call("slow_write", {"x": 1}, "c1")]),
        AIMessage(content="Sorry, that was cut off"),
    )
    agent = build_agent(model, [slow_write], InMemorySaver())
    config = run_config("t1")

    run = asyncio.create_task(agent.ainvoke({"messages": [HumanMessage(content="go")]}, config))
    await started.wait()
    run.cancel()
    with suppress(asyncio.CancelledError):
        await run

    await close_interrupted_tool_calls(agent, config)
    await agent.ainvoke({"messages": [HumanMessage(content="are you there?")]}, config)

    seen = model.seen[1]
    assert [m.type for m in seen] == ["human", "ai", "tool", "human"]
    assert seen[2].tool_call_id == "c1"
    assert seen[2].status == "error"


async def test_a_looping_model_is_stopped_and_the_thread_stays_usable(scripted):
    @tool
    def ping(x: int) -> str:
        """Ping."""
        return "pong"

    looping = [AIMessage(content="", tool_calls=[tool_call("ping", {"x": 1}, f"c{i}")]) for i in range(100)]
    model = scripted(*looping)
    agent = build_agent(model, [ping], InMemorySaver(), model_calls=4)
    config = run_config("t1")

    result = await agent.ainvoke({"messages": [HumanMessage(content="go")]}, config)
    assert len(model.seen) == 4  # stopped early, not after 100 calls
    assert "limit" in result["messages"][-1].text.lower()  # and says so

    model.replies = iter([AIMessage(content="Back to normal")])
    result = await agent.ainvoke({"messages": [HumanMessage(content="hello?")]}, config)
    assert result["messages"][-1].text == "Back to normal"
    # Every tool call in what the model saw has its result, so a strict provider would accept it.
    sent = model.seen[-1]
    call_ids = [c["id"] for m in sent if isinstance(m, AIMessage) for c in m.tool_calls]
    result_ids = [m.tool_call_id for m in sent if isinstance(m, ToolMessage)]
    assert call_ids == result_ids


async def test_parallel_tool_calls_cut_off_together_are_all_answered(scripted):
    started = asyncio.Event()

    @tool
    async def slow(x: int) -> str:
        """Slow."""
        started.set()
        await asyncio.sleep(30)
        return "ok"

    model = scripted(
        AIMessage(content="", tool_calls=[tool_call("slow", {"x": 1}, "a"), tool_call("slow", {"x": 2}, "b")]),
        AIMessage(content="Sorry"),
    )
    agent = build_agent(model, [slow], InMemorySaver())
    config = run_config("t1")
    run = asyncio.create_task(agent.ainvoke({"messages": [HumanMessage(content="go")]}, config))
    await started.wait()
    run.cancel()
    with suppress(asyncio.CancelledError):
        await run

    await close_interrupted_tool_calls(agent, config)
    await agent.ainvoke({"messages": [HumanMessage(content="again")]}, config)
    sent = model.seen[1]
    assert [m.type for m in sent] == ["human", "ai", "tool", "tool", "human"]
    assert sorted(m.tool_call_id for m in sent if isinstance(m, ToolMessage)) == ["a", "b"]


async def test_nothing_is_changed_when_no_tool_call_is_hanging(scripted):
    model = scripted(AIMessage(content="Hello"))
    agent = build_agent(model, [], InMemorySaver())
    config = run_config("t1")
    await agent.ainvoke({"messages": [HumanMessage(content="hi")]}, config)
    before = await agent.aget_state(config)
    await close_interrupted_tool_calls(agent, config)
    after = await agent.aget_state(config)
    assert after.config == before.config
