import asyncio
import json

import httpx
import pytest

from app.clients.commerce import CommerceApiClient, CommerceResponse
from app.core.errors import (
    AuthenticationError,
    AuthorizationError,
    CommerceAPITimeoutError,
    CommerceAPIUnavailableError,
    ConflictError,
    RateLimitError,
    ResourceNotFoundError,
    UnexpectedUpstreamResponseError,
    ValidationError,
)

BASE_URL = "http://commerce.test:8000"
TOKEN = "test-bearer-token"


def run(coro):
    return asyncio.run(coro)


async def _call(handler, action):
    client = CommerceApiClient(
        base_url=BASE_URL,
        timeout_seconds=1.0,
        transport=httpx.MockTransport(handler),
    )
    async with client:
        return await action(client)


def test_methods_query_params_and_json_payloads():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"ok": True})

    async def action(client: CommerceApiClient):
        responses = [
            await client.get(
                "/api/restaurants",
                token=TOKEN,
                params={"city": "Pune", "page": 2},
            ),
            await client.post(
                "/api/cart/items",
                token=TOKEN,
                json={"dish_id": "dish-1", "quantity": 2},
            ),
            await client.put("/api/cart/budget", token=TOKEN, json={"hard_budget": "450.00"}),
            await client.patch("/api/cart/items/item-1", token=TOKEN, json={"quantity": 3}),
            await client.delete("/api/cart/items/item-1", token=TOKEN),
        ]
        return responses

    responses = run(_call(handler, action))

    assert all(
        response == CommerceResponse(status_code=200, data={"ok": True}) for response in responses
    )
    assert [request.method for request in requests] == ["GET", "POST", "PUT", "PATCH", "DELETE"]
    for request in requests:
        assert request.url.scheme == "http"
        assert request.url.host == "commerce.test"
        assert request.url.port == 8000
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
    assert str(requests[0].url) == "http://commerce.test:8000/api/restaurants?city=Pune&page=2"
    assert json.loads(requests[1].content) == {"dish_id": "dish-1", "quantity": 2}
    assert json.loads(requests[2].content) == {"hard_budget": "450.00"}
    assert json.loads(requests[3].content) == {"quantity": 3}
    assert requests[4].content == b""


def test_bearer_token_is_request_specific():
    seen_headers: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(request.headers["authorization"])
        return httpx.Response(200, json={"ok": True})

    async def action(client: CommerceApiClient):
        await client.get("/api/auth/me", token="token-a")
        await client.get("/api/auth/me", token="token-b")
        with pytest.raises(AuthenticationError):
            await client.get("/api/auth/me", token="")

    run(_call(handler, action))
    assert seen_headers == ["Bearer token-a", "Bearer token-b"]


@pytest.mark.parametrize("token", ["", "   ", "bad token", "bad\ntoken", "bad\x00token"])
def test_invalid_or_missing_token_is_rejected_before_request(token):
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={})

    async def action(client: CommerceApiClient):
        with pytest.raises(AuthenticationError):
            await client.get("/api/auth/me", token=token)

    run(_call(handler, action))
    assert calls == 0


def test_timeout_maps_to_structured_error_without_retry():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("timed out", request=request)

    async def action(client: CommerceApiClient):
        with pytest.raises(CommerceAPITimeoutError) as caught:
            await client.post("/api/orders", token=TOKEN, json={})
        return caught.value

    error = run(_call(handler, action))
    assert error.code == "commerce_api_timeout"
    assert error.upstream_status is None
    assert calls == 1
    assert TOKEN not in str(error)


def test_network_failure_maps_to_unavailable():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("connection refused", request=request)

    async def action(client: CommerceApiClient):
        with pytest.raises(CommerceAPIUnavailableError) as caught:
            await client.get("/api/restaurants", token=TOKEN)
        return caught.value

    error = run(_call(handler, action))
    assert error.code == "commerce_api_unavailable"
    assert calls == 1
    assert TOKEN not in str(error)


