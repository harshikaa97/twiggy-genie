import json
from uuid import uuid4

import httpx
from conftest import TOKEN_ALICE, TOKEN_BOB
from mcp_helpers import call_tools, run_session


def _body(request: httpx.Request) -> dict:
    return json.loads(request.content or b"{}")


def _run_flow(app, token, flow):
    async def action(session):
        return await flow(session)

    return run_session(app, token, action)


def _order_posts(commerce_api) -> list[httpx.Request]:
    return commerce_api.token_requests("POST", "/api/orders")


async def _prepared_confirm(session, dish_id="D0001", quantity=2):
    await session.call_tool("add_to_cart", {"dish_id": dish_id, "quantity": quantity})
    preview = await session.call_tool("preview_order", {})
    confirmation = await session.call_tool(
        "confirm_order",
        {
            "preview_id": preview.structured_content["preview_id"],
            "stage": "ordinary",
            "confirmed": True,
        },
    )
    return preview, confirmation


def test_successful_order_preview(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2})
        return await session.call_tool("preview_order", {})

    result = _run_flow(app, TOKEN_ALICE, flow)
    assert result.is_error is False
    data = result.structured_content
    assert data["preview_id"]
    assert data["cart_id"] == commerce_api.carts[TOKEN_ALICE]["cart_id"]
    assert data["cart_version"] >= 2
    assert data["currency"] == "INR"
    assert data["subtotal"] == "360.00"
    assert data["total"] == "360.00"
    assert data["estimated_delivery_minutes"] == 35
    assert data["required_confirmation_stages"] == ["ordinary"]
    assert data["expires_at"]
    assert data["warnings"] == []
    assert data["items"][0]["dish_id"] == "D0001"
    assert data["items"][0]["quantity"] == 2
    assert data["items"][0]["unit_price"] == "180.00"
    assert data["items"][0]["line_total"] == "360.00"
    previews = commerce_api.token_requests("POST", "/api/orders/preview")
    assert len(previews) == 1
    assert previews[0].headers["authorization"] == f"Bearer {TOKEN_ALICE}"
    assert _order_posts(commerce_api) == []


def test_preview_order_does_not_place_or_confirm(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        await session.call_tool("preview_order", {})
        return await session.call_tool("list_orders", {})

    history = _run_flow(app, TOKEN_ALICE, flow)
    assert history.is_error is False
    assert history.structured_content["total"] == 0
    assert _order_posts(commerce_api) == []
    assert commerce_api.token_requests("POST", "/api/orders/confirm") == []


def test_empty_cart_preview_rejection(app_factory, commerce_api):
    app = app_factory()
    result = call_tools(
        app,
        TOKEN_ALICE,
        ("get_cart", {}),
        ("preview_order", {}),
    )
    preview = result[1]
    assert preview.is_error is True
    error = preview.structured_content["error"]
    assert error["code"] == "conflict"
    assert error["backend_code"] == "CART_EMPTY"
    assert error["upstream_status"] == 409


def test_preview_returns_authoritative_backend_totals_unchanged(app_factory, commerce_api):
    authoritative = {
        "preview_id": str(uuid4()),
        "cart_id": str(uuid4()),
        "cart_version": 7,
        "items": [
            {
                "dish_id": "D0001",
                "name": "Mysore Masala Dosa",
                "quantity": 3,
                "unit_price": "333.33",
                "line_total": "999.99",
            }
        ],
        "subtotal": "888.88",
        "total": "999.99",
        "currency": "INR",
        "estimated_delivery_minutes": None,
        "required_confirmation_stages": ["ordinary"],
        "expires_at": "2026-12-26T12:00:00Z",
        "warnings": ["Backend warning"],
    }
    commerce_api.set_json("POST", "/api/orders/preview", authoritative)
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("preview_order", {}))
    assert result.is_error is False
    assert result.structured_content == authoritative


