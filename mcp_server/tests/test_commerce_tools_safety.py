import logging
import re

import httpx
import pytest
from conftest import ALICE_ID, TOKEN_ALICE, TOKEN_BOB
from mcp_helpers import call_tools, run_concurrent, run_session

UUID_IN_PATH = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


def _body(request: httpx.Request) -> dict:
    import json

    return json.loads(request.content or b"{}")


def _run_flow(app, token, flow):
    async def action(session):
        return await flow(session)

    return run_session(app, token, action)


def test_every_cart_and_order_tool_forwards_the_authenticated_users_token(
    app_factory, commerce_api
):
    app = app_factory()

    async def flow(session):
        results = {}
        results["get_cart"] = await session.call_tool("get_cart", {})
        added = await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2})
        results["add_to_cart"] = added
        first_item = added.structured_content["items"][0]["item_id"]
        results["update_cart_item"] = await session.call_tool(
            "update_cart_item", {"item_id": first_item, "quantity": 3}
        )
        results["set_cart_budget"] = await session.call_tool(
            "set_cart_budget", {"hard_budget": "1000"}
        )
        preview = await session.call_tool("preview_order", {})
        results["preview_order"] = preview
        confirmation = await session.call_tool(
            "confirm_order",
            {
                "preview_id": preview.structured_content["preview_id"],
                "stage": "ordinary",
                "confirmed": True,
            },
        )
        results["confirm_order"] = confirmation
        placed = await session.call_tool(
            "place_order",
            {"confirmation_token": confirmation.structured_content["confirmation_token"]},
        )
        results["place_order"] = placed
        results["get_order_status"] = await session.call_tool(
            "get_order_status", {"order_id": placed.structured_content["order_id"]}
        )
        results["list_orders"] = await session.call_tool("list_orders", {})
        coffee = await session.call_tool("add_to_cart", {"dish_id": "D0002", "quantity": 1})
        second_item = coffee.structured_content["items"][0]["item_id"]
        results["remove_cart_item"] = await session.call_tool(
            "remove_cart_item", {"item_id": second_item}
        )
        results["clear_cart"] = await session.call_tool("clear_cart", {})
        return results, first_item, placed.structured_content["order_id"]

    results, first_item, order_id = _run_flow(app, TOKEN_ALICE, flow)
    assert all(result.is_error is False for result in results.values())
    assert set(results) == {
        "get_cart",
        "add_to_cart",
        "update_cart_item",
        "remove_cart_item",
        "clear_cart",
        "set_cart_budget",
        "preview_order",
        "confirm_order",
        "place_order",
        "get_order_status",
        "list_orders",
    }
    data_requests = [
        request for request in commerce_api.requests if request.url.path != "/api/auth/me"
    ]
    assert all(
        request.headers["authorization"] == f"Bearer {TOKEN_ALICE}" for request in data_requests
    )
    observed = {
        (request.method, UUID_IN_PATH.sub("{id}", request.url.path)) for request in data_requests
    }
    assert observed == {
        ("GET", "/api/cart"),
        ("POST", "/api/cart/items"),
        ("PATCH", "/api/cart/items/{id}"),
        ("DELETE", "/api/cart/items/{id}"),
        ("DELETE", "/api/cart"),
        ("PUT", "/api/cart/budget"),
        ("POST", "/api/orders/preview"),
        ("POST", "/api/orders/confirm"),
        ("POST", "/api/orders"),
        ("GET", "/api/orders/{id}/tracking"),
        ("GET", "/api/orders"),
    }
    assert any(
        request.method == "PATCH" and request.url.path.endswith(first_item)
        for request in data_requests
    )
    assert any(
        request.method == "GET" and request.url.path.endswith(f"/{order_id}/tracking")
        for request in data_requests
    )
    for result in results.values():
        serialized = result.model_dump_json()
        assert TOKEN_ALICE not in serialized
        assert "alice@example.com" not in serialized
        assert ALICE_ID not in serialized