@pytest.mark.parametrize(
    ("status", "error_type"),
    [
        (400, ValidationError),
        (401, AuthenticationError),
        (403, AuthorizationError),
        (404, ResourceNotFoundError),
        (409, ConflictError),
        (422, ValidationError),
        (429, RateLimitError),
        (500, CommerceAPIUnavailableError),
        (502, CommerceAPIUnavailableError),
        (503, CommerceAPIUnavailableError),
    ],
)
def test_structured_status_mapping(status, error_type):
    def handler(request: httpx.Request) -> httpx.Response:
        headers = {"Retry-After": "30"} if status == 429 else None
        return httpx.Response(
            status,
            json={"error": {"code": "safe_code", "message": "Safe upstream message."}},
            headers=headers,
        )

    async def action(client: CommerceApiClient):
        with pytest.raises(error_type) as caught:
            await client.get("/api/resource", token=TOKEN)
        return caught.value

    error = run(_call(handler, action))
    assert error.upstream_status == status
    if status >= 500:
        assert error.upstream_code is None
        assert "Safe upstream message." not in str(error)
    else:
        assert error.upstream_code == "safe_code"
        assert error.message == "Safe upstream message."
    if status == 429:
        assert error.retry_after == 30.0


def test_unsafe_upstream_error_details_are_not_exposed():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "error": {
                    "code": "bad code with spaces!",
                    "message": "database password=secret-value\nstack trace",
                }
            },
        )

    async def action(client: CommerceApiClient):
        with pytest.raises(ValidationError) as caught:
            await client.get("/api/resource", token=TOKEN)
        return caught.value

    error = run(_call(handler, action))
    assert error.message == ValidationError.default_message
    assert error.upstream_code is None
    assert "secret-value" not in str(error)
    assert "stack trace" not in str(error)


def test_no_automatic_retry_of_non_idempotent_request():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, json={"error": {"code": "unavailable"}})

    async def action(client: CommerceApiClient):
        with pytest.raises(CommerceAPIUnavailableError):
            await client.post("/api/orders", token=TOKEN, json={"confirmation_token": "x"})

    run(_call(handler, action))
    assert calls == 1


def test_redirects_are_not_followed():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(302, headers={"Location": "http://evil.test/steal-token"})

    async def action(client: CommerceApiClient):
        with pytest.raises(UnexpectedUpstreamResponseError) as caught:
            await client.get("/api/restaurants", token=TOKEN)
        return caught.value

    error = run(_call(handler, action))
    assert error.upstream_status == 302
    assert len(requests) == 1
    assert requests[0].url.host == "commerce.test"
    assert requests[0].headers["authorization"] == f"Bearer {TOKEN}"


def test_non_json_success_response_is_unexpected():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json")

    async def action(client: CommerceApiClient):
        with pytest.raises(UnexpectedUpstreamResponseError) as caught:
            await client.get("/api/resource", token=TOKEN)
        return caught.value

    error = run(_call(handler, action))
    assert error.upstream_status == 200


def test_empty_success_response_returns_no_data():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(204)

    async def action(client: CommerceApiClient):
        return await client.delete("/api/cart", token=TOKEN)

    response = run(_call(handler, action))
    assert response == CommerceResponse(status_code=204, data=None)


@pytest.mark.parametrize(
    "path",
    [
        "http://evil.test/api",
        "https://evil.test/api",
        "//evil.test/api",
        "/api/../secret",
        "/api/./secret",
        "/api/resource?x=1",
        "/api/resource#fragment",
        "api/resource",
        "/api\\resource",
        "/api/resource with space",
    ],
)
def test_arbitrary_or_unsafe_paths_are_rejected(path):
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={})

    async def action(client: CommerceApiClient):
        with pytest.raises(ValueError):
            await client.get(path, token=TOKEN)

    run(_call(handler, action))
    assert calls == 0


def test_unsupported_method_is_rejected():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={})

    async def action(client: CommerceApiClient):
        with pytest.raises(ValueError):
            await client.request("TRACE", "/api/resource", token=TOKEN)

    run(_call(handler, action))


def test_client_lifecycle_and_resource_cleanup(app_factory):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": "11111111-1111-1111-1111-111111111111"})

    async def exercise():
        client = CommerceApiClient(
            base_url=BASE_URL,
            timeout_seconds=1.0,
            transport=httpx.MockTransport(handler),
        )
        with pytest.raises(CommerceAPIUnavailableError):
            await client.get("/api/resource", token=TOKEN)
        await client.start()
        assert client.is_closed is False
        await client.get("/api/resource", token=TOKEN)
        await client.aclose()
        assert client.is_closed is True
        await client.aclose()
        assert client.is_closed is True
        with pytest.raises(CommerceAPIUnavailableError):
            await client.get("/api/resource", token=TOKEN)

    run(exercise())


def test_app_lifespan_starts_and_closes_commerce_client(app_factory):
    app = app_factory()

    async def exercise():
        async with app.router.lifespan_context(app):
            client = app.state.commerce_client
            assert client.is_closed is False
        return client

    client = run(exercise())
    assert client.is_closed is True
