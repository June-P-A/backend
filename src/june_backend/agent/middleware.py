"""What every agent is built with: its model, its instructions, and limits on what a run may do."""

import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from langchain.agents.middleware import (
    AgentMiddleware,
    ModelCallLimitMiddleware,
    ToolCallLimitMiddleware,
    ToolErrorMiddleware,
    dynamic_prompt,
)
from langchain.messages import ToolMessage
from langgraph.errors import GraphBubbleUp

from june_backend import config
from june_backend.agent.models import models_for
from june_backend.models.llm import AgentName

logger = logging.getLogger(__name__)

_PROMPTS = Path(__file__).parent / "prompts"


class AgentModelMiddleware(AgentMiddleware):
    """Runs the agent on the model chosen for it in the settings, and on its fallback if that one fails.

    The choice is read on every model call, so a change applies from the next message.
    """

    def __init__(self, agent: AgentName) -> None:
        super().__init__()
        self._agent = agent

    async def awrap_model_call(self, request: Any, handler: Callable[[Any], Awaitable[Any]]) -> Any:
        primary, fallback = await models_for(self._agent)
        try:
            return await handler(request.override(model=primary))
        except Exception:
            if fallback is None:
                raise
            logger.warning("The %s's model failed; answering with its fallback", self._agent, exc_info=True)
            return await handler(request.override(model=fallback))


def _result_text(message: ToolMessage) -> str:
    """The tool result as text. An empty MCP result (e.g. an empty list) has no text, only structured data."""
    if message.text:
        return message.text
    structured = (message.artifact or {}).get("structured_content") if isinstance(message.artifact, dict) else None
    if structured is None:
        return "No result."
    # MCP wraps non-object results (lists) as {"result": ...}; the text form of a result is unwrapped.
    if isinstance(structured, dict) and set(structured) == {"result"}:
        structured = structured["result"]
    return json.dumps(structured)


class TextToolResults(AgentMiddleware):
    """Gives the model every tool result as text; it can't make anything of an empty one."""

    async def awrap_tool_call(self, request: Any, handler: Callable[[Any], Awaitable[Any]]) -> Any:
        result = await handler(request)
        if not isinstance(result, ToolMessage):
            return result
        return ToolMessage(
            content=_result_text(result), tool_call_id=result.tool_call_id, name=result.name, status=result.status
        )


def _tool_failed(exc: Exception, request: Any) -> str | None:
    """A tool that fails is reported to the model, so it can recover and the UI can show what went wrong."""
    if isinstance(exc, GraphBubbleUp):  # a pause or hand-off, not a failure
        return None
    logger.warning("Tool %s raised", request.tool_call["name"], exc_info=exc)
    return str(exc) or type(exc).__name__


def tool_safety() -> list[AgentMiddleware]:
    return [TextToolResults(), ToolErrorMiddleware(_tool_failed)]


def run_limits(model_calls: int, tool_calls: int) -> list[AgentMiddleware]:
    """Stop a run that loops. Without this a model stuck calling tools would run for minutes and fill the
    saved conversation with failed calls. Reaching the model limit ends the run with a message saying so;
    reaching the tool limit refuses further calls and tells the model.
    """
    return [
        ModelCallLimitMiddleware(run_limit=model_calls, exit_behavior="end"),
        ToolCallLimitMiddleware(run_limit=tool_calls, exit_behavior="continue"),
    ]


def today() -> str:
    now = datetime.now(config.TIMEZONE) if config.TIMEZONE else datetime.now().astimezone()
    return f"{now:%A, %d %B %Y}, {now:%H:%M} ({now.tzname()})"


def instructions(
    name: str, pinned: Callable[[], Awaitable[str]] | None = None, values: Mapping[str, str] | None = None
) -> AgentMiddleware:
    """The agent's system prompt, from `prompts/<name>.md`, filled in on every model call.

    `{today}` becomes the date and time. `{pinned}` becomes what `pinned` returns, if given, e.g. things the user
    wants always kept in mind; a failure to get it must not stop the agent from answering. `values` fills in other
    placeholders, e.g. `{"{job}": "..."}`.
    """
    template = (_PROMPTS / f"{name}.md").read_text(encoding="utf-8").strip()

    @dynamic_prompt
    async def system_prompt(request: Any) -> str:
        extra = ""
        if pinned is not None:
            try:
                extra = await pinned()
            except Exception:
                logger.warning("Could not read the pinned notes", exc_info=True)
        text = template.replace("{today}", today()).replace("{pinned}", extra)
        for placeholder, value in (values or {}).items():
            text = text.replace(placeholder, value)
        return text.strip()

    return system_prompt
