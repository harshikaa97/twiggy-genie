"""Live MCP + Commerce API integration smoke test.

Runs against real HTTP services only. It creates two disposable accounts with
generated credentials and never prints access or confirmation tokens.
"""

from __future__ import annotations

import argparse
import asyncio
import contextvars
import os
import re
import secrets
import socket
import sys
import time
from contextlib import asynccontextmanager
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

EXPECTED_TOOLS = {
    "twiggy_ping",
    "get_profile",
    "update_profile",
    "search_restaurants",
    "get_restaurant",
    "get_restaurant_menu",
    "get_dish",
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
VALID_ORDER_STATUSES = {
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
    "CANCELLED",
}
VALID_PREVIEW_FIELDS = {
    "preview_id",
    "cart_id",
    "cart_version",
    "items",
    "subtotal",
    "total",
    "currency",
    "estimated_delivery_minutes",
    "required_confirmation_stages",
    "expires_at",
    "warnings",
}


class ScenarioFailure(Exception):
    pass


_LAST_OPERATION: contextvars.ContextVar[str] = contextvars.ContextVar(
    "last_operation", default="startup"
)
_SECRET_PATTERNS = (
    re.compile(r"(?i)(bearer\s+)[\x21-\x7e]+"),
    re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"),
    re.compile(r"[A-Za-z0-9_-]{32,}"),
)


def mark_operation(label: str) -> None:
    _LAST_OPERATION.set(label)


def last_operation() -> str:
    return _LAST_OPERATION.get()


def sanitize_message(message: str) -> str:
    text = message.replace("\r", " ").replace("\n", " ").strip()
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(
            lambda match: f"{match.group(1)}[redacted]" if match.lastindex else "[redacted]",
            text,
        )
    text = "".join(ch if 32 <= ord(ch) < 127 else " " for ch in text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:200] + ("..." if len(text) > 200 else "")


def _describe_single(exc: BaseException) -> str:
    message = sanitize_message(str(exc))
    name = type(exc).__name__
    return f"{name}: {message}" if message else name


def describe_exception(exc: BaseException, _seen: set[int] | None = None) -> str:
    seen = _seen if _seen is not None else set()
    if id(exc) in seen:
        return "..."
    seen.add(id(exc))
    if isinstance(exc, BaseExceptionGroup):
        parts: list[str] = []
        for child in exc.exceptions:
            part = describe_exception(child, seen)
            if part not in parts:
                parts.append(part)
        return f"{type(exc).__name__}({', '.join(parts[:5])})"
    chain = [_describe_single(exc)]
    cause = exc.__cause__
    if cause is not None and id(cause) not in seen:
        chain.append(describe_exception(cause, seen))
    return " <- ".join(chain)


def unexpected_failure(exc: BaseException) -> str:
    return f"unexpected {describe_exception(exc)} during {last_operation()}"


def print_environment_diagnostics(args) -> None:
    proxy_keys = sorted(
        key
        for key in os.environ
        if key.lower() in {"http_proxy", "https_proxy", "all_proxy", "no_proxy"}
    )
    print(
        f"Transport: per-request timeout {args.timeout}s; "
        f"proxy env vars set: {proxy_keys or 'none'}; trust_env=False"
    )
    for url in (args.commerce_url, args.mcp_url):
        host = urlsplit(url).hostname
        if not host:
            continue
        started = time.monotonic()
        try:
            addresses = sorted(
                {info[4][0] for info in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)}
            )
            print(
                f"DNS {host}: {', '.join(addresses[:4])} "
                f"({time.monotonic() - started:.2f}s)"
            )
        except OSError as exc:
            print(f"DNS {host}: failed ({describe_exception(exc)})")
    for label, url in (("Commerce API", args.commerce_url), ("MCP server", args.mcp_url)):
        health_url = f"{url.rstrip('/')}/health"
        started = time.monotonic()
        try:
            response = httpx.get(health_url, timeout=args.timeout, trust_env=False)
            print(
                f"Health {label}: {response.status_code} "
                f"({time.monotonic() - started:.2f}s)"
            )
        except httpx.RequestError as exc:
            print(
                f"Health {label}: failed ({describe_exception(exc)}, "
                f"{time.monotonic() - started:.2f}s)"
            )


class Report:
    def __init__(self) -> None:
        self.results: list[tuple[str, str, str]] = []

    def pass_scenario(self, name: str, detail: str) -> None:
        self.results.append((name, "PASS", detail))
        print(f"PASS {name}: {detail}")

    def fail_scenario(self, name: str, detail: str) -> None:
        self.results.append((name, "FAIL", detail))
        print(f"FAIL {name}: {detail}")

    def summary(self) -> int:
        passed = sum(1 for _, state, _ in self.results if state == "PASS")
        failed = sum(1 for _, state, _ in self.results if state == "FAIL")
        skipped = sum(1 for _, state, _ in self.results if state == "SKIPPED")
        print(f"Summary: {passed} passed, {failed} failed, {skipped} skipped")
        return 1 if failed else 0


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ScenarioFailure(message)


