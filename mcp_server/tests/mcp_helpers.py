import asyncio
from contextlib import asynccontextmanager

import httpx2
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


def run_session(app, token, action):
    async def exercise():
        async with mcp_session(app, token) as session:
            await session.initialize()
            return await action(session)

    return asyncio.run(exercise())


def call_tools(app, token, *calls):
    async def action(session):
        results = []
        for name, arguments in calls:
            results.append(await session.call_tool(name, arguments or {}))
        return results if len(results) > 1 else results[0]

    return run_session(app, token, action)


def list_tools(app, token):
    async def action(session):
        return await session.list_tools()

    return run_session(app, token, action)


def run_concurrent(app, calls):
    async def one(token, name, arguments):
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            base_url=BASE_URL,
            headers={"Authorization": f"Bearer {token}"},
        ) as http_client:
            async with streamable_http_client(
                f"{BASE_URL}/mcp", http_client=http_client
            ) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    await session.initialize()
                    return await session.call_tool(name, arguments or {})

    async def exercise():
        async with app.router.lifespan_context(app):
            return await asyncio.gather(*(one(*call) for call in calls))

    return asyncio.run(exercise())
