from collections.abc import Callable

from fastmcp import FastMCP

from june_backend.mcp_server.calendar import build_calendar_mcp
from june_backend.mcp_server.finance import build_finance_mcp
from june_backend.mcp_server.notes import build_notes_mcp

# Every MCP server in this app, by name. A server is served at /mcp/<name>; add new ones here.
# Each builder takes `secured`: True for the HTTP endpoint, False for the in-app agent.
SERVER_BUILDERS: dict[str, Callable[..., FastMCP]] = {"finance": build_finance_mcp, "notes": build_notes_mcp, "calendar": build_calendar_mcp}

__all__ = ["SERVER_BUILDERS"]
