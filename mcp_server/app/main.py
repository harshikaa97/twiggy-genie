import logging

import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.core.config import Settings, get_settings
from app.tools.diagnostics import register_diagnostics_tools

SERVICE_NAME = "twiggy-genie-mcp"


def create_mcp_server(settings: Settings) -> MCPServer:
    logging.getLogger("twiggy_mcp").setLevel(settings.log_level)
    server = MCPServer(
        name="Twiggy Genie MCP",
        instructions="Twiggy Genie food ordering tools.",
        version="0.1.0",
        log_level=settings.log_level,
    )
    register_diagnostics_tools(server)

    @server.custom_route("/health", methods=["GET"], name="health")
    async def health(request: Request) -> Response:
        return JSONResponse(
            {"status": "ok", "service": SERVICE_NAME, "environment": settings.app_env}
        )

    return server


def create_app(settings: Settings | None = None) -> Starlette:
    settings = settings or get_settings()
    server = create_mcp_server(settings)
    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        host=settings.mcp_host,
    )
    app.state.mcp_server = server
    app.state.settings = settings
    return app


app = create_app()


def run() -> None:
    settings = app.state.settings
    uvicorn.run(
        app,
        host=settings.mcp_host,
        port=settings.mcp_port,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    run()