def test_concurrent_cart_calls_stay_per_user(app_factory, commerce_api):
    commerce_api.delay_seconds = 0.02
    app = app_factory()
    results = run_concurrent(
        app,
        [
            (TOKEN_ALICE, "add_to_cart", {"dish_id": "D0001", "quantity": 2}),
            (TOKEN_BOB, "add_to_cart", {"dish_id": "D0003", "quantity": 1}),
        ],
    )
    alice_result, bob_result = results
    assert alice_result.is_error is False
    assert bob_result.is_error is False
    assert alice_result.structured_content["items"][0]["dish_id"] == "D0001"
    assert bob_result.structured_content["items"][0]["dish_id"] == "D0003"
    assert commerce_api.carts[TOKEN_ALICE]["restaurant_id"] == "R001"
    assert commerce_api.carts[TOKEN_BOB]["restaurant_id"] == "R002"
    assert [item["dish_id"] for item in commerce_api.carts[TOKEN_ALICE]["items"]] == ["D0001"]
    assert [item["dish_id"] for item in commerce_api.carts[TOKEN_BOB]["items"]] == ["D0003"]
    data_requests = [
        request for request in commerce_api.requests if request.url.path == "/api/cart/items"
    ]
    assert {request.headers["authorization"] for request in data_requests} == {
        f"Bearer {TOKEN_ALICE}",
        f"Bearer {TOKEN_BOB}",
    }
    for result in results:
        serialized = result.model_dump_json()
        assert TOKEN_ALICE not in serialized
        assert TOKEN_BOB not in serialized
        assert ALICE_ID not in serialized


def test_no_automatic_retry_of_order_placement(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        preview = await session.call_tool("preview_order", {})
        confirmation = await session.call_tool(
            "confirm_order",
            {
                "preview_id": preview.structured_content["preview_id"],
                "stage": "ordinary",
                "confirmed": True,
            },
        )

        def fail(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, json={"error": {"code": "internal_error"}})

        commerce_api.set_handler("POST", "/api/orders", fail)
        return await session.call_tool(
            "place_order",
            {"confirmation_token": confirmation.structured_content["confirmation_token"]},
        )

    result = _run_flow(app, TOKEN_ALICE, flow)
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == "commerce_api_unavailable"
    assert "backend_code" not in error
    posts = commerce_api.token_requests("POST", "/api/orders")
    assert len(posts) == 1
    assert commerce_api.orders == {}
    serialized = result.model_dump_json()
    assert "Traceback" not in serialized
    assert TOKEN_ALICE not in serialized


def test_no_sensitive_information_in_logs_during_checkout(app_factory, commerce_api, caplog):
    app = app_factory()

    async def flow(session):
        await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2})
        preview = await session.call_tool("preview_order", {})
        confirmation = await session.call_tool(
            "confirm_order",
            {
                "preview_id": preview.structured_content["preview_id"],
                "stage": "ordinary",
                "confirmed": True,
            },
        )
        token = confirmation.structured_content["confirmation_token"]
        await session.call_tool("place_order", {"confirmation_token": token})
        return token

    with caplog.at_level(logging.INFO):
        confirmation_token = _run_flow(app, TOKEN_ALICE, flow)
    logs = caplog.text
    assert TOKEN_ALICE not in logs
    assert confirmation_token not in logs
    assert "Bearer " not in logs
    assert "alice@example.com" not in logs
    assert ALICE_ID not in logs
    assert "password" not in logs.lower()


