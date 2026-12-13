"""Bridge between the AI SDK (`useChat`) wire format and the LangGraph agent.

`stream_ui_chat` runs the newest user message on its thread and turns the agent's stream into AI SDK UI
Message Stream chunks (https://ai-sdk.dev/docs/ai-sdk-ui/stream-protocol). `to_ui_messages` does the reverse
for a saved thread, so the UI can show it again.
"""

import json
import logging
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
from langchain.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from langgraph.types import Interrupt
from ollama import ResponseError as OllamaError

from june_backend.agent import claim, close_interrupted_tool_calls, ready_agent, release, run_config
from june_backend.agent.approvals import approval_part, pending, resume_command
from june_backend.exceptions import ConflictError, DomainError
from june_backend.models.chat import Answer, UIMessage
from june_backend.services.thread import thread_service

logger = logging.getLogger(__name__)

Chunk = dict[str, Any]


def _new_id() -> str:
    return uuid.uuid4().hex


def _parse_output(content: Any) -> Any:
    """Tool results are strings in the graph; send numbers/JSON back typed."""
    if isinstance(content, str):
        try:
            return json.loads(content)
        except ValueError:
            return content
    return content


def to_ui_messages(messages: list[AnyMessage]) -> list[UIMessage]:
    """Rebuild a saved conversation as UI messages: one assistant message per user turn, one step per LLM call."""
    ui_messages: list[UIMessage] = []
    assistant: UIMessage | None = None
    tool_parts: dict[str, dict[str, Any]] = {}
    for message in messages:
        if isinstance(message, HumanMessage):
            assistant = None
            ui_messages.append(UIMessage(id=message.id, role="user", parts=[{"type": "text", "text": message.text}]))
        elif isinstance(message, AIMessage):
            if assistant is None:
                assistant = UIMessage(id=message.id, role="assistant")
                ui_messages.append(assistant)
            assistant.parts.append({"type": "step-start"})
            reasoning = message.additional_kwargs.get("reasoning_content")
            if reasoning:
                assistant.parts.append({"type": "reasoning", "text": reasoning, "state": "done"})
            if message.text:
                assistant.parts.append({"type": "text", "text": message.text, "state": "done"})
            for call in message.tool_calls:
                part = {
                    "type": f"tool-{call['name']}",
                    "toolCallId": call["id"],
                    "state": "input-available",
                    "input": call["args"],
                }
                assistant.parts.append(part)
                tool_parts[call["id"]] = part
        elif isinstance(message, ToolMessage) and (part := tool_parts.get(message.tool_call_id)):
            if message.status == "error":
                part.update(state="output-error", errorText=str(message.content))
            else:
                part.update(state="output-available", output=_parse_output(message.content))
    return ui_messages


def with_approvals(messages: list[UIMessage], waiting: list[Interrupt]) -> list[UIMessage]:
    """Adds the questions a thread is still waiting on to its last assistant message, as the live stream does."""
    parts = [part for interrupt in waiting if (part := approval_part(interrupt))]
    if not parts:
        return messages
    if not messages or messages[-1].role != "assistant":
        messages = [*messages, UIMessage(id=_new_id(), role="assistant")]
    messages[-1].parts.extend(parts)
    return messages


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


def _update_chunks(node: str, update: dict[str, Any], parts: _PartTracker) -> list[Chunk]:
    """What one finished step of the coordinator means to the UI."""
    messages = update.get("messages") or []
    chunks: list[Chunk] = []
    if node == "tools":
        for tool_message in messages:
            if tool_message.status == "error":
                chunks.append(
                    {
                        "type": "tool-output-error",
                        "toolCallId": tool_message.tool_call_id,
                        "errorText": str(tool_message.content),
                    }
                )
            else:
                chunks.append(
                    {
                        "type": "tool-output-available",
                        "toolCallId": tool_message.tool_call_id,
                        "output": _parse_output(tool_message.content),
                    }
                )
        return chunks
    if not messages or not isinstance(messages[-1], AIMessage):
        return chunks
    last = messages[-1]
    if node != "model":
        # An answer that didn't come from the model, e.g. a limit that ended the run, is never streamed.
        if last.text:
            chunks += parts.delta("text", last.text)
        return chunks
    chunks += parts.close()
    for call in last.tool_calls:
        chunks.append(
            {"type": "tool-input-available", "toolCallId": call["id"], "toolName": call["name"], "input": call["args"]}
        )
    if last.tool_calls:
        chunks.append({"type": "finish-step"})
    return chunks


def _nested_chunks(node: str, update: dict[str, Any]) -> list[Chunk]:
    """The tool calls an agent made on the coordinator's behalf, shown as tool calls of their own."""
    messages = update.get("messages") or []
    if node == "tools":
        return _update_chunks(node, update, _PartTracker())
    if node != "model" or not messages or not isinstance(messages[-1], AIMessage):
        return []
    return [
        {"type": "tool-input-available", "toolCallId": call["id"], "toolName": call["name"], "input": call["args"]}
        for call in messages[-1].tool_calls
    ]


