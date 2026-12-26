import asyncio
from contextlib import asynccontextmanager

import httpx2
from conftest import TOKEN_ALICE
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

BASE_URL = "http://127.0.0.1:8001"


@asynccontextmanager
async def mcp_session(app, token):
    async with app.router.lifespan_context(app):
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            base_url=BASE_URL,
            headers={"Authorization": f"Bearer {token}"},
        ) as http_client:
            async with streamable_http_client(
                f"{BASE_URL}/mcp", http_client=http_client
            ) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    yield session


def test_mcp_initialize_over_streamable_http(app_factory, commerce_api):
    app = app_factory()

    async def exercise():
        async with mcp_session(app, TOKEN_ALICE) as session:
            result = await session.initialize()
            assert result.server_info.name == "Twiggy Genie MCP"
            assert result.server_info.version == "0.1.0"
            assert result.protocol_version

    asyncio.run(exercise())
    assert commerce_api.requests
    assert all(
        request.headers["authorization"] == f"Bearer {TOKEN_ALICE}"
        for request in commerce_api.requests
    )


def test_mcp_tool_discovery(app_factory, commerce_api):
    app = app_factory()

    async def exercise():
        async with mcp_session(app, TOKEN_ALICE) as session:
            await session.initialize()
            result = await session.list_tools()
            tools = {tool.name: tool for tool in result.tools}
            assert "twiggy_ping" in tools
            assert tools["twiggy_ping"].annotations.read_only_hint is True

    asyncio.run(exercise())
    assert commerce_api.requests


def test_twiggy_ping_invocation(app_factory, commerce_api):
    app = app_factory()

    async def exercise():
        async with mcp_session(app, TOKEN_ALICE) as session:
            await session.initialize()
            result = await session.call_tool("twiggy_ping", {})
            assert result.is_error is False
            assert result.structured_content == {
                "status": "pong",
                "service": "twiggy-genie-mcp",
            }
            assert TOKEN_ALICE not in result.model_dump_json()

    asyncio.run(exercise())
    assert commerce_api.requests
