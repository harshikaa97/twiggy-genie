from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.context import Context
from mcp.types import ToolAnnotations

from app.core.auth import current_auth


def register_diagnostics_tools(server: MCPServer) -> None:
    """Register temporary read-only tools used to verify MCP wiring."""

    @server.tool(
        name="twiggy_ping",
        description="Read-only diagnostic tool. Returns pong and the MCP service name.",
        annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True, destructiveHint=False),
    )
    def twiggy_ping(ctx: Context) -> dict[str, str]:
        current_auth(ctx)
        return {"status": "pong", "service": "twiggy-genie-mcp"}
