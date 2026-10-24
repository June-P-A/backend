from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from fastmcp import FastMCP
from fastmcp.server.auth import AuthCheck, require_scopes
from mcp.types import ToolAnnotations

from june_backend.mcp_server.core.errors import CONFIRM_TIMEOUT_SECONDS, TOOL_TIMEOUT_SECONDS, guarded

_READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
_WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
_DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)

Tool = Callable[..., Awaitable[Any]]


@dataclass(frozen=True)
class ToolScopes:
    """The scope a bearer token needs for each kind of tool."""

    read: str
    write: str
    delete: str


class Toolkit:
    """Registers tools on a server with the right safety settings for their kind.

    - `read`: needs the read scope; shown to clients as read-only.
    - `write`: needs the write scope.
    - `destructive`: needs the delete scope and must ask the user to confirm (see `confirm_destructive`).

    Every tool body is wrapped with `guarded`, so errors reach the model as safe messages. Scope checks
    only apply to a `secured` server, i.e. the one exposed over HTTP; the in-process server used by the
    agent is never reachable from the network and has no tokens to check.
    """

    def __init__(self, mcp: FastMCP, scopes: ToolScopes, *, secured: bool) -> None:
        self._mcp = mcp
        self._scopes = scopes
        self._secured = secured

    def read(self, tool: Tool) -> Tool:
        return self._add(tool, self._scopes.read, _READ, TOOL_TIMEOUT_SECONDS)

    def write(self, tool: Tool) -> Tool:
        return self._add(tool, self._scopes.write, _WRITE, TOOL_TIMEOUT_SECONDS)

    def destructive(self, tool: Tool) -> Tool:
        return self._add(tool, self._scopes.delete, _DESTRUCTIVE, CONFIRM_TIMEOUT_SECONDS)

    def _add(self, tool: Tool, scope: str, annotations: ToolAnnotations, timeout: float) -> Tool:
        auth: AuthCheck | None = require_scopes(scope) if self._secured else None
        self._mcp.tool(guarded(timeout)(tool), name=tool.__name__, annotations=annotations, auth=auth)
        return tool