def safe_error_code(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return "non-json"
    error = body.get("error") if isinstance(body, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    return code if isinstance(code, str) else "unknown"


def safe_request_failure(method: str, path: str, response: httpx.Response) -> ScenarioFailure:
    return ScenarioFailure(
        f"Commerce API {method} {path} returned {response.status_code} "
        f"({safe_error_code(response)})"
    )


async def api_request(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    *,
    token: str | None = None,
    params: dict | None = None,
    json_body: object | None = None,
    expected: int | None = None,
) -> httpx.Response:
    mark_operation(f"Commerce API {method} {path}")
    headers = {"Authorization": f"Bearer {token}"} if token else None
    try:
        response = await client.request(
            method, path, headers=headers, params=params, json=json_body
        )
    except httpx.TimeoutException as exc:
        raise ScenarioFailure(
            f"Commerce API {method} {path} timed out ({describe_exception(exc)})"
        ) from None
    except httpx.RequestError as exc:
        raise ScenarioFailure(
            f"Commerce API {method} {path} network error ({describe_exception(exc)})"
        ) from None
    if expected is not None and response.status_code != expected:
        raise safe_request_failure(method, path, response)
    return response


async def create_account(
    client: httpx.AsyncClient,
    label: str,
    *,
    city: str,
    diet: str,
    name_prefix: str,
) -> dict[str, str]:
    suffix = uuid4().hex[:10]
    email = f"live-smoke-{label}-{suffix}@example.com"
    password = secrets.token_urlsafe(24)
    name = f"{name_prefix} {suffix}"
    signup = await api_request(
        client,
        "POST",
        "/api/auth/signup",
        json_body={
            "email": email,
            "password": password,
            "name": name,
            "city": city,
            "diet": diet,
            "allergens": [],
        },
        expected=201,
    )
    signup_token = signup.json().get("access_token")
    require(bool(signup_token), "signup response missing access token")
    login = await api_request(
        client,
        "POST",
        "/api/auth/login",
        json_body={"email": email, "password": password},
        expected=200,
    )
    token = login.json().get("access_token")
    require(bool(token), "login response missing access token")
    me = await api_request(client, "GET", "/api/auth/me", token=token, expected=200)
    user_id = me.json().get("id")
    require(isinstance(user_id, str) and len(user_id) == 36, "auth/me did not return a user UUID")
    return {
        "email": email,
        "password": password,
        "token": token,
        "name": name,
        "id": user_id,
        "city": city,
    }


@asynccontextmanager
async def mcp_session(mcp_url: str, token: str, timeout_seconds: float):
    base = mcp_url.rstrip("/")
    mark_operation(f"MCP connect {base}/mcp")
    async with httpx2.AsyncClient(
        base_url=base,
        headers={"Authorization": f"Bearer {token}"},
        timeout=httpx2.Timeout(timeout_seconds),
        trust_env=False,
    ) as http_client:
        mark_operation(f"MCP initialize {base}/mcp")
        async with streamable_http_client(f"{base}/mcp", http_client=http_client) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                yield session
                mark_operation(f"MCP session close {base}/mcp")


async def raw_mcp_initialize_status(mcp_url: str, token: str | None, timeout_seconds: float) -> int:
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "live-integration-smoke", "version": "1.0"},
        },
    }
    url = f"{mcp_url.rstrip('/')}/mcp"
    mark_operation(f"MCP initialize auth check {url}")
    try:
        async with httpx2.AsyncClient(
            timeout=httpx2.Timeout(timeout_seconds), trust_env=False
        ) as client:
            response = await client.post(url, headers=headers, json=body)
            return response.status_code
    except httpx2.TimeoutException as exc:
        raise ScenarioFailure(
            f"MCP auth check {url} timed out ({describe_exception(exc)})"
        ) from None
    except httpx2.RequestError as exc:
        raise ScenarioFailure(
            f"MCP auth check {url} network error ({describe_exception(exc)})"
        ) from None


async def mcp_call(session: ClientSession, name: str, arguments: dict | None = None):
    mark_operation(f"MCP tool {name}")
    try:
        return await session.call_tool(name, arguments or {})
    except BaseException as exc:  # noqa: BLE001 - safe type-only failure message
        if isinstance(exc, (KeyboardInterrupt, SystemExit, asyncio.CancelledError)):
            raise
        raise ScenarioFailure(
            f"MCP tool {name} request failed ({describe_exception(exc)})"
        ) from None


def tool_error(result) -> dict:
    if not result.is_error:
        return {}
    payload = result.structured_content if isinstance(result.structured_content, dict) else {}
    error = payload.get("error")
    return error if isinstance(error, dict) else {}


def tool_success(result, name: str) -> dict:
    error = tool_error(result)
    require(not result.is_error, f"{name} failed with {error.get('code', 'tool_error')}")
    data = result.structured_content
    require(isinstance(data, dict), f"{name} returned no structured object")
    return data


def result_serialized(result) -> str:
    return result.model_dump_json()


def no_confirmation_token(result, label: str) -> None:
    serialized = result_serialized(result)
    require("confirmation_token" not in serialized, f"{label} exposed confirmation_token")


def decimal_value(value: object, label: str) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ScenarioFailure(f"{label} is not a valid decimal") from None
    require(amount.is_finite(), f"{label} is not finite")
    return amount


def money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


async def scenario_authentication(report: Report, state: dict, args) -> None:
    name = "Authentication and MCP interface"
    try:
        async with httpx.AsyncClient(
            base_url=args.commerce_url,
            timeout=httpx.Timeout(args.timeout),
            trust_env=False,
        ) as client:
            user1 = await create_account(
                client,
                "a",
                city="Delhi",
                diet="nonveg",
                name_prefix="Live Smoke A",
            )
        state["client"] = httpx.AsyncClient(
            base_url=args.commerce_url,
            timeout=httpx.Timeout(args.timeout),
            trust_env=False,
        )
        state["user1"] = user1

        unauthenticated = await raw_mcp_initialize_status(args.mcp_url, None, args.timeout)
        require(
            unauthenticated == 401, f"MCP without auth returned {unauthenticated}, expected 401"
        )
        invalid = await raw_mcp_initialize_status(
            args.mcp_url, "invalid-live-smoke-token", args.timeout
        )
        require(invalid == 401, f"MCP with invalid token returned {invalid}, expected 401")

        async with mcp_session(args.mcp_url, user1["token"], args.timeout) as session:
            tools = await session.list_tools()
            names = {tool.name for tool in tools.tools}
            require(
                names == EXPECTED_TOOLS,
                f"expected 18 tools, found {len(names)}",
            )
            state["tool_count"] = len(names)
        report.pass_scenario(
            name,
            "signup/login/me succeeded; MCP 401 checks passed; 18 tools discovered",
        )
    except ScenarioFailure as exc:
        report.fail_scenario(name, str(exc))
    except BaseException as exc:  # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        report.fail_scenario(name, unexpected_failure(exc))


