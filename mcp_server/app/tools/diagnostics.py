from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations


def register_diagnostics_tools(server: MCPServer) -> None:
    """Register temporary read-only tools used to verify MCP wiring."""

    @server.tool(
        name="twiggy_ping",
        description="Read-only diagnostic tool. Returns pong and the MCP service name.",
        annotations=ToolAnnotations(readOnlyHint=True),
    )
    def twiggy_ping() -> dict[str, str]:
        return {"status": "pong", "service": "twiggy-genie-mcp"}
