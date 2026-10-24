from fastmcp import FastMCP
from fastmcp.server.middleware.rate_limiting import RateLimitingMiddleware

from june_backend import config
from june_backend.mcp_server.core.audit import AuditMiddleware
from june_backend.mcp_server.core.auth import ApiKeyVerifier
from june_backend.mcp_server.core.errors import ToolErrorMiddleware

# One person uses this app, so a single shared limit is enough to stop a runaway client or loop.
_REQUESTS_PER_SECOND = 5
_BURST = 20


def new_server(name: str, instructions: str, *, secured: bool) -> FastMCP:
    """Create an MCP server with the shared security and error handling.

    `secured` servers are exposed over HTTP and require a bearer token. The unsecured variant exists
    for the in-app agent, which calls it inside this process and must never be mounted on the web app.
    """
    return FastMCP(
        name,
        instructions=instructions,
        auth=ApiKeyVerifier(config.MCP_API_KEY, config.MCP_API_KEY_SCOPES) if secured else None,
        # Anything not turned into a ToolError (see `guarded`) is hidden from the model.
        mask_error_details=True,
        strict_input_validation=True,
        # The first middleware is the outermost one.
        middleware=[
            ToolErrorMiddleware(),
            RateLimitingMiddleware(
                max_requests_per_second=_REQUESTS_PER_SECOND, burst_capacity=_BURST, global_limit=True
            ),
            AuditMiddleware(),
        ],
    )