async def scenario_discovery(report: Report, state: dict, args) -> None:
    name = "Discovery journey"
    user1 = state.get("user1")
    if user1 is None:
        report.fail_scenario(name, "depends on authentication scenario")
        return
    try:
        async with mcp_session(args.mcp_url, user1["token"], args.timeout) as session:
            profile = tool_success(await mcp_call(session, "get_profile"), "get_profile")
            require(profile.get("name") == user1["name"], "profile name mismatch")
            require(profile.get("city") == "Delhi", "initial profile city mismatch")
            require(profile.get("diet") == "nonveg", "initial profile diet mismatch")

            updated = tool_success(
                await mcp_call(
                    session,
                    "update_profile",
                    {
                        "city": "Pune",
                        "diet": "veg",
                        "latitude": 18.5204,
                        "longitude": 73.8567,
                    },
                ),
                "update_profile",
            )
            require(updated.get("city") == "Pune", "profile city was not updated")
            require(updated.get("diet") == "veg", "profile diet was not tightened to veg")

            search = tool_success(
                await mcp_call(
                    session,
                    "search_restaurants",
                    {"is_open": True, "sort": "rating", "page_size": 20},
                ),
                "search_restaurants",
            )
            restaurants = search.get("items")
            require(
                isinstance(restaurants, list) and len(restaurants) >= 2, "fewer than 2 restaurants"
            )
            first = restaurants[0]
            second = next(item for item in restaurants if item.get("id") != first.get("id"))
            restaurant_id = first.get("id")
            restaurant2_id = second.get("id")
            require(isinstance(restaurant_id, str) and restaurant_id, "missing restaurant ID")
            require(
                isinstance(restaurant2_id, str) and restaurant2_id, "missing second restaurant ID"
            )
            state["restaurant1"] = {"id": restaurant_id, "name": first.get("name")}
            state["restaurant2"] = {"id": restaurant2_id, "name": second.get("name")}

            details = tool_success(
                await mcp_call(session, "get_restaurant", {"restaurant_id": restaurant_id}),
                "get_restaurant",
            )
            require(details.get("id") == restaurant_id, "restaurant details mismatch")
            require(details.get("name") == first.get("name"), "restaurant name mismatch")

            menu = tool_success(
                await mcp_call(
                    session,
                    "get_restaurant_menu",
                    {"restaurant_id": restaurant_id, "page_size": 50},
                ),
                "get_restaurant_menu",
            )
            dishes = menu.get("items")
            require(isinstance(dishes, list) and dishes, "menu returned no compatible dishes")
            dish = max(dishes, key=lambda item: decimal_value(item.get("price"), "dish price"))
            dish_id = dish.get("id")
            require(isinstance(dish_id, str) and dish_id, "missing dish ID")
            price = decimal_value(dish.get("price"), "dish price")
            require(price > 0, "dish price is not positive")
            state["dish"] = {
                "id": dish_id,
                "price": str(price),
                "name": dish.get("name"),
                "restaurant_id": dish.get("restaurant_id"),
            }

            dish_details = tool_success(
                await mcp_call(session, "get_dish", {"dish_id": dish_id}),
                "get_dish",
            )
            require(dish_details.get("id") == dish_id, "dish details mismatch")
            require(
                decimal_value(dish_details.get("price"), "dish detail price") == price,
                "dish detail price mismatch",
            )
        report.pass_scenario(
            name,
            f"profile configured for Pune/veg; discovered restaurant {restaurant_id} "
            f"and dish {dish_id}",
        )
    except ScenarioFailure as exc:
        report.fail_scenario(name, str(exc))
    except BaseException as exc:  # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        report.fail_scenario(name, unexpected_failure(exc))


