"""Bridge between the AI SDK (`useChat`) wire format and the LangGraph agent.

`to_langchain_messages` turns the UI messages the client resends on every turn
into agent messages, and `stream_ui_chat` turns the agent's stream into AI SDK
UI Message Stream chunks (https://ai-sdk.dev/docs/ai-sdk-ui/stream-protocol).
"""

import json
import logging
import uuid
from collections.abc import AsyncIterator
from typing import Any

from langchain.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage

from june_backend.agent import get_agent, trace_config
from june_backend.models.chat import UIMessage

logger = logging.getLogger(__name__)

Chunk = dict[str, Any]

_DONE_STATES = {"output-available", "output-error"}


def _new_id() -> str:
    return uuid.uuid4().hex


def _is_tool_part(part: dict[str, Any]) -> bool:
    return part.get("type") == "dynamic-tool" or str(part.get("type", "")).startswith(
        "tool-"
    )


def _tool_name(part: dict[str, Any]) -> str:
    if part["type"] == "dynamic-tool":
        return part["toolName"]
    return part["type"].removeprefix("tool-")


def _text_of(parts: list[dict[str, Any]]) -> str:
    return "".join(p.get("text", "") for p in parts if p.get("type") == "text")


def _stringify(output: Any) -> str:
    return output if isinstance(output, str) else json.dumps(output)


def to_langchain_messages(ui_messages: list[UIMessage]) -> list[AnyMessage]:
    """Rebuild the conversation (including finished tool calls) for the agent."""
    messages: list[AnyMessage] = []
    for ui_message in ui_messages:
        if ui_message.role == "user":
            text = _text_of(ui_message.parts)
            if text:
                messages.append(HumanMessage(content=text))
        elif ui_message.role == "assistant":
            # One AI message per agent step; `step-start` parts separate them.
            steps: list[list[dict[str, Any]]] = [[]]
            for part in ui_message.parts:
                if part.get("type") == "step-start":
                    if steps[-1]:
                        steps.append([])
                else:
                    steps[-1].append(part)
            for step in steps:
                tool_parts = [
                    p for p in step if _is_tool_part(p) and p.get("state") in _DONE_STATES
                ]
                text = _text_of(step)
                if not text and not tool_parts:
                    continue
                messages.append(
                    AIMessage(
                        content=text,
                        tool_calls=[
                            {
                                "id": p["toolCallId"],
                                "name": _tool_name(p),
                                "args": p.get("input") or {},
                            }
                            for p in tool_parts
                        ],
                    )
                )
                for p in tool_parts:
                    failed = p["state"] == "output-error"
                    messages.append(
                        ToolMessage(
                            content=(
                                p.get("errorText", "Tool failed")
                                if failed
                                else _stringify(p.get("output"))
                            ),
                            tool_call_id=p["toolCallId"],
                            status="error" if failed else "success",
                        )
                    )
    return messages


def _parse_output(content: Any) -> Any:
    """Tool results are strings in the graph; send numbers/JSON back typed."""
    if isinstance(content, str):
        try:
            return json.loads(content)
        except ValueError:
            return content
    return content


class _PartTracker:
    """Keeps at most one reasoning/text block open and emits its start/end."""

    def __init__(self) -> None:
        self._kind: str | None = None
        self._id = ""

    def delta(self, kind: str, text: str) -> list[Chunk]:
        chunks: list[Chunk] = []
        if self._kind != kind:
            chunks += self.close()
            self._kind, self._id = kind, _new_id()
            chunks.append({"type": f"{kind}-start", "id": self._id})
        chunks.append({"type": f"{kind}-delta", "id": self._id, "delta": text})
        return chunks

    def close(self) -> list[Chunk]:
        if self._kind is None:
            return []
        chunk = {"type": f"{self._kind}-end", "id": self._id}
        self._kind = None
        return [chunk]


async def _chunks(ui_messages: list[UIMessage]) -> AsyncIterator[Chunk]:
    parts = _PartTracker()
    step_open = True
    yield {"type": "start", "messageId": _new_id()}
    yield {"type": "start-step"}

    try:
        async for mode, payload in get_agent().astream(
            {"messages": to_langchain_messages(ui_messages)},
            stream_mode=["messages", "updates"],
            config=trace_config(),
        ):
            if mode == "messages":
                message, metadata = payload
                if metadata.get("langgraph_node") != "llm_call":
                    continue
                reasoning = message.additional_kwargs.get("reasoning_content")
                if reasoning:
                    for chunk in parts.delta("reasoning", reasoning):
                        yield chunk
                if message.text:
                    for chunk in parts.delta("text", message.text):
                        yield chunk
            elif "llm_call" in payload:
                for chunk in parts.close():
                    yield chunk
                tool_calls = payload["llm_call"]["messages"][-1].tool_calls
                for call in tool_calls:
                    yield {
                        "type": "tool-input-available",
                        "toolCallId": call["id"],
                        "toolName": call["name"],
                        "input": call["args"],
                    }
                if tool_calls:
                    yield {"type": "finish-step"}
                    step_open = False
            elif "tool_node" in payload:
                for tool_message in payload["tool_node"]["messages"]:
                    if tool_message.status == "error":
                        yield {
                            "type": "tool-output-error",
                            "toolCallId": tool_message.tool_call_id,
                            "errorText": str(tool_message.content),
                        }
                    else:
                        yield {
                            "type": "tool-output-available",
                            "toolCallId": tool_message.tool_call_id,
                            "output": _parse_output(tool_message.content),
                        }
                yield {"type": "start-step"}
                step_open = True
    except Exception:
        logger.exception("Agent run failed")
        yield {
            "type": "error",
            "errorText": "The agent failed to produce a response.",
        }

    for chunk in parts.close():
        yield chunk
    if step_open:
        yield {"type": "finish-step"}
    yield {"type": "finish"}


async def stream_ui_chat(ui_messages: list[UIMessage]) -> AsyncIterator[str]:
    """Server-sent events in the AI SDK UI Message Stream format."""
    async for chunk in _chunks(ui_messages):
        yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
    yield "data: [DONE]\n\n"
