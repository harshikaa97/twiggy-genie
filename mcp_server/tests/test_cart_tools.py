import json

import httpx
import pytest
from conftest import TOKEN_ALICE, TOKEN_BOB
from mcp_helpers import call_tools, run_session


def _body(request: httpx.Request) -> dict:
    return json.loads(request.content or b"{}")


def _run_flow(app, token, flow):
    async def action(session):
        return await flow(session)

    return run_session(app, token, action)


def _cart_requests(commerce_api, method: str, path: str) -> list[httpx.Request]:
    return commerce_api.token_requests(method, path)


def test_empty_cart(app_factory, commerce_api):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_cart", {}))
    assert result.is_error is False
    data = result.structured_content
    assert data["cart_id"] is not None
    assert data["items"] == []
    assert data["restaurant_id"] is None
    assert data["subtotal"] == "0.00"
    assert data["total"] == "0.00"
    assert data["hard_budget"] is None
    requests = _cart_requests(commerce_api, "GET", "/api/cart")
    assert len(requests) == 1
    assert requests[0].headers["authorization"] == f"Bearer {TOKEN_ALICE}"


def test_add_valid_dish_and_read_existing_cart(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        added = await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2})
        cart = await session.call_tool("get_cart", {})
        return added, cart

    added, cart = _run_flow(app, TOKEN_ALICE, flow)
    assert added.is_error is False
    data = added.structured_content
    assert data["restaurant_id"] == "R001"
    assert data["version"] == 2
    item = data["items"][0]
    assert item["dish_id"] == "D0001"
    assert item["name"] == "Mysore Masala Dosa"
    assert item["quantity"] == 2
    assert item["unit_price"] == "180.00"
    assert item["line_total"] == "360.00"
    assert data["subtotal"] == "360.00"
    assert data["total"] == "360.00"
    assert cart.structured_content == data
    request = _cart_requests(commerce_api, "POST", "/api/cart/items")[0]
    assert _body(request) == {"dish_id": "D0001", "quantity": 2}
    assert request.headers["authorization"] == f"Bearer {TOKEN_ALICE}"


def test_add_same_dish_sets_backend_quantity(app_factory, commerce_api):
    app = app_factory()
    results = call_tools(
        app,
        TOKEN_ALICE,
        ("add_to_cart", {"dish_id": "D0001", "quantity": 2}),
        ("add_to_cart", {"dish_id": "D0001", "quantity": 5}),
    )
    second = results[1].structured_content
    assert len(second["items"]) == 1
    assert second["items"][0]["quantity"] == 5
    assert second["subtotal"] == "900.00"


def test_add_multiple_quantities_and_update_item(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        added = await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        item_id = added.structured_content["items"][0]["item_id"]
        updated = await session.call_tool("update_cart_item", {"item_id": item_id, "quantity": 4})
        coffee = await session.call_tool("add_to_cart", {"dish_id": "D0002", "quantity": 3})
        return item_id, updated, coffee

    item_id, updated, coffee = _run_flow(app, TOKEN_ALICE, flow)
    assert updated.is_error is False
    assert updated.structured_content["items"][0]["quantity"] == 4
    assert updated.structured_content["subtotal"] == "720.00"
    assert coffee.is_error is False
    assert [item["dish_id"] for item in coffee.structured_content["items"]] == [
        "D0001",
        "D0002",
    ]
    assert coffee.structured_content["subtotal"] == "900.00"
    patch = _cart_requests(commerce_api, "PATCH", f"/api/cart/items/{item_id}")[0]
    assert _body(patch) == {"quantity": 4}
    assert patch.headers["authorization"] == f"Bearer {TOKEN_ALICE}"


def test_remove_cart_item(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        added = await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2})
        item_id = added.structured_content["items"][0]["item_id"]
        removed = await session.call_tool("remove_cart_item", {"item_id": item_id})
        return item_id, removed

    item_id, removed = _run_flow(app, TOKEN_ALICE, flow)
    assert removed.is_error is False
    assert removed.structured_content["items"] == []
    assert removed.structured_content["restaurant_id"] is None
    request = _cart_requests(commerce_api, "DELETE", f"/api/cart/items/{item_id}")[0]
    assert request.headers["authorization"] == f"Bearer {TOKEN_ALICE}"


def test_clear_cart(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2})
        return await session.call_tool("clear_cart", {})

    cleared = _run_flow(app, TOKEN_ALICE, flow)
    assert cleared.is_error is False
    assert cleared.structured_content["items"] == []
    assert cleared.structured_content["restaurant_id"] is None
    assert cleared.structured_content["subtotal"] == "0.00"
    requests = _cart_requests(commerce_api, "DELETE", "/api/cart")
    assert len(requests) == 1
    assert requests[0].headers["authorization"] == f"Bearer {TOKEN_ALICE}"


