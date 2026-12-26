from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
from conftest import TOKEN_ALICE, TOKEN_BOB
from mcp_helpers import call_tools, run_session


def _run_flow(app, token, flow):
    async def action(session):
        return await flow(session)

    return run_session(app, token, action)


def _order_posts(commerce_api) -> list[httpx.Request]:
    return commerce_api.token_requests("POST", "/api/orders")


def _confirm_posts(commerce_api) -> list[httpx.Request]:
    return commerce_api.token_requests("POST", "/api/orders/confirm")


async def _preview_with_cart(session, quantity=2):
    await session.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": quantity})
    return await session.call_tool("preview_order", {})


def test_successful_order_preview(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        return await _preview_with_cart(session, quantity=2)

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
    assert "confirmation_token" not in data
    previews = commerce_api.token_requests("POST", "/api/orders/preview")
    assert len(previews) == 1
    assert previews[0].headers["authorization"] == f"Bearer {TOKEN_ALICE}"
    assert _order_posts(commerce_api) == []
    assert _confirm_posts(commerce_api) == []


def test_preview_order_does_not_confirm_or_place(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        await _preview_with_cart(session, quantity=1)
        return await session.call_tool("list_orders", {})

    history = _run_flow(app, TOKEN_ALICE, flow)
    assert history.is_error is False
    assert history.structured_content["total"] == 0
    assert _order_posts(commerce_api) == []
    assert _confirm_posts(commerce_api) == []


def test_empty_cart_preview_rejection(app_factory, commerce_api):
    app = app_factory()
    results = call_tools(
        app,
        TOKEN_ALICE,
        ("get_cart", {}),
        ("preview_order", {}),
    )
    preview = results[1]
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


def test_high_value_preview_requires_additional_confirmation_stage(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        return await _preview_with_cart(session, quantity=12)

    preview = _run_flow(app, TOKEN_ALICE, flow)
    assert preview.is_error is False
    assert preview.structured_content["total"] == "2160.00"
    assert preview.structured_content["required_confirmation_stages"] == [
        "ordinary",
        "high_value",
    ]
    assert "confirmation_token" not in preview.structured_content
    assert _confirm_posts(commerce_api) == []
    assert _order_posts(commerce_api) == []


def test_model_facing_confirm_order_fails_closed_without_upstream_call(app_factory, commerce_api):
    leaked = str(uuid4())
    commerce_api.set_json(
        "POST",
        "/api/orders/confirm",
        {
            "status": "confirmed",
            "confirmation_token": leaked,
            "next_stage": None,
            "expires_at": "2026-12-26T12:00:00Z",
        },
    )
    app = app_factory()

    async def flow(session):
        preview = await _preview_with_cart(session)
        confirmed = await session.call_tool(
            "confirm_order",
            {"preview_id": preview.structured_content["preview_id"], "stage": "ordinary"},
        )
        return preview, confirmed

    preview, confirmed = _run_flow(app, TOKEN_ALICE, flow)
    assert confirmed.is_error is True
    error = confirmed.structured_content["error"]
    assert error["code"] == "confirmation_required"
    assert "trusted Genie checkout UI" in error["message"]
    assert _confirm_posts(commerce_api) == []
    assert _order_posts(commerce_api) == []
    serialized = confirmed.model_dump_json()
    assert leaked not in serialized
    assert "confirmation_token" not in serialized
    assert preview.structured_content["preview_id"] not in serialized


def test_model_facing_confirm_order_high_value_fails_closed(app_factory, commerce_api):
    leaked = str(uuid4())
    commerce_api.set_json(
        "POST",
        "/api/orders/confirm",
        {"status": "confirmed", "confirmation_token": leaked},
    )
    app = app_factory()

    async def flow(session):
        preview = await _preview_with_cart(session, quantity=12)
        ordinary = await session.call_tool(
            "confirm_order",
            {"preview_id": preview.structured_content["preview_id"], "stage": "ordinary"},
        )
        high = await session.call_tool(
            "confirm_order",
            {"preview_id": preview.structured_content["preview_id"], "stage": "high_value"},
        )
        return preview, ordinary, high

    preview, ordinary, high = _run_flow(app, TOKEN_ALICE, flow)
    assert "high_value" in preview.structured_content["required_confirmation_stages"]
    for result in (ordinary, high):
        assert result.is_error is True
        assert result.structured_content["error"]["code"] == "confirmation_required"
        serialized = result.model_dump_json()
        assert leaked not in serialized
        assert "confirmation_token" not in serialized
    assert _confirm_posts(commerce_api) == []
    assert _order_posts(commerce_api) == []


def test_model_supplied_confirmation_boolean_cannot_confirm(app_factory, commerce_api):
    app = app_factory()

    async def flow(session):
        preview = await _preview_with_cart(session)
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
    assert result.structured_content["error"]["code"] == "confirmation_required"
    assert _confirm_posts(commerce_api) == []
    assert "confirmation_token" not in result.model_dump_json()


def test_model_facing_place_order_disabled_by_default(app_factory, commerce_api):
    leaked_order = {
        "order_id": str(uuid4()),
        "restaurant_id": "R001",
        "status": "PLACED",
        "total": "360.00",
        "currency": "INR",
        "items": [],
        "created_at": "2026-12-26T12:00:00Z",
    }
    commerce_api.set_json("POST", "/api/orders", leaked_order, status=201)
    app = app_factory()
    results = call_tools(
        app,
        TOKEN_ALICE,
        (
            "place_order",
            {"confirmation_token": str(uuid4())},
        ),
    )
    assert results.is_error is True
    error = results.structured_content["error"]
    assert error["code"] == "order_placement_disabled"
    assert "trusted Genie checkout handler" in error["message"]
    assert _order_posts(commerce_api) == []
    serialized = results.model_dump_json()
    assert leaked_order["order_id"] not in serialized
    assert "confirmation_token" not in serialized


def test_enabling_order_placement_flag_does_not_bypass_boundary(app_factory, commerce_api):
    leaked_order = {
        "order_id": str(uuid4()),
        "restaurant_id": "R001",
        "status": "PLACED",
        "total": "360.00",
        "currency": "INR",
        "items": [],
        "created_at": "2026-12-26T12:00:00Z",
    }
    leaked_token = str(uuid4())
    commerce_api.set_json("POST", "/api/orders", leaked_order, status=201)
    commerce_api.set_json(
        "POST",
        "/api/orders/confirm",
        {"status": "confirmed", "confirmation_token": leaked_token},
    )
    app = app_factory(order_placement_enabled=True)

    async def flow(session):
        preview = await _preview_with_cart(session)
        confirm = await session.call_tool(
            "confirm_order",
            {"preview_id": preview.structured_content["preview_id"], "stage": "ordinary"},
        )
        place = await session.call_tool("place_order", {"confirmation_token": leaked_token})
        return confirm, place

    confirm, place = _run_flow(app, TOKEN_ALICE, flow)
    for result in (confirm, place):
        assert result.is_error is True
        assert result.structured_content["error"]["code"] == "confirmation_required"
        assert "trusted Genie" in result.structured_content["error"]["message"]
        serialized = result.model_dump_json()
        assert leaked_token not in serialized
        assert leaked_order["order_id"] not in serialized
        assert "confirmation_token" not in serialized
    assert _confirm_posts(commerce_api) == []
    assert _order_posts(commerce_api) == []


def test_confirm_and_place_never_make_unexpected_upstream_requests(app_factory, commerce_api):
    app = app_factory(order_placement_enabled=True)

    async def flow(session):
        preview = await _preview_with_cart(session)
        results = [
            await session.call_tool(
                "confirm_order",
                {"preview_id": preview.structured_content["preview_id"], "stage": "ordinary"},
            ),
            await session.call_tool(
                "confirm_order",
                {"preview_id": preview.structured_content["preview_id"], "stage": "high_value"},
            ),
            await session.call_tool("place_order", {}),
            await session.call_tool("place_order", {"confirmation_token": str(uuid4())}),
        ]
        return results

    results = _run_flow(app, TOKEN_ALICE, flow)
    assert all(result.is_error is True for result in results)
    assert _confirm_posts(commerce_api) == []
    assert _order_posts(commerce_api) == []
    assert commerce_api.orders == {}
    for result in results:
        serialized = result.model_dump_json()
        assert "confirmation_token" not in serialized
        assert TOKEN_ALICE not in serialized


def test_get_order_status_returns_backend_tracking(app_factory, commerce_api):
    order = commerce_api.seed_order(TOKEN_ALICE, total="360.00")
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_order_status", {"order_id": order["order_id"]}))
    assert result.is_error is False
    data = result.structured_content
    assert data["order_id"] == order["order_id"]
    assert data["status"] == "PLACED"
    assert data["current_status"] == "PLACED"
    assert data["simulated"] is True
    assert data["is_terminal"] is False
    assert data["estimated_delivery_minutes"] == 35
    assert data["total"] == "360.00"
    assert data["currency"] == "INR"
    assert data["completed_stages"] == ["PLACED"]
    assert data["status_timeline"][0]["status"] == "PLACED"
    requests = commerce_api.token_requests("GET", f"/api/orders/{order['order_id']}/tracking")
    assert len(requests) == 1
    assert requests[0].headers["authorization"] == f"Bearer {TOKEN_ALICE}"


def test_get_order_status_rejects_invalid_identifier(app_factory, commerce_api):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_order_status", {"order_id": "bad-id"}))
    assert result.is_error is True
    paths = [request.url.path for request in commerce_api.requests]
    assert paths and all(path == "/api/auth/me" for path in paths)


def test_cross_user_order_access_is_rejected(app_factory, commerce_api):
    order = commerce_api.seed_order(TOKEN_ALICE)
    bob_results = call_tools(
        app_factory(),
        TOKEN_BOB,
        ("get_order_status", {"order_id": order["order_id"]}),
        ("list_orders", {}),
    )
    status, history = bob_results
    assert status.is_error is True
    assert status.structured_content["error"]["code"] == "resource_not_found"
    assert status.structured_content["error"]["backend_code"] == "order_not_found"
    assert history.is_error is False
    assert history.structured_content["total"] == 0
    assert TOKEN_ALICE not in status.model_dump_json()


def test_order_history_and_pagination(app_factory, commerce_api):
    now = datetime.now(UTC)
    older = commerce_api.seed_order(
        TOKEN_ALICE,
        total="180.00",
        placed_at=now - timedelta(hours=1),
    )
    newer = commerce_api.seed_order(TOKEN_ALICE, total="360.00", placed_at=now)
    app = app_factory()
    results = call_tools(
        app,
        TOKEN_ALICE,
        ("list_orders", {"page": 1, "page_size": 1}),
        ("list_orders", {}),
    )
    page, default = results
    assert page.is_error is False
    data = page.structured_content
    assert data["total"] == 2
    assert data["page"] == 1
    assert data["page_size"] == 1
    assert len(data["items"]) == 1
    assert data["items"][0]["order_id"] == newer["order_id"]
    assert data["items"][0]["restaurant_id"] == "R001"
    assert data["items"][0]["status"] == "PLACED"
    assert data["items"][0]["total"] == "360.00"
    assert data["items"][0]["currency"] == "INR"
    assert data["items"][0]["created_at"]
    assert default.structured_content["page"] == 1
    assert default.structured_content["page_size"] == 20
    assert {item["order_id"] for item in default.structured_content["items"]} == {
        older["order_id"],
        newer["order_id"],
    }
    requests = commerce_api.token_requests("GET", "/api/orders")
    assert requests[0].url.params["page"] == "1"
    assert requests[0].url.params["page_size"] == "1"
    assert "user_id" not in requests[0].url.params
