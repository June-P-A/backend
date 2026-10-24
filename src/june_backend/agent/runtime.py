"""Builds the agent once at startup, because MCP tools can only be loaded asynchronously."""

import logging
from collections.abc import AsyncIterator, Iterable
from contextlib import AsyncExitStack, asynccontextmanager

from langchain.mcp import MCPAdapter
from langchain_core.tools import BaseTool

from june_backend import config
from june_backend.agent.graph import build_agent
from june_backend.agent.tools import tools as calculator_tools
from june_backend.mcp_server import SERVER_BUILDERS

logger = logging.getLogger(__name__)

_agent = None


def get_agent():
    if _agent is None:
        raise RuntimeError("The agent is not ready; it is built when the app starts")
    return _agent


def _needs_no_confirmation(tool: BaseTool) -> bool:
    """True for tools that are read-only or explicitly non-destructive.

    The agent can't yet ask the user to approve an action, so anything that might destroy data,
    including a tool that doesn't say, is kept away from it.
    """
    hints = ((tool.metadata or {}).get("mcp", {}).get("tool", {}).get("annotations")) or {}
    return hints.get("read_only_hint") is True or hints.get("destructive_hint") is False


def _allowed(tools: Iterable[BaseTool]) -> list[BaseTool]:
    wanted = set(config.MCP_AGENT_TOOLS)
    found = []
    for tool in tools:
        if not _needs_no_confirmation(tool):
            continue
        if "*" in wanted or tool.name in wanted:
            found.append(tool)
    missing = wanted - {"*"} - {tool.name for tool in found}
    if missing:
        logger.warning("MCP_AGENT_TOOLS names tools that are unknown or not allowed: %s", sorted(missing))
    return found


@asynccontextmanager
async def agent_lifespan() -> AsyncIterator[None]:
    """Connect the agent to the MCP servers (in this process, so no network or API key) and build it."""
    global _agent
    async with AsyncExitStack() as stack:
        mcp_tools: list[BaseTool] = []
        for build_server in SERVER_BUILDERS.values():
            adapter = await stack.enter_async_context(MCPAdapter(build_server(secured=False)))
            mcp_tools += await adapter.list_tools()
        tools = [*calculator_tools, *_allowed(mcp_tools)]
        logger.info("Agent tools: %s", ", ".join(tool.name for tool in tools))
        _agent = build_agent(tools)
        try:
            yield
        finally:
            _agent = None
