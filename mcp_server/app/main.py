import logging
from contextlib import asynccontextmanager

import httpx
import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.clients.commerce import CommerceApiClient
from app.core.auth import AuthenticationMiddleware
from app.core.config import Settings, get_settings
from app.tools.cart import register_cart_tools
from app.tools.diagnostics import register_diagnostics_tools
from app.tools.discovery import register_discovery_tools
from app.tools.orders import register_order_tools
from app.tools.profile import register_profile_tools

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
    register_profile_tools(server)
    register_discovery_tools(server)
    register_cart_tools(server)
    register_order_tools(server)

    @server.custom_route("/health", methods=["GET"], name="health")
    async def health(request: Request) -> Response:
        return JSONResponse(
            {"status": "ok", "service": SERVICE_NAME, "environment": settings.app_env}
        )

    return server


def create_app(
    settings: Settings | None = None,
    *,
    commerce_transport: httpx.AsyncBaseTransport | None = None,
) -> Starlette:
    settings = settings or get_settings()
    server = create_mcp_server(settings)
    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        host=settings.mcp_host,
    )
    base_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app: Starlette):
        client = CommerceApiClient(
            base_url=settings.commerce_api_base_url,
            timeout_seconds=settings.commerce_api_timeout_seconds,
            transport=commerce_transport,
        )
        await client.start()
        app.state.commerce_client = client
        try:
            async with base_lifespan(app):
                yield
        finally:
            await client.aclose()

    app.router.lifespan_context = lifespan
    app.add_middleware(AuthenticationMiddleware)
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
