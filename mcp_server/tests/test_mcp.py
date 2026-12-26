import asyncio
from contextlib import asynccontextmanager

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.core.config import Settings
from app.main import create_app

BASE_URL = "http://127.0.0.1:8001"


@asynccontextmanager
async def mcp_session():
    settings = Settings(_env_file=None, app_env="test")
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url=BASE_URL
        ) as http_client:
            async with streamable_http_client(
                f"{BASE_URL}/mcp", http_client=http_client
            ) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    yield session


def test_mcp_initialize_over_streamable_http():
    async def exercise():
        async with mcp_session() as session:
            result = await session.initialize()
            assert result.server_info.name == "Twiggy Genie MCP"
            assert result.server_info.version == "0.1.0"
            assert result.protocol_version

    asyncio.run(exercise())


def test_mcp_tool_discovery():
    async def exercise():
        async with mcp_session() as session:
            await session.initialize()
            result = await session.list_tools()
            tools = {tool.name: tool for tool in result.tools}
            assert "twiggy_ping" in tools
            assert tools["twiggy_ping"].annotations.read_only_hint is True

    asyncio.run(exercise())


def test_twiggy_ping_invocation():
    async def exercise():
        async with mcp_session() as session:
            await session.initialize()
            result = await session.call_tool("twiggy_ping", {})
            assert result.is_error is False
            assert result.structured_content == {
                "status": "pong",
                "service": "twiggy-genie-mcp",
            }

    asyncio.run(exercise())