async def scenario_cart(report: Report, state: dict, args) -> None:
    name = "Cart journey"
    user1 = state.get("user1")
    dish = state.get("dish")
    restaurant2 = state.get("restaurant2")
    if user1 is None or dish is None or restaurant2 is None:
        report.fail_scenario(name, "depends on earlier scenarios")
        return
    try:
        price = decimal_value(dish["price"], "dish price")
        quantity = int(Decimal("2000") // price) + 1
        if quantity > 50:
            quantity = 50
        if quantity >= 50:
            quantity = 49
        budget = price * quantity
        budget_text = money(budget)
        state["quantity"] = quantity
        state["budget_text"] = budget_text
        state["expected_total_text"] = money(price * quantity)
        state["expect_high_value"] = price * quantity > Decimal("2000.00")

        async with mcp_session(args.mcp_url, user1["token"], args.timeout) as session:
            cart = tool_success(await mcp_call(session, "get_cart"), "get_cart")
            require(cart.get("items") == [], "new user cart is not empty")

            budget_cart = tool_success(
                await mcp_call(session, "set_cart_budget", {"hard_budget": budget_text}),
                "set_cart_budget",
            )
            require(
                budget_cart.get("hard_budget") == budget_text,
                "hard budget was not stored by the backend",
            )

            added = tool_success(
                await mcp_call(
                    session,
                    "add_to_cart",
                    {"dish_id": dish["id"], "quantity": 1},
                ),
                "add_to_cart",
            )
            require(len(added.get("items", [])) == 1, "cart does not contain one item")
            item = added["items"][0]
            item_id = item.get("item_id")
            require(isinstance(item_id, str), "cart item ID missing")
            require(item.get("dish_id") == dish["id"], "cart item dish mismatch")
            require(item.get("quantity") == 1, "cart item quantity mismatch")
            require(
                decimal_value(item.get("line_total"), "line total") == price,
                "cart line total mismatch",
            )
            require(
                decimal_value(added.get("subtotal"), "subtotal") == price,
                "cart subtotal mismatch",
            )

            updated = tool_success(
                await mcp_call(
                    session,
                    "update_cart_item",
                    {"item_id": item_id, "quantity": quantity},
                ),
                "update_cart_item",
            )
            require(updated["items"][0]["quantity"] == quantity, "updated quantity mismatch")
            require(
                decimal_value(updated.get("subtotal"), "subtotal") == price * quantity,
                "updated subtotal mismatch",
            )
            require(
                decimal_value(updated.get("total"), "total") == price * quantity,
                "updated total mismatch",
            )

            exceed_qty = quantity + 1
            require(exceed_qty <= 50, "test quantity would exceed backend bound")
            tool_success(
                await mcp_call(
                    session,
                    "update_cart_item",
                    {"item_id": item_id, "quantity": exceed_qty},
                ),
                "update_cart_item",
            )
            over_budget = await mcp_call(session, "preview_order")
            require(over_budget.is_error, "preview above hard budget was not rejected")
            error = tool_error(over_budget)
            require(
                error.get("backend_code") == "BUDGET_EXCEEDED",
                f"expected BUDGET_EXCEEDED, got {error.get('backend_code')}",
            )

            restored = tool_success(
                await mcp_call(
                    session,
                    "update_cart_item",
                    {"item_id": item_id, "quantity": quantity},
                ),
                "update_cart_item",
            )
            require(restored["items"][0]["quantity"] == quantity, "restored quantity mismatch")

            increased = await mcp_call(
                session,
                "set_cart_budget",
                {"hard_budget": money(price * (quantity + 1))},
            )
            require(increased.is_error, "hard budget increase was not blocked")
            require(
                tool_error(increased).get("code") == "confirmation_required",
                "hard budget increase returned the wrong error code",
            )
            removed = await mcp_call(session, "set_cart_budget", {"hard_budget": None})
            require(removed.is_error, "hard budget removal was not blocked")
            require(
                tool_error(removed).get("code") == "confirmation_required",
                "hard budget removal returned the wrong error code",
            )

            menu2 = tool_success(
                await mcp_call(
                    session,
                    "get_restaurant_menu",
                    {"restaurant_id": restaurant2["id"], "page_size": 5},
                ),
                "get_restaurant_menu",
            )
            require(bool(menu2.get("items")), "second restaurant has no compatible dish")
            dish2_id = menu2["items"][0].get("id")
            mixed = await mcp_call(
                session,
                "add_to_cart",
                {"dish_id": dish2_id, "quantity": 1},
            )
            require(mixed.is_error, "mixed-restaurant cart addition was not rejected")
            require(
                tool_error(mixed).get("backend_code") == "MIXED_RESTAURANT_CART",
                "mixed-restaurant cart returned the wrong backend code",
            )

            final_cart = tool_success(await mcp_call(session, "get_cart"), "get_cart")
            require(len(final_cart.get("items", [])) == 1, "cart changed after rejected addition")
            require(
                final_cart["items"][0]["quantity"] == quantity,
                "cart quantity changed after blocked operations",
            )
            require(
                final_cart.get("hard_budget") == budget_text,
                "hard budget changed after blocked operations",
            )
            state["cart_id"] = final_cart.get("cart_id")
            state["cart_version"] = final_cart.get("version")
            state["cart_total_text"] = final_cart.get("total")
        report.pass_scenario(
            name,
            f"cart add/update/totals passed; hard budget rejection and boundaries passed; "
            f"mixed-restaurant guardrail passed (quantity {quantity}, total {state['cart_total_text']})",
        )
    except ScenarioFailure as exc:
        report.fail_scenario(name, str(exc))
    except BaseException as exc:  # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        report.fail_scenario(name, unexpected_failure(exc))


async def scenario_checkout_safety(report: Report, state: dict, args) -> None:
    name = "Checkout safety"
    user1 = state.get("user1")
    if user1 is None or state.get("cart_total_text") is None:
        report.fail_scenario(name, "depends on earlier scenarios")
        return
    try:
        async with mcp_session(args.mcp_url, user1["token"], args.timeout) as session:
            preview = await mcp_call(session, "preview_order")
            no_confirmation_token(preview, "preview_order")
            preview_data = tool_success(preview, "preview_order")
            require(
                VALID_PREVIEW_FIELDS <= set(preview_data),
                "preview is missing authoritative checkout fields",
            )
            require(preview_data.get("currency") == "INR", "preview currency is not INR")
            require(bool(preview_data.get("preview_id")), "preview ID missing")
            require(preview_data.get("cart_id") == state.get("cart_id"), "preview cart mismatch")
            require(
                decimal_value(preview_data.get("total"), "preview total")
                == decimal_value(state["cart_total_text"], "cart total"),
                "preview total differs from backend cart total",
            )
            require(
                len(preview_data.get("items", [])) == 1,
                "preview item list does not match cart",
            )
            require(
                preview_data["items"][0].get("quantity") == state["quantity"],
                "preview quantity mismatch",
            )
            required_stages = preview_data.get("required_confirmation_stages")
            require(
                isinstance(required_stages, list) and "ordinary" in required_stages,
                "preview missing ordinary confirmation stage",
            )
            if state.get("expect_high_value"):
                require(
                    "high_value" in required_stages,
                    "high-value preview did not require the high_value stage",
                )
            state["preview_id"] = preview_data["preview_id"]
            state["preview_total_text"] = preview_data["total"]
            state["required_stages"] = required_stages

            confirm = await mcp_call(
                session,
                "confirm_order",
                {"preview_id": preview_data["preview_id"], "stage": "ordinary"},
            )
            no_confirmation_token(confirm, "confirm_order")
            require(confirm.is_error, "model-facing confirm_order did not fail closed")
            require(
                tool_error(confirm).get("code") == "confirmation_required",
                "confirm_order returned the wrong error code",
            )

            place = await mcp_call(session, "place_order", {})
            no_confirmation_token(place, "place_order")
            require(place.is_error, "model-facing place_order did not fail closed")
            require(
                tool_error(place).get("code")
                in {"order_placement_disabled", "confirmation_required"},
                "place_order returned the wrong error code",
            )
            with_token = await mcp_call(
                session,
                "place_order",
                {"confirmation_token": str(uuid4())},
            )
            no_confirmation_token(with_token, "place_order with model token")
            require(with_token.is_error, "model-facing place_order accepted a token argument")

            history = tool_success(await mcp_call(session, "list_orders"), "list_orders")
            require(history.get("total") == 0, "model-facing tools created an order")
        report.pass_scenario(
            name,
            f"preview authoritative; confirm_order and place_order failed closed; "
            f"no confirmation token or order created (required stages: {required_stages})",
        )
    except ScenarioFailure as exc:
        report.fail_scenario(name, str(exc))
    except BaseException as exc:  # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        report.fail_scenario(name, unexpected_failure(exc))


async def scenario_trusted_checkout(report: Report, state: dict, args) -> None:
    name = "Trusted checkout contract"
    user1 = state.get("user1")
    preview_id = state.get("preview_id")
    if user1 is None or preview_id is None:
        report.fail_scenario(name, "depends on earlier scenarios")
        return
    client: httpx.AsyncClient | None = state.get("client")
    if client is None:
        report.fail_scenario(name, "Commerce API client unavailable")
        return
    try:
        required_stages = state.get("required_stages") or ["ordinary"]
        ordinary = await api_request(
            client,
            "POST",
            "/api/orders/confirm",
            token=user1["token"],
            json_body={"preview_id": preview_id, "stage": "ordinary", "confirmed": True},
            expected=200,
        )
        ordinary_data = ordinary.json()
        require(ordinary_data.get("status") == "confirmed", "ordinary confirmation not accepted")
        token = ordinary_data.get("confirmation_token")
        if "high_value" in required_stages:
            require(token is None, "high-value ordinary confirmation issued a token")
            require(
                ordinary_data.get("next_stage") == "high_value",
                "high-value ordinary confirmation did not request high_value",
            )
            high = await api_request(
                client,
                "POST",
                "/api/orders/confirm",
                token=user1["token"],
                json_body={
                    "preview_id": preview_id,
                    "stage": "high_value",
                    "confirmed": True,
                },
                expected=200,
            )
            high_data = high.json()
            require(high_data.get("status") == "confirmed", "high-value confirmation not accepted")
            token = high_data.get("confirmation_token")
        require(isinstance(token, str) and token, "trusted confirmation did not return a token")

        try:
            placement = await client.post(
                "/api/orders",
                headers={"Authorization": f"Bearer {user1['token']}"},
                json={"confirmation_token": token},
            )
        except httpx.TimeoutException:
            raise ScenarioFailure(
                "placement timed out; state ambiguous and was not retried"
            ) from None
        except httpx.RequestError:
            raise ScenarioFailure(
                "placement network error; state ambiguous and was not retried"
            ) from None
        if placement.status_code != 201:
            raise safe_request_failure("POST", "/api/orders", placement)
        order = placement.json()
        require(bool(order.get("order_id")), "placement response missing order_id")
        require(order.get("status") == "PLACED", "new order status is not PLACED")
        require(order.get("currency") == "INR", "order currency is not INR")
        require(
            decimal_value(order.get("total"), "order total")
            == decimal_value(state["preview_total_text"], "preview total"),
            "order total differs from preview total",
        )
        state["order_id"] = order["order_id"]
        state["order_total_text"] = order["total"]
        state["order_restaurant_id"] = order.get("restaurant_id")
        report.pass_scenario(
            name,
            f"trusted confirmation and single placement succeeded for preview {preview_id}; "
            f"order {order['order_id']} total {order['total']} INR",
        )
    except ScenarioFailure as exc:
        report.fail_scenario(name, str(exc))
    except BaseException as exc:  # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        report.fail_scenario(name, unexpected_failure(exc))


async def scenario_tracking(report: Report, state: dict, args) -> None:
    name = "MCP order tracking"
    user1 = state.get("user1")
    order_id = state.get("order_id")
    if user1 is None or order_id is None:
        report.fail_scenario(name, "depends on trusted checkout scenario")
        return
    try:
        async with mcp_session(args.mcp_url, user1["token"], args.timeout) as session:
            status = tool_success(
                await mcp_call(session, "get_order_status", {"order_id": order_id}),
                "get_order_status",
            )
            require(status.get("order_id") == order_id, "tracking order ID mismatch")
            require(
                status.get("status") in VALID_ORDER_STATUSES,
                "tracking returned an invalid lifecycle status",
            )
            require(
                decimal_value(status.get("total"), "tracking total")
                == decimal_value(state["order_total_text"], "order total"),
                "tracking total mismatch",
            )
            require(
                status.get("restaurant_id") == state.get("order_restaurant_id"),
                "tracking restaurant mismatch",
            )
            require(isinstance(status.get("status_timeline"), list), "tracking timeline missing")

            history = tool_success(await mcp_call(session, "list_orders"), "list_orders")
            items = history.get("items")
            require(isinstance(items, list) and items, "order history is empty")
            order_ids = {item.get("order_id") for item in items}
            require(order_id in order_ids, "placed order missing from history")
            entry = next(item for item in items if item.get("order_id") == order_id)
            require(
                entry.get("status") in VALID_ORDER_STATUSES,
                "history returned an invalid lifecycle status",
            )
            require(
                decimal_value(entry.get("total"), "history total")
                == decimal_value(state["order_total_text"], "order total"),
                "history total mismatch",
            )
        report.pass_scenario(
            name,
            f"get_order_status and list_orders returned the placed order ({status['status']})",
        )
    except ScenarioFailure as exc:
        report.fail_scenario(name, str(exc))
    except BaseException as exc:  # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        report.fail_scenario(name, unexpected_failure(exc))


async def scenario_isolation(report: Report, state: dict, args) -> None:
    name = "User isolation"
    user1 = state.get("user1")
    order_id = state.get("order_id")
    client: httpx.AsyncClient | None = state.get("client")
    if user1 is None or order_id is None or client is None:
        report.fail_scenario(name, "depends on earlier scenarios")
        return
    try:
        user2 = await create_account(
            client,
            "b",
            city="Mumbai",
            diet="veg",
            name_prefix="Live Smoke B",
        )
        state["user2"] = user2
        async with mcp_session(args.mcp_url, user2["token"], args.timeout) as bob_session:
            profile2 = tool_success(await mcp_call(bob_session, "get_profile"), "get_profile")
            require(profile2.get("name") == user2["name"], "second user profile mismatch")
            require(profile2.get("city") == "Mumbai", "second user city mismatch")
            cart2 = tool_success(await mcp_call(bob_session, "get_cart"), "get_cart")
            require(cart2.get("items") == [], "second user cart is not empty")
            cart2_id = cart2.get("cart_id")
            require(bool(cart2_id), "second user cart ID missing")

            cross_status = await mcp_call(
                bob_session,
                "get_order_status",
                {"order_id": order_id},
            )
            require(cross_status.is_error, "second user could read first user's order")
            cross_error = tool_error(cross_status)
            require(
                cross_error.get("code") == "resource_not_found"
                and cross_error.get("backend_code") == "order_not_found",
                "cross-user order access returned an unexpected error code",
            )
            history2 = tool_success(await mcp_call(bob_session, "list_orders"), "list_orders")
            require(history2.get("total") == 0, "second user history contains orders")

        async with mcp_session(args.mcp_url, user1["token"], args.timeout) as alice_session:
            profile1 = tool_success(await mcp_call(alice_session, "get_profile"), "get_profile")
            cart1 = tool_success(await mcp_call(alice_session, "get_cart"), "get_cart")
            require(profile1.get("name") != profile2.get("name"), "profiles are not isolated")
            require(profile1.get("city") != profile2.get("city"), "profile cities are not isolated")
            require(cart1.get("cart_id") != cart2_id, "active carts are not isolated")
            require(cart1.get("items") == [], "first user active cart was not reset after order")
        report.pass_scenario(
            name,
            "second user has separate profile and cart; cross-user order access returned order_not_found",
        )
    except ScenarioFailure as exc:
        report.fail_scenario(name, str(exc))
    except BaseException as exc:  # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        report.fail_scenario(name, unexpected_failure(exc))


class _StopMCP(Exception):
    pass


async def _find_compatible_dish(
    client: httpx.AsyncClient, token: str
) -> tuple[str, dict]:
    search = await api_request(
        client,
        "GET",
        "/api/restaurants",
        token=token,
        params={"is_open": "true", "sort": "rating", "page_size": 20},
        expected=200,
    )
    restaurants = search.json().get("items", [])
    for restaurant in restaurants:
        restaurant_id = restaurant.get("id")
        if not isinstance(restaurant_id, str) or not restaurant_id:
            continue
        menu = await api_request(
            client,
            "GET",
            f"/api/restaurants/{restaurant_id}/menu",
            token=token,
            params={"page_size": 50},
            expected=200,
        )
        dishes = menu.json().get("items", [])
        if dishes:
            return restaurant_id, dishes[0]
    raise ScenarioFailure("no compatible dish found for profile")


async def _compare_cart(
    client: httpx.AsyncClient, token: str, label: str, mcp_data: dict
) -> None:
    mark_operation(f"Commerce API GET /api/cart after {label}")
    direct = await api_request(client, "GET", "/api/cart", token=token, expected=200)
    direct_data = direct.json()
    mcp_cmp = dict(mcp_data)
    direct_cmp = dict(direct_data)
    if mcp_data.get("items") == [] and direct_data.get("items") == []:
        # The backend creates a temporary empty cart per GET without committing it,
        # so cart_id differs between two empty-cart reads for the same user.
        mcp_cmp.pop("cart_id", None)
        direct_cmp.pop("cart_id", None)
    match = mcp_cmp == direct_cmp
    print(
        f"COMPARE {label}: MCP result vs direct GET /api/cart -> "
        f"{'MATCH' if match else 'MISMATCH'}"
    )
    if not match:
        diff_keys = sorted(
            key
            for key in set(mcp_cmp) | set(direct_cmp)
            if mcp_cmp.get(key) != direct_cmp.get(key)
        )
        print(f"  differing keys: {diff_keys}")
        for key in diff_keys[:6]:
            mcp_value = repr(mcp_cmp.get(key))[:120]
            direct_value = repr(direct_cmp.get(key))[:120]
            print(f"  {key}: MCP={mcp_value} direct={direct_value}")
        raise ScenarioFailure(f"{label} result differs from direct GET /api/cart")


async def run_focused_cart(args) -> int:
    print("Focused cart production test")
    print(f"Commerce API: {args.commerce_url}")
    print(f"MCP server: {args.mcp_url}")
    print_environment_diagnostics(args)
    failures = 0
    mcp_failed = False
    client = httpx.AsyncClient(
        base_url=args.commerce_url,
        timeout=httpx.Timeout(args.timeout),
        trust_env=False,
    )
    try:
        try:
            mark_operation("Commerce API authentication (account A)")
            user_a = await create_account(
                client, "focus-a", city="Pune", diet="veg", name_prefix="Focused A"
            )
            print("PASS Authentication: disposable account signup/login/me")
            mark_operation("Commerce API profile setup (account A)")
            await api_request(
                client,
                "PATCH",
                "/api/profile",
                token=user_a["token"],
                json_body={
                    "city": "Pune",
                    "diet": "veg",
                    "latitude": 18.5204,
                    "longitude": 73.8567,
                },
                expected=200,
            )
            restaurant_id, dish = await _find_compatible_dish(client, user_a["token"])
            dish_id = dish.get("id")
            require(isinstance(dish_id, str) and bool(dish_id), "missing dish ID")
            price = decimal_value(dish.get("price"), "dish price")
            budget_text = money(price * 3)
            print(
                f"PASS Direct discovery: restaurant {restaurant_id}, "
                f"dish {dish_id}, price {money(price)}"
            )
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            detail = str(exc) if isinstance(exc, ScenarioFailure) else describe_exception(exc)
            print(f"FAIL Setup: {detail} during {last_operation()}")
            return 1

        async def step_mcp(label: str, operation) -> tuple[bool, dict | None]:
            mark_operation(f"MCP tool {label}")
            try:
                value = await operation()
                require(isinstance(value, dict), f"{label} returned no structured object")
                print(f"PASS MCP {label}")
                return True, value
            except BaseException as exc:
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                detail = (
                    str(exc) if isinstance(exc, ScenarioFailure) else describe_exception(exc)
                )
                print(f"FAIL MCP {label}: {detail} during {last_operation()}")
                return False, None

        token_a = user_a["token"]
        item_ids: dict[str, str] = {}

        try:
            async with mcp_session(args.mcp_url, token_a, args.timeout) as session:
                print("PASS MCP initialize")

                async def step_get_cart_empty() -> dict:
                    cart = tool_success(await mcp_call(session, "get_cart"), "get_cart")
                    await _validate_empty_cart(cart, client, token_a)
                    return cart

                async def step_set_budget() -> dict:
                    cart = tool_success(
                        await mcp_call(
                            session, "set_cart_budget", {"hard_budget": budget_text}
                        ),
                        "set_cart_budget",
                    )
                    await _validate_budget_cart(cart, budget_text, client, token_a)
                    return cart

                async def step_add_item() -> dict:
                    cart = tool_success(
                        await mcp_call(
                            session,
                            "add_to_cart",
                            {"dish_id": dish_id, "quantity": 1},
                        ),
                        "add_to_cart",
                    )
                    item = cart.get("items", [{}])[0]
                    item_id = item.get("item_id")
                    require(isinstance(item_id, str), "cart item ID missing")
                    item_ids["id"] = item_id
                    await _validate_added_cart(cart, item_id, dish_id, client, token_a)
                    return cart

                async def step_get_cart_item() -> dict:
                    cart = tool_success(await mcp_call(session, "get_cart"), "get_cart")
                    await _validate_cart_item(cart, item_ids["id"], 1, client, token_a)
                    return cart

                async def step_update_item() -> dict:
                    item_id = item_ids["id"]
                    cart = tool_success(
                        await mcp_call(
                            session,
                            "update_cart_item",
                            {"item_id": item_id, "quantity": 2},
                        ),
                        "update_cart_item",
                    )
                    await _validate_cart_item(cart, item_id, 2, client, token_a)
                    return cart

                async def step_remove_item() -> dict:
                    item_id = item_ids["id"]
                    cart = tool_success(
                        await mcp_call(session, "remove_cart_item", {"item_id": item_id}),
                        "remove_cart_item",
                    )
                    await _validate_removed_cart(cart, client, token_a)
                    return cart

                for label, operation in (
                    ("get_cart", step_get_cart_empty),
                    ("set_cart_budget", step_set_budget),
                    ("add_to_cart", step_add_item),
                    ("get_cart", step_get_cart_item),
                    ("update_cart_item", step_update_item),
                    ("remove_cart_item", step_remove_item),
                ):
                    ok, _ = await step_mcp(label, operation)
                    if not ok:
                        raise _StopMCP
        except _StopMCP:
            failures += 1
            mcp_failed = True
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            detail = str(exc) if isinstance(exc, ScenarioFailure) else describe_exception(exc)
            print(f"FAIL MCP session: {detail} during {last_operation()}")
            failures += 1
            mcp_failed = True

        try:
            mark_operation("Commerce API authentication (account B)")
            user_b = await create_account(
                client, "focus-b", city="Pune", diet="veg", name_prefix="Focused B"
            )
            mark_operation("Commerce API profile setup (account B)")
            await api_request(
                client,
                "PATCH",
                "/api/profile",
                token=user_b["token"],
                json_body={
                    "city": "Pune",
                    "diet": "veg",
                    "latitude": 18.5204,
                    "longitude": 73.8567,
                },
                expected=200,
            )
            token_b = user_b["token"]
            cart = (
                await api_request(client, "GET", "/api/cart", token=token_b, expected=200)
            ).json()
            require(cart.get("items") == [], "new direct cart is not empty")
            print("PASS Direct get_cart")
            budget = (
                await api_request(
                    client,
                    "PUT",
                    "/api/cart/budget",
                    token=token_b,
                    json_body={"hard_budget": budget_text},
                    expected=200,
                )
            ).json()
            require(budget.get("hard_budget") == budget_text, "direct budget mismatch")
            print("PASS Direct set_cart_budget")
            added = (
                await api_request(
                    client,
                    "POST",
                    "/api/cart/items",
                    token=token_b,
                    json_body={"dish_id": dish_id, "quantity": 1},
                    expected=201,
                )
            ).json()
            require(len(added.get("items", [])) == 1, "direct cart did not contain one item")
            item_id_b = added["items"][0].get("item_id")
            require(isinstance(item_id_b, str), "direct cart item ID missing")
            print("PASS Direct add_to_cart")
            got = (
                await api_request(client, "GET", "/api/cart", token=token_b, expected=200)
            ).json()
            require(
                len(got.get("items", [])) == 1
                and got["items"][0].get("item_id") == item_id_b,
                "direct get_cart mismatch",
            )
            print("PASS Direct get_cart")
            updated = (
                await api_request(
                    client,
                    "PATCH",
                    f"/api/cart/items/{item_id_b}",
                    token=token_b,
                    json_body={"quantity": 2},
                    expected=200,
                )
            ).json()
            require(updated["items"][0].get("quantity") == 2, "direct quantity mismatch")
            print("PASS Direct update_cart_item")
            removed = (
                await api_request(
                    client,
                    "DELETE",
                    f"/api/cart/items/{item_id_b}",
                    token=token_b,
                    expected=200,
                )
            ).json()
            require(removed.get("items") == [], "direct cart not empty after remove")
            print("PASS Direct remove_cart_item")
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            detail = str(exc) if isinstance(exc, ScenarioFailure) else describe_exception(exc)
            print(f"FAIL Direct Commerce API flow: {detail} during {last_operation()}")
            failures += 1
    finally:
        await client.aclose()
    print(
        f"Focused summary: MCP {'FAIL' if mcp_failed else 'PASS'}, "
        f"failures {failures}"
    )
    return 1 if failures else 0


async def _validate_empty_cart(cart: dict, client, token: str) -> None:
    require(cart.get("items") == [], "new user cart is not empty")
    await _compare_cart(client, token, "get_cart", cart)


async def _validate_budget_cart(
    cart: dict, budget_text: str, client, token: str
) -> None:
    require(cart.get("hard_budget") == budget_text, "hard budget was not stored by the backend")
    await _compare_cart(client, token, "set_cart_budget", cart)


async def _validate_added_cart(
    cart: dict, item_id: str | None, dish_id: str, client, token: str
) -> None:
    require(len(cart.get("items", [])) == 1, "cart does not contain one item")
    require(isinstance(item_id, str), "cart item ID missing")
    require(cart["items"][0].get("dish_id") == dish_id, "cart item dish mismatch")
    require(cart["items"][0].get("quantity") == 1, "cart item quantity mismatch")
    await _compare_cart(client, token, "add_to_cart", cart)


async def _validate_cart_item(
    cart: dict, item_id: str, quantity: int, client, token: str
) -> None:
    items = cart.get("items", [])
    require(len(items) == 1, "cart does not contain one item")
    require(items[0].get("item_id") == item_id, "cart item ID mismatch")
    require(items[0].get("quantity") == quantity, "cart item quantity mismatch")
    await _compare_cart(client, token, f"cart quantity {quantity}", cart)


async def _validate_removed_cart(cart: dict, client, token: str) -> None:
    require(cart.get("items") == [], "cart is not empty after remove")
    await _compare_cart(client, token, "remove_cart_item", cart)


async def run(args) -> int:
    report = Report()
    state: dict = {}
    print(f"Commerce API: {args.commerce_url}")
    print(f"MCP server: {args.mcp_url}")
    print_environment_diagnostics(args)
    scenarios = [
        scenario_authentication,
        scenario_discovery,
        scenario_cart,
        scenario_checkout_safety,
        scenario_trusted_checkout,
        scenario_tracking,
        scenario_isolation,
    ]
    try:
        for scenario in scenarios:
            await scenario(report, state, args)
    finally:
        client = state.get("client")
        if client is not None:
            await client.aclose()
    if "tool_count" in state:
        print(f"Discovered MCP tools: {state['tool_count']}")
    return report.summary()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run live MCP + Commerce API integration smoke test"
    )
    parser.add_argument(
        "--commerce-url",
        default="http://127.0.0.1:8000",
        help="Commerce API base URL (default http://127.0.0.1:8000)",
    )
    parser.add_argument(
        "--mcp-url",
        default="http://127.0.0.1:8001",
        help="MCP server base URL (default http://127.0.0.1:8001)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=15.0,
        help="Bounded per-request timeout in seconds (default 15)",
    )
    parser.add_argument(
        "--focused-cart",
        action="store_true",
        help="Run only the focused production cart test with direct API comparison",
    )
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if args.focused_cart:
        return asyncio.run(run_focused_cart(args))
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