@pytest.mark.parametrize(
    ("tool_name", "arguments", "method", "path"),
    [
        ("get_cart", {}, "GET", "/api/cart"),
        ("add_to_cart", {"dish_id": "D0001", "quantity": 1}, "POST", "/api/cart/items"),
        (
            "update_cart_item",
            {"item_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "quantity": 2},
            "PATCH",
            "/api/cart/items/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        ),
        (
            "remove_cart_item",
            {"item_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"},
            "DELETE",
            "/api/cart/items/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        ),
        ("clear_cart", {}, "DELETE", "/api/cart"),
        (
            "set_cart_budget",
            {"hard_budget": 500, "confirm_budget_relaxation": True},
            "PUT",
            "/api/cart/budget",
        ),
        ("preview_order", {}, "POST", "/api/orders/preview"),
        (
            "confirm_order",
            {
                "preview_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                "stage": "ordinary",
                "confirmed": True,
            },
            "POST",
            "/api/orders/confirm",
        ),
        (
            "place_order",
            {"confirmation_token": "cccccccc-cccc-cccc-cccc-cccccccccccc"},
            "POST",
            "/api/orders",
        ),
        (
            "get_order_status",
            {"order_id": "dddddddd-dddd-dddd-dddd-dddddddddddd"},
            "GET",
            "/api/orders/dddddddd-dddd-dddd-dddd-dddddddddddd/tracking",
        ),
        ("list_orders", {}, "GET", "/api/orders"),
    ],
)
@pytest.mark.parametrize(
    ("exception_factory", "expected_code"),
    [
        (
            lambda request: httpx.ReadTimeout("timed out", request=request),
            "commerce_api_timeout",
        ),
        (
            lambda request: httpx.ConnectError("connection refused", request=request),
            "commerce_api_unavailable",
        ),
    ],
)
def test_cart_and_order_tools_return_structured_errors_for_timeout_and_unavailable_api(
    app_factory,
    commerce_api,
    tool_name,
    arguments,
    method,
    path,
    exception_factory,
    expected_code,
):
    def handler(request: httpx.Request) -> httpx.Response:
        raise exception_factory(request)

    commerce_api.set_handler(method, path, handler)
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, (tool_name, arguments))
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == expected_code
    assert result.content[0].text
    serialized = result.model_dump_json()
    assert "Traceback" not in serialized
    assert TOKEN_ALICE not in serialized
    assert "httpx" not in serialized
    assert "ReadTimeout" not in serialized
    assert "ConnectError" not in serialized
    assert "connection refused" not in serialized.lower()


@pytest.mark.parametrize(
    ("tool_name", "arguments", "method", "path", "status", "backend_code", "expected_code"),
    [
        (
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1},
            "POST",
            "/api/cart/items",
            422,
            "BUDGET_EXCEEDED",
            "validation_failed",
        ),
        (
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1},
            "POST",
            "/api/cart/items",
            422,
            "DIET_VIOLATION",
            "validation_failed",
        ),
        (
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1},
            "POST",
            "/api/cart/items",
            422,
            "ALLERGEN_CONFLICT",
            "validation_failed",
        ),
        (
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1},
            "POST",
            "/api/cart/items",
            409,
            "MIXED_RESTAURANT_CART",
            "conflict",
        ),
        (
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1},
            "POST",
            "/api/cart/items",
            422,
            "RESTAURANT_CLOSED",
            "validation_failed",
        ),
        (
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1},
            "POST",
            "/api/cart/items",
            422,
            "INVALID_QUANTITY",
            "validation_failed",
        ),
        (
            "preview_order",
            {},
            "POST",
            "/api/orders/preview",
            422,
            "BUDGET_EXCEEDED",
            "validation_failed",
        ),
        (
            "confirm_order",
            {
                "preview_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                "stage": "ordinary",
                "confirmed": True,
            },
            "POST",
            "/api/orders/confirm",
            409,
            "CONFIRMATION_EXPIRED",
            "conflict",
        ),
        (
            "confirm_order",
            {
                "preview_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                "stage": "ordinary",
                "confirmed": True,
            },
            "POST",
            "/api/orders/confirm",
            409,
            "CONFIRMATION_STALE",
            "conflict",
        ),
        (
            "confirm_order",
            {
                "preview_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                "stage": "high_value",
                "confirmed": True,
            },
            "POST",
            "/api/orders/confirm",
            409,
            "CONFIRMATION_REQUIRED",
            "conflict",
        ),
        (
            "place_order",
            {"confirmation_token": "cccccccc-cccc-cccc-cccc-cccccccccccc"},
            "POST",
            "/api/orders",
            409,
            "CONFIRMATION_NOT_FOUND",
            "conflict",
        ),
        (
            "place_order",
            {"confirmation_token": "cccccccc-cccc-cccc-cccc-cccccccccccc"},
            "POST",
            "/api/orders",
            409,
            "CONFIRMATION_ALREADY_USED",
            "conflict",
        ),
        (
            "place_order",
            {"confirmation_token": "cccccccc-cccc-cccc-cccc-cccccccccccc"},
            "POST",
            "/api/orders",
            409,
            "CONFIRMATION_SNAPSHOT_MISMATCH",
            "conflict",
        ),
        (
            "place_order",
            {"confirmation_token": "cccccccc-cccc-cccc-cccc-cccccccccccc"},
            "POST",
            "/api/orders",
            409,
            "ADDITIONAL_CONFIRMATION_REQUIRED",
            "conflict",
        ),
        (
            "get_order_status",
            {"order_id": "dddddddd-dddd-dddd-dddd-dddddddddddd"},
            "GET",
            "/api/orders/dddddddd-dddd-dddd-dddd-dddddddddddd/tracking",
            404,
            "order_not_found",
            "resource_not_found",
        ),
    ],
)
def test_safe_backend_error_codes_are_preserved(
    app_factory,
    commerce_api,
    tool_name,
    arguments,
    method,
    path,
    status,
    backend_code,
    expected_code,
):
    commerce_api.set_json(method, path, {"error": {"code": backend_code}}, status=status)
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, (tool_name, arguments))
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == expected_code
    assert error["backend_code"] == backend_code
    assert error["upstream_status"] == status
    assert TOKEN_ALICE not in result.model_dump_json()