def test_ordinary_confirmation_flow_and_no_automatic_placement(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        preview, confirmation = await _prepared_confirm(session)
        return preview, confirmation

    preview, confirmation = _run_flow(app, TOKEN_ALICE, flow)
    assert confirmation.is_error is False
    data = confirmation.structured_content
    assert data["status"] == "confirmed"
    assert data["confirmation_token"]
    assert data["next_stage"] is None
    assert data["expires_at"]
    confirm_requests = commerce_api.token_requests("POST", "/api/orders/confirm")
    assert len(confirm_requests) == 1
    body = _body(confirm_requests[0])
    assert body == {
        "preview_id": preview.structured_content["preview_id"],
        "stage": "ordinary",
        "confirmed": True,
    }
    assert confirm_requests[0].headers["authorization"] == f"Bearer {TOKEN_ALICE}"
    assert _order_posts(commerce_api) == []


def test_high_value_order_requires_ordinary_then_high_value_confirmation(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 12})
        preview = await session.call_tool("preview_order", {})
        high_first = await session.call_tool(
            "confirm_order",
            {
                "preview_id": preview.structured_content["preview_id"],
                "stage": "high_value",
                "confirmed": True,
            },
        )
        ordinary = await session.call_tool(
            "confirm_order",
            {
                "preview_id": preview.structured_content["preview_id"],
                "stage": "ordinary",
                "confirmed": True,
            },
        )
        high = await session.call_tool(
            "confirm_order",
            {
                "preview_id": preview.structured_content["preview_id"],
                "stage": "high_value",
                "confirmed": True,
            },
        )
        placed = await session.call_tool(
            "place_order",
            {"confirmation_token": high.structured_content["confirmation_token"]},
        )
        return preview, high_first, ordinary, high, placed

    preview, high_first, ordinary, high, placed = _run_flow(app, TOKEN_ALICE, flow)
    assert preview.structured_content["total"] == "2160.00"
    assert preview.structured_content["required_confirmation_stages"] == [
        "ordinary",
        "high_value",
    ]
    assert high_first.is_error is True
    assert high_first.structured_content["error"]["backend_code"] == "CONFIRMATION_REQUIRED"
    assert ordinary.is_error is False
    assert ordinary.structured_content["confirmation_token"] is None
    assert ordinary.structured_content["next_stage"] == "high_value"
    assert high.is_error is False
    assert high.structured_content["confirmation_token"]
    assert high.structured_content["next_stage"] is None
    assert placed.is_error is False
    assert placed.structured_content["total"] == "2160.00"
    assert placed.structured_content["status"] == "PLACED"


