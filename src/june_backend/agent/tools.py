"""Helpers for giving an agent its tools: MCP tools picked by name, and another agent as a tool."""

import logging
from collections.abc import Iterable, Sequence
from typing import Any

from langchain.agents.middleware import AgentMiddleware, HumanInTheLoopMiddleware
from langchain.messages import HumanMessage
from langchain.tools import tool
from langchain_core.tools import BaseTool

logger = logging.getLogger(__name__)


def _hints(tool: BaseTool) -> dict[str, Any]:
    return ((tool.metadata or {}).get("mcp", {}).get("tool", {}).get("annotations")) or {}


def _is_read_only(tool: BaseTool) -> bool:
    return _hints(tool).get("read_only_hint") is True


def _is_write(tool: BaseTool) -> bool:
    """Changes something, but nothing that can't be edited back: the user approves the call first."""
    hints = _hints(tool)
    return hints.get("read_only_hint") is not True and hints.get("destructive_hint") is False


def _is_destructive(tool: BaseTool) -> bool:
    """Deletes or deactivates something. These ask the user themselves (see `confirm_destructive`)."""
    hints = _hints(tool)
    return hints.get("read_only_hint") is not True and hints.get("destructive_hint") is True


def allowed(tools: Iterable[BaseTool], names: Sequence[str]) -> list[BaseTool]:
    """The tools called `names`, if they say what kind of tool they are. Names that don't match are logged.

    A tool without hints is left out: nothing says whether it asks before it acts.
    """
    wanted = set(names)
    found = [
        tool
        for tool in tools
        if tool.name in wanted and (_is_read_only(tool) or _is_write(tool) or _is_destructive(tool))
    ]
    missing = wanted - {tool.name for tool in found}
    if missing:
        logger.warning("Tools that are unknown or don't say what they do were left out: %s", sorted(missing))
    return found


def approvals(tools: Iterable[BaseTool], without: Sequence[str] = ()) -> list[AgentMiddleware]:
    """Makes the user approve (or edit, or reject) every write among `tools` before it runs, except `without`.

    Deleting tools are not listed: they ask for confirmation themselves, and asking twice would be tiresome.
    Whatever tool is added later is gated by what it is, not by remembering to list it.
    """
    gated = [tool.name for tool in tools if _is_write(tool) and tool.name not in without]
    if not gated:
        return []
    return [
        HumanInTheLoopMiddleware(
            interrupt_on={name: {"allowed_decisions": ["approve", "edit", "reject"]} for name in gated},
            interrupt_mode="per_call",
        )
    ]


def ask_agent(name: str, description: str, agent: Any) -> BaseTool:
    """Another agent as a tool. It starts fresh on each call and only its final answer comes back."""

    @tool(name, description=description)
    async def ask(task: str) -> str:
        result = await agent.ainvoke({"messages": [HumanMessage(content=task)]})
        return result["messages"][-1].text or "It gave no answer."

    return ask
