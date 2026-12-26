import asyncio

import httpx2
from conftest import TOKEN_ALICE, TOKEN_BOB, TOKEN_INVALID
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

BASE_URL = "http://127.0.0.1:8001"
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1.0"},
    },
}


async def _session_ping(app, token):
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        base_url=BASE_URL,
        headers={"Authorization": f"Bearer {token}"},
    ) as http_client:
        async with streamable_http_client(f"{BASE_URL}/mcp", http_client=http_client) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                return await session.call_tool("twiggy_ping", {})


def test_concurrent_requests_with_different_users(app_factory, commerce_api):
    app = app_factory()
    commerce_api.delay_seconds = 0.05

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app), base_url=BASE_URL
            ) as client:
                first, second = await asyncio.gather(
                    client.post(
                        "/mcp",
                        json=INITIALIZE,
                        headers={
                            **MCP_HEADERS,
                            "Authorization": f"Bearer {TOKEN_ALICE}",
                        },
                    ),
                    client.post(
                        "/mcp",
                        json=INITIALIZE,
                        headers={
                            **MCP_HEADERS,
                            "Authorization": f"Bearer {TOKEN_BOB}",
                        },
                    ),
                )
                return first, second

    first, second = asyncio.run(exercise())
    assert first.status_code == 200
    assert second.status_code == 200
    assert len(commerce_api.requests) == 2
    forwarded = {request.headers["authorization"] for request in commerce_api.requests}
    assert forwarded == {f"Bearer {TOKEN_ALICE}", f"Bearer {TOKEN_BOB}"}


def test_concurrent_valid_and_invalid_users_stay_isolated(app_factory, commerce_api):
    app = app_factory()
    commerce_api.delay_seconds = 0.05

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app), base_url=BASE_URL
            ) as client:
                valid, invalid = await asyncio.gather(
                    client.post(
                        "/mcp",
                        json=INITIALIZE,
                        headers={
                            **MCP_HEADERS,
                            "Authorization": f"Bearer {TOKEN_ALICE}",
                        },
                    ),
                    client.post(
                        "/mcp",
                        json=INITIALIZE,
                        headers={
                            **MCP_HEADERS,
                            "Authorization": f"Bearer {TOKEN_INVALID}",
                        },
                    ),
                )
                return valid, invalid

    valid, invalid = asyncio.run(exercise())
    assert valid.status_code == 200
    assert invalid.status_code == 401
    forwarded = {request.headers["authorization"] for request in commerce_api.requests}
    assert forwarded == {f"Bearer {TOKEN_ALICE}", f"Bearer {TOKEN_INVALID}"}


def test_concurrent_tool_invocations_forward_correct_token(app_factory, commerce_api):
    app = app_factory()
    commerce_api.delay_seconds = 0.02

    async def exercise():
        async with app.router.lifespan_context(app):
            return await asyncio.gather(
                _session_ping(app, TOKEN_ALICE),
                _session_ping(app, TOKEN_BOB),
            )

    alice_result, bob_result = asyncio.run(exercise())
    for result in (alice_result, bob_result):
        assert result.is_error is False
        assert result.structured_content == {
            "status": "pong",
            "service": "twiggy-genie-mcp",
        }
    forwarded = {request.headers["authorization"] for request in commerce_api.requests}
    assert forwarded == {f"Bearer {TOKEN_ALICE}", f"Bearer {TOKEN_BOB}"}


def test_no_authentication_state_retained_between_requests(app_factory, commerce_api):
    app = app_factory()

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app), base_url=BASE_URL
            ) as client:
                alice = await client.post(
                    "/mcp",
                    json=INITIALIZE,
                    headers={**MCP_HEADERS, "Authorization": f"Bearer {TOKEN_ALICE}"},
                )
                anonymous = await client.post("/mcp", json=INITIALIZE, headers=MCP_HEADERS)
                bob = await client.post(
                    "/mcp",
                    json=INITIALIZE,
                    headers={**MCP_HEADERS, "Authorization": f"Bearer {TOKEN_BOB}"},
                )
                return alice, anonymous, bob

    alice, anonymous, bob = asyncio.run(exercise())
    assert alice.status_code == 200
    assert anonymous.status_code == 401
    assert bob.status_code == 200
    assert [request.headers["authorization"] for request in commerce_api.requests] == [
        f"Bearer {TOKEN_ALICE}",
        f"Bearer {TOKEN_BOB}",
    ]