def test_confirm_false_is_rejected_and_not_forwarded_after_false(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        preview = await session.call_tool("preview_order", {})
        return await session.call_tool(
            "confirm_order",
            {
                "preview_id": preview.structured_content["preview_id"],
                "stage": "ordinary",
                "confirmed": False,
            },
        )

    result = _run_flow(app, TOKEN_ALICE, flow)
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == "conflict"
    assert error["backend_code"] == "confirmation_not_confirmed"
    assert result.structured_content != {"status": "confirmed"}
    assert _order_posts(commerce_api) == []


def test_invalid_confirmation_stage_is_rejected_before_backend(app_factory, commerce_api):
    app = app_factory()
    result = call_tools(
        app,
        TOKEN_ALICE,
        (
            "confirm_order",
            {
                "preview_id": str(uuid4()),
                "stage": "bogus",
                "confirmed": True,
            },
        ),
    )
    assert result.is_error is True
    assert commerce_api.token_requests("POST", "/api/orders/confirm") == []


def test_high_value_stage_on_ordinary_order_is_forwarded_as_backend_error(
    app_factory, commerce_api
):
    app = app_factory()

    async def flow(session):
        await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        preview = await session.call_tool("preview_order", {})
        return await session.call_tool(
            "confirm_order",
            {
                "preview_id": preview.structured_content["preview_id"],
                "stage": "high_value",
                "confirmed": True,
            },
        )

    result = _run_flow(app, TOKEN_ALICE, flow)
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == "conflict"
    assert error["backend_code"] == "invalid_stage"
    assert error["upstream_status"] == 409


def test_expired_preview_is_forwarded(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        preview = await session.call_tool("preview_order", {})
        commerce_api.previews[preview.structured_content["preview_id"]]["expired"] = True
        return await session.call_tool(
            "confirm_order",
            {
                "preview_id": preview.structured_content["preview_id"],
                "stage": "ordinary",
                "confirmed": True,
            },
        )

    result = _run_flow(app, TOKEN_ALICE, flow)
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == "conflict"
    assert error["backend_code"] == "CONFIRMATION_EXPIRED"
    assert _order_posts(commerce_api) == []


def test_stale_cart_snapshot_is_forwarded_on_confirm_and_place(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        preview = await session.call_tool("preview_order", {})
        confirm = await session.call_tool(
            "confirm_order",
            {
                "preview_id": preview.structured_content["preview_id"],
                "stage": "ordinary",
                "confirmed": True,
            },
        )
        item_id = commerce_api.carts[TOKEN_ALICE]["items"][0]["item_id"]
        await session.call_tool("update_cart_item", {"item_id": item_id, "quantity": 2})
        confirm_after_change = await session.call_tool(
            "confirm_order",
            {
                "preview_id": preview.structured_content["preview_id"],
                "stage": "ordinary",
                "confirmed": True,
            },
        )
        placed = await session.call_tool(
            "place_order",
            {"confirmation_token": confirm.structured_content["confirmation_token"]},
        )
        return confirm_after_change, placed

    confirm_after_change, placed = _run_flow(app, TOKEN_ALICE, flow)
    for result in (confirm_after_change, placed):
        assert result.is_error is True
        assert result.structured_content["error"]["code"] == "conflict"
        assert result.structured_content["error"]["backend_code"] == "CONFIRMATION_STALE"
    assert len(_order_posts(commerce_api)) == 1
    assert commerce_api.orders == {}


def test_snapshot_mismatch_error_is_forwarded(app_factory, commerce_api):
    commerce_api.set_json(
        "POST",
        "/api/orders/confirm",
        {"error": {"code": "CONFIRMATION_SNAPSHOT_MISMATCH"}},
        status=409,
    )
    app = app_factory()
    result = call_tools(
        app,
        TOKEN_ALICE,
        (
            "confirm_order",
            {"preview_id": str(uuid4()), "stage": "ordinary", "confirmed": True},
        ),
    )
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == "conflict"
    assert error["backend_code"] == "CONFIRMATION_SNAPSHOT_MISMATCH"


def test_placement_without_confirmation_is_rejected(app_factory, commerce_api):
    app = app_factory()
    token = str(uuid4())
    results = call_tools(
        app,
        TOKEN_ALICE,
        ("place_order", {"confirmation_token": token}),
    )
    assert results.is_error is True
    error = results.structured_content["error"]
    assert error["code"] == "conflict"
    assert error["backend_code"] == "CONFIRMATION_NOT_FOUND"
    assert error["upstream_status"] == 409
    assert commerce_api.orders == {}


def test_place_order_rejects_invalid_token_identifier(app_factory, commerce_api):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("place_order", {"confirmation_token": "not-a-uuid"}))
    assert result.is_error is True
    assert _order_posts(commerce_api) == []


def test_place_order_disabled_by_default_until_trusted_boundary(app_factory, commerce_api):
    app = app_factory(order_placement_enabled=False)

    async def flow(session):
        preview, confirmation = await _prepared_confirm(session)
        placed = await session.call_tool(
            "place_order",
            {"confirmation_token": confirmation.structured_content["confirmation_token"]},
        )
        return preview, confirmation, placed

    _, _, placed = _run_flow(app, TOKEN_ALICE, flow)
    assert placed.is_error is True
    assert placed.structured_content["error"]["code"] == "order_placement_disabled"
    assert _order_posts(commerce_api) == []
    assert commerce_api.orders == {}


def test_successful_confirmed_placement(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        preview, confirmation = await _prepared_confirm(session, quantity=2)
        token = confirmation.structured_content["confirmation_token"]
        placed = await session.call_tool("place_order", {"confirmation_token": token})
        cart = await session.call_tool("get_cart", {})
        return confirmation, placed, cart

    confirmation, placed, cart = _run_flow(app, TOKEN_ALICE, flow)
    assert placed.is_error is False
    order = placed.structured_content
    assert order["order_id"]
    assert order["restaurant_id"] == "R001"
    assert order["status"] == "PLACED"
    assert order["total"] == "360.00"
    assert order["currency"] == "INR"
    assert order["created_at"]
    item = order["items"][0]
    assert item["dish_id"] == "D0001"
    assert item["dish_name_snapshot"] == "Mysore Masala Dosa"
    assert item["unit_price_snapshot"] == "180.00"
    assert item["quantity"] == 2
    assert item["line_total"] == "360.00"
    assert cart.structured_content["items"] == []
    posts = _order_posts(commerce_api)
    assert len(posts) == 1
    assert _body(posts[0]) == {
        "confirmation_token": confirmation.structured_content["confirmation_token"]
    }
    assert posts[0].headers["authorization"] == f"Bearer {TOKEN_ALICE}"


def test_expired_confirmation_token_is_forwarded(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        preview, confirmation = await _prepared_confirm(session)
        token = confirmation.structured_content["confirmation_token"]
        commerce_api.confirmations[token]["expired"] = True
        return await session.call_tool("place_order", {"confirmation_token": token})

    result = _run_flow(app, TOKEN_ALICE, flow)
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == "conflict"
    assert error["backend_code"] == "CONFIRMATION_EXPIRED"
    assert commerce_api.orders.get(TOKEN_ALICE, []) == []


def test_reused_confirmation_token_and_duplicate_placement_prevention(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        preview, confirmation = await _prepared_confirm(session)
        token = confirmation.structured_content["confirmation_token"]
        first = await session.call_tool("place_order", {"confirmation_token": token})
        reused = await session.call_tool("place_order", {"confirmation_token": token})
        history = await session.call_tool("list_orders", {})
        return first, reused, history

    first, reused, history = _run_flow(app, TOKEN_ALICE, flow)
    assert first.is_error is False
    assert reused.is_error is True
    error = reused.structured_content["error"]
    assert error["code"] == "conflict"
    assert error["backend_code"] == "CONFIRMATION_ALREADY_USED"
    assert error["upstream_status"] == 409
    assert history.structured_content["total"] == 1
    assert len(commerce_api.orders[TOKEN_ALICE]) == 1


def test_get_order_status_returns_backend_tracking(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        preview, confirmation = await _prepared_confirm(session)
        placed = await session.call_tool(
            "place_order",
            {"confirmation_token": confirmation.structured_content["confirmation_token"]},
        )
        order_id = placed.structured_content["order_id"]
        status = await session.call_tool("get_order_status", {"order_id": order_id})
        return order_id, status

    order_id, status = _run_flow(app, TOKEN_ALICE, flow)
    assert status.is_error is False
    data = status.structured_content
    assert data["order_id"] == order_id
    assert data["status"] == "PLACED"
    assert data["current_status"] == "PLACED"
    assert data["simulated"] is True
    assert data["is_terminal"] is False
    assert data["estimated_delivery_minutes"] == 35
    assert data["total"] == "360.00"
    assert data["currency"] == "INR"
    assert data["completed_stages"] == ["PLACED"]
    assert data["status_timeline"][0]["status"] == "PLACED"
    requests = commerce_api.token_requests("GET", f"/api/orders/{order_id}/tracking")
    assert len(requests) == 1
    assert requests[0].headers["authorization"] == f"Bearer {TOKEN_ALICE}"


def test_get_order_status_rejects_invalid_identifier(app_factory, commerce_api):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_order_status", {"order_id": "bad-id"}))
    assert result.is_error is True
    assert commerce_api.requests[0].url.path == "/api/auth/me"


def test_order_history_and_pagination(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        first_placed = None
        for quantity in (1, 2):
            _, confirmation = await _prepared_confirm(session, quantity=quantity)
            placed = await session.call_tool(
                "place_order",
                {"confirmation_token": confirmation.structured_content["confirmation_token"]},
            )
            first_placed = first_placed or placed.structured_content["order_id"]
        page = await session.call_tool("list_orders", {"page": 1, "page_size": 1})
        default = await session.call_tool("list_orders", {})
        return first_placed, page, default

    first_placed, page, default = _run_flow(app, TOKEN_ALICE, flow)
    assert page.is_error is False
    data = page.structured_content
    assert data["total"] == 2
    assert data["page"] == 1
    assert data["page_size"] == 1
    assert len(data["items"]) == 1
    assert data["items"][0]["order_id"]
    assert data["items"][0]["restaurant_id"] == "R001"
    assert data["items"][0]["status"] == "PLACED"
    assert data["items"][0]["total"] in {"180.00", "360.00"}
    assert data["items"][0]["currency"] == "INR"
    assert data["items"][0]["created_at"]
    assert default.structured_content["page"] == 1
    assert default.structured_content["page_size"] == 20
    assert len(default.structured_content["items"]) == 2
    assert first_placed in {item["order_id"] for item in default.structured_content["items"]}
    requests = commerce_api.token_requests("GET", "/api/orders")
    assert requests[0].url.params["page"] == "1"
    assert requests[0].url.params["page_size"] == "1"
    assert "user_id" not in requests[0].url.params


def test_cross_user_order_access_is_rejected(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        preview, confirmation = await _prepared_confirm(session)
        token = confirmation.structured_content["confirmation_token"]
        placed = await session.call_tool("place_order", {"confirmation_token": token})
        return placed.structured_content["order_id"], token

    order_id, token = _run_flow(app, TOKEN_ALICE, flow)
    bob_app = app_factory()
    bob_status, bob_history, bob_place = call_tools(
        bob_app,
        TOKEN_BOB,
        ("get_order_status", {"order_id": order_id}),
        ("list_orders", {}),
        ("place_order", {"confirmation_token": token}),
    )
    assert bob_status.is_error is True
    assert bob_status.structured_content["error"]["code"] == "resource_not_found"
    assert bob_status.structured_content["error"]["backend_code"] == "order_not_found"
    assert bob_history.structured_content["total"] == 0
    assert bob_place.is_error is True
    assert bob_place.structured_content["error"]["code"] == "conflict"
    assert bob_place.structured_content["error"]["backend_code"] == "CONFIRMATION_NOT_FOUND"
    assert len(commerce_api.orders[TOKEN_ALICE]) == 1
    assert commerce_api.orders.get(TOKEN_BOB, []) == []