def test_set_hard_budget_and_lower_it_without_confirmation(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2})
        first = await session.call_tool("set_cart_budget", {"hard_budget": 500})
        lowered = await session.call_tool("set_cart_budget", {"hard_budget": "250.50"})
        return first, lowered

    first, lowered = _run_flow(app, TOKEN_ALICE, flow)
    assert first.is_error is False
    assert first.structured_content["hard_budget"] == "500.00"
    assert lowered.is_error is False
    assert lowered.structured_content["hard_budget"] == "250.50"
    puts = _cart_requests(commerce_api, "PUT", "/api/cart/budget")
    assert [_body(request) for request in puts] == [
        {"hard_budget": "500"},
        {"hard_budget": "250.50"},
    ]
    assert all("confirm_budget_relaxation" not in _body(request) for request in puts)


@pytest.mark.parametrize("arguments", [{"hard_budget": 600}, {"hard_budget": None}])
def test_increasing_or_removing_budget_requires_explicit_confirmation(
    app_factory, commerce_api, arguments
):
    app = app_factory()

    async def flow(session):
        await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        await session.call_tool("set_cart_budget", {"hard_budget": 500})
        return await session.call_tool("set_cart_budget", arguments)

    result = _run_flow(app, TOKEN_ALICE, flow)
    assert result.is_error is True
    assert result.structured_content["error"]["code"] == "confirmation_required"
    assert "confirm_budget_relaxation" in result.structured_content["error"]["message"]
    puts = _cart_requests(commerce_api, "PUT", "/api/cart/budget")
    assert len(puts) == 1
    assert _body(puts[0]) == {"hard_budget": "500"}
    assert commerce_api.carts[TOKEN_ALICE]["hard_budget"] == "500.00"


@pytest.mark.parametrize(
    ("arguments", "expected_body"),
    [
        ({"hard_budget": 600, "confirm_budget_relaxation": True}, {"hard_budget": "600"}),
        ({"hard_budget": None, "confirm_budget_relaxation": True}, {"hard_budget": None}),
    ],
)
def test_budget_relaxation_succeeds_after_explicit_confirmation(
    app_factory, commerce_api, arguments, expected_body
):
    app = app_factory()

    async def flow(session):
        await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        await session.call_tool("set_cart_budget", {"hard_budget": 500})
        return await session.call_tool("set_cart_budget", arguments)

    result = _run_flow(app, TOKEN_ALICE, flow)
    assert result.is_error is False
    assert result.structured_content["hard_budget"] == (
        None if expected_body["hard_budget"] is None else "600.00"
    )
    puts = _cart_requests(commerce_api, "PUT", "/api/cart/budget")
    assert _body(puts[-1]) == expected_body
    assert "confirm_budget_relaxation" not in _body(puts[-1])


def test_setting_first_budget_needs_no_confirmation(app_factory, commerce_api):
    app = app_factory()
    result = call_tools(
        app,
        TOKEN_ALICE,
        ("set_cart_budget", {"hard_budget": "300.25"}),
    )
    assert result.is_error is False
    assert result.structured_content["hard_budget"] == "300.25"


@pytest.mark.parametrize(
    "arguments",
    [
        {"hard_budget": -1},
        {"hard_budget": "1.999"},
        {"hard_budget": "NaN"},
        {"hard_budget": "not-a-number"},
    ],
)
def test_invalid_budget_is_rejected_before_backend_requests(app_factory, commerce_api, arguments):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("set_cart_budget", arguments))
    assert result.is_error is True
    assert _cart_requests(commerce_api, "PUT", "/api/cart/budget") == []


def test_backend_budget_validation_error_is_forwarded(app_factory, commerce_api):
    commerce_api.set_json(
        "PUT",
        "/api/cart/budget",
        {"error": {"code": "invalid_request"}},
        status=422,
    )
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("set_cart_budget", {"hard_budget": "300"}))
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == "validation_failed"
    assert error["backend_code"] == "invalid_request"
    assert error["upstream_status"] == 422


@pytest.mark.parametrize(
    ("arguments", "expected_status", "expected_code"),
    [
        ({"dish_id": "D0001", "quantity": 0}, 422, "INVALID_QUANTITY"),
        ({"dish_id": "D0001", "quantity": 51}, 422, "INVALID_QUANTITY"),
        ({"dish_id": "D0001", "quantity": 1.5}, 422, "INVALID_QUANTITY"),
        ({"dish_id": "D0001", "quantity": True}, 422, "INVALID_QUANTITY"),
    ],
)
def test_invalid_add_quantity_is_rejected(
    app_factory, commerce_api, arguments, expected_status, expected_code
):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("add_to_cart", arguments))
    assert result.is_error is True
    assert _cart_requests(commerce_api, "POST", "/api/cart/items") == []


