"""What a saved conversation (thread) needs around each run: its config, one run at a time, and repair.

The agent keeps every thread's messages itself, under the thread id, so a request only sends the new message.
"""

from typing import Any

from langchain.messages import AIMessage, AnyMessage, ToolMessage

from june_backend.agent.approvals import waiting_on
from june_backend.agent.tracing import trace_config

_INTERRUPTED = "This run was interrupted before the tool finished. It may or may not have taken effect."

_running: set[str] = set()

def run_config(thread_id: str) -> dict[str, Any]:
    """Run config for one agent run on a thread; pass it as `config=` to `astream`/`aget_state`."""
    return {"configurable": {"thread_id": thread_id}, **trace_config()}


def claim(thread_id: str) -> bool:
    """Reserve the thread for a run. Two runs on one thread would interleave their messages."""
    if thread_id in _running:
        return False
    _running.add(thread_id)
    return True


def release(thread_id: str) -> None:
    _running.discard(thread_id)


def is_running(thread_id: str) -> bool:
    return thread_id in _running


def unanswered_tool_calls(messages: list[AnyMessage]) -> list[ToolMessage]:
    """Error results for tool calls at the end of the conversation that never got a result."""
    answered: set[str] = set()
    for message in reversed(messages):
        if isinstance(message, ToolMessage):
            answered.add(message.tool_call_id)
        elif isinstance(message, AIMessage):
            return [
                ToolMessage(content=_INTERRUPTED, tool_call_id=call["id"], status="error")
                for call in message.tool_calls
                if call["id"] not in answered
            ]
        else:
            return []
    return []


async def close_interrupted_tool_calls(agent: Any, config: dict[str, Any]) -> None:
    """Answer tool calls left hanging by a run that was cut off (the browser closed, the backend stopped).

    Models reject a conversation where a tool call has no result, so without this the thread would fail
    on every later message. The results are saved as if the tool node itself had finished.
    """
    state = await agent.aget_state(config)
    if waiting_on(state):
        return  # waiting for the user's answer, not cut off
    missing = unanswered_tool_calls(state.values.get("messages", []))
    if missing and state.next:
        await agent.aupdate_state(config, {"messages": missing}, as_node=state.next[0])