def _failure_text(exc: BaseException) -> str:
    """What to tell the user when a run failed for a reason outside the app's own checks."""
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, httpx.ConnectError | httpx.ConnectTimeout):
            return "I can't reach the AI model. If it runs on this computer, check that Ollama is running."
        if isinstance(exc, OllamaError):
            return f"The model's server refused the request: {exc.error}"
        exc = exc.__cause__ or exc.__context__
    return "The agent failed to produce a response."


async def _agent_chunks(thread_id: str, message: UIMessage | None, resume: dict[str, Answer] | None) -> AsyncIterator[Chunk]:
    parts = _PartTracker()
    step_open = True
    # An answer continues the message that asked the question, so it keeps that message's id.
    yield {"type": "start"} if resume else {"type": "start", "messageId": _new_id()}
    yield {"type": "start-step"}
    agent = await ready_agent()
    config = run_config(thread_id)

    try:
        waiting = await pending(agent, config)
        if resume is not None:
            payload: Any = resume_command(waiting, resume)
            for interrupt in waiting:  # the cards turn into the answers given
                if part := approval_part(interrupt, resume[interrupt.id].type):
                    yield part
        elif waiting:
            raise ConflictError("June is waiting for you to approve or reject an action. Answer that first.")
        else:
            assert message is not None
            await close_interrupted_tool_calls(agent, config)
            await thread_service.begin(thread_id, message.text)
            payload = {"messages": [HumanMessage(content=message.text)]}
        async for part in agent.astream(
            payload,
            stream_mode=["messages", "updates"],
            subgraphs=True,
            version="v2",
            config=config,
        ):
            if part["type"] == "messages":
                if part["ns"]:
                    continue  # words of an agent the coordinator asked; only its answer comes back as a tool result
                chunk, metadata = part["data"]
                if metadata.get("langgraph_node") != "model":
                    continue
                if not step_open:
                    yield {"type": "start-step"}
                    step_open = True
                reasoning = chunk.additional_kwargs.get("reasoning_content")
                if reasoning:
                    for out in parts.delta("reasoning", reasoning):
                        yield out
                if chunk.text:
                    for out in parts.delta("text", chunk.text):
                        yield out
                continue
            for node, update in part["data"].items():
                if node == "__interrupt__":
                    continue  # read from the thread's state afterwards
                for out in _nested_chunks(node, update or {}) if part["ns"] else _update_chunks(node, update or {}, parts):
                    if out["type"] == "text-start" and not step_open:
                        yield {"type": "start-step"}
                        step_open = True
                    yield out
                    if out["type"] == "finish-step":
                        step_open = False
    except DomainError as exc:
        # Written for the user, e.g. no model chosen yet.
        yield {"type": "error", "errorText": exc.message}
    except Exception as exc:
        logger.exception("Agent run failed")
        yield {"type": "error", "errorText": _failure_text(exc)}

    for out in parts.close():
        yield out
    try:
        for interrupt in await pending(agent, config):
            if part := approval_part(interrupt):
                yield part
    except Exception:
        logger.exception("Could not read what the thread is waiting on")
    if step_open:
        yield {"type": "finish-step"}
    yield {"type": "finish"}


async def _chunks(thread_id: str, message: UIMessage | None, resume: dict[str, Answer] | None) -> AsyncIterator[Chunk]:
    if not claim(thread_id):
        yield {"type": "start", "messageId": _new_id()}
        yield {"type": "error", "errorText": "June is still working on your last message. Wait for it to finish."}
        yield {"type": "finish"}
        return
    try:
        async for chunk in _agent_chunks(thread_id, message, resume):
            yield chunk
    finally:
        release(thread_id)


async def stream_ui_chat(
    thread_id: str, message: UIMessage | None = None, resume: dict[str, Answer] | None = None
) -> AsyncIterator[str]:
    """Server-sent events in the AI SDK UI Message Stream format: a reply to `message`, or what follows `resume`."""
    async for chunk in _chunks(thread_id, message, resume):
        yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
    yield "data: [DONE]\n\n"


@dataclass
class Outcome:
    """A whole run, for a client that doesn't stream (Telegram): the reply, any errors, and the open questions."""

    text: str
    errors: list[str]
    questions: list[Chunk]  # `data-approval` chunks still waiting for an answer


async def run_chat(
    thread_id: str, message: UIMessage | None = None, resume: dict[str, Answer] | None = None
) -> Outcome:
    """Run `message` (or the answers in `resume`) on a thread to the end and return what the user should see."""
    texts: list[str] = []
    errors: list[str] = []
    questions: dict[str, Chunk] = {}
    async for chunk in _chunks(thread_id, message, resume):
        if chunk["type"] == "text-start":
            texts.append("")
        elif chunk["type"] == "text-delta" and texts:
            texts[-1] += chunk["delta"]
        elif chunk["type"] == "error":
            errors.append(chunk["errorText"])
        elif chunk["type"] == "data-approval":
            if chunk["data"].get("decision"):
                questions.pop(chunk["id"], None)
            else:
                questions[chunk["id"]] = chunk
    return Outcome("\n\n".join(text.strip() for text in texts if text.strip()), errors, list(questions.values()))