@pytest.mark.parametrize("quantity", [0, -1, 51, 2.5])
def test_invalid_update_quantity_is_rejected(app_factory, commerce_api, quantity):
    app = app_factory()
    item_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    result = call_tools(
        app, TOKEN_ALICE, ("update_cart_item", {"item_id": item_id, "quantity": quantity})
    )
    assert result.is_error is True
    assert _cart_requests(commerce_api, "PATCH", f"/api/cart/items/{item_id}") == []


@pytest.mark.parametrize("dish_id", ["bad id", "../etc", "D0001/extra", ""])
def test_invalid_dish_identifier_is_rejected(app_factory, commerce_api, dish_id):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("add_to_cart", {"dish_id": dish_id, "quantity": 1}))
    assert result.is_error is True
    assert _cart_requests(commerce_api, "POST", "/api/cart/items") == []


@pytest.mark.parametrize("tool_name", ["update_cart_item", "remove_cart_item"])
@pytest.mark.parametrize("item_id", ["not-a-uuid", "D0001", "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa"])
def test_invalid_cart_item_identifier_is_rejected(app_factory, commerce_api, tool_name, item_id):
    app = app_factory()
    arguments = {"item_id": item_id}
    if tool_name == "update_cart_item":
        arguments["quantity"] = 2
    result = call_tools(app, TOKEN_ALICE, (tool_name, arguments))
    assert result.is_error is True
    item_requests = [
        request
        for request in commerce_api.requests
        if request.url.path.startswith("/api/cart/items/")
    ]
    assert item_requests == []


def test_mixed_restaurant_cart_rejection_is_forwarded(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2})
        return await session.call_tool("add_to_cart", {"dish_id": "D0003", "quantity": 1})

    result = _run_flow(app, TOKEN_ALICE, flow)
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == "conflict"
    assert error["backend_code"] == "MIXED_RESTAURANT_CART"
    assert error["upstream_status"] == 409
    assert commerce_api.carts[TOKEN_ALICE]["restaurant_id"] == "R001"
    assert commerce_api.carts[TOKEN_ALICE]["items"][0]["quantity"] == 2


@pytest.mark.parametrize(
    ("tool_name", "arguments", "method", "path", "status", "backend_code"),
    [
        (
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1},
            "POST",
            "/api/cart/items",
            422,
            "DIET_VIOLATION",
        ),
        (
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1},
            "POST",
            "/api/cart/items",
            422,
            "ALLERGEN_CONFLICT",
        ),
        (
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1},
            "POST",
            "/api/cart/items",
            422,
            "RESTAURANT_CLOSED",
        ),
        (
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1},
            "POST",
            "/api/cart/items",
            422,
            "BUDGET_EXCEEDED",
        ),
        (
            "add_to_cart",
            {"dish_id": "D0001", "quantity": 1},
            "POST",
            "/api/cart/items",
            422,
            "INVALID_QUANTITY",
        ),
    ],
)
def test_cart_guardrail_errors_are_forwarded_as_structured_errors(
    app_factory, commerce_api, tool_name, arguments, method, path, status, backend_code
):
    commerce_api.set_json(method, path, {"error": {"code": backend_code}}, status=status)
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, (tool_name, arguments))
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == "validation_failed"
    assert error["backend_code"] == backend_code
    assert error["upstream_status"] == status
    assert TOKEN_ALICE not in result.model_dump_json()


def test_unavailable_dish_is_forwarded(app_factory, commerce_api):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("add_to_cart", {"dish_id": "NOPE", "quantity": 1}))
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == "resource_not_found"
    assert error["backend_code"] == "dish_not_found"
    assert error["upstream_status"] == 404


def test_cart_item_ownership_failure_is_forwarded(app_factory, commerce_api):
    app = app_factory()

    async def alice_flow(session):
        added = await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2})
        return added.structured_content["items"][0]["item_id"]

    item_id = _run_flow(app, TOKEN_ALICE, alice_flow)
    bob_results = call_tools(
        app_factory(),
        TOKEN_BOB,
        ("get_cart", {}),
        ("update_cart_item", {"item_id": item_id, "quantity": 3}),
        ("remove_cart_item", {"item_id": item_id}),
    )
    for result in bob_results[1:]:
        assert result.is_error is True
        assert result.structured_content["error"]["code"] == "resource_not_found"
        assert result.structured_content["error"]["backend_code"] == "cart_item_not_found"
    assert commerce_api.carts[TOKEN_ALICE]["items"][0]["quantity"] == 2
    assert len(commerce_api.carts[TOKEN_ALICE]["items"]) == 1
