import asyncio
import copy
import inspect
import json
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from uuid import uuid4

import httpx
import pytest

from app.core.config import Settings
from app.main import create_app

ALICE_ID = "11111111-1111-1111-1111-111111111111"
BOB_ID = "22222222-2222-2222-2222-222222222222"
TOKEN_ALICE = "alice-token"
TOKEN_BOB = "bob-token"
TOKEN_EXPIRED = "expired-token"
TOKEN_INVALID = "invalid-token"

USER_IDS = {TOKEN_ALICE: ALICE_ID, TOKEN_BOB: BOB_ID}

CONFIG_ENV_VARS = [
    "APP_ENV",
    "LOG_LEVEL",
    "MCP_HOST",
    "MCP_PORT",
    "COMMERCE_API_BASE_URL",
    "COMMERCE_API_TIMEOUT_SECONDS",
    "ORDER_PLACEMENT_ENABLED",
]

DISHES = {
    "D0001": {"name": "Mysore Masala Dosa", "price": "180.00", "restaurant_id": "R001"},
    "D0002": {"name": "Filter Coffee", "price": "60.00", "restaurant_id": "R001"},
    "D0003": {"name": "Paneer Roll", "price": "120.00", "restaurant_id": "R002"},
}
ORDER_PATH = re.compile(r"^/api/orders/([0-9a-fA-F-]{36})$")
TRACKING_PATH = re.compile(r"^/api/orders/([0-9a-fA-F-]{36})/tracking$")
CART_ITEM_PATH = re.compile(r"^/api/cart/items/([0-9a-fA-F-]{36})$")

DIETS = {"veg", "jain", "eggetarian", "nonveg"}
CITIES = {"Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"}
ALLERGENS = {"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"}
CLEARABLE_PROFILE_FIELDS = {"address", "latitude", "longitude"}
PROFILE_FIELDS = {
    "name",
    "city",
    "diet",
    "allergens",
    "default_budget",
    "address",
    "latitude",
    "longitude",
}


def default_profiles():
    return {
        TOKEN_ALICE: {
            "name": "Alice",
            "city": "Pune",
            "diet": "veg",
            "allergens": ["peanut"],
            "default_budget": "500.00",
            "address": None,
            "latitude": 18.5204,
            "longitude": 73.8567,
        },
        TOKEN_BOB: {
            "name": "Bob",
            "city": "Delhi",
            "diet": "nonveg",
            "allergens": [],
            "default_budget": "650.00",
            "address": None,
            "latitude": 28.6139,
            "longitude": 77.209,
        },
    }


def _profile_error():
    return httpx.Response(422, json={"error": {"code": "invalid_request"}})


class FakeCommerceAPI:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.delay_seconds: float = 0.0
        self.profiles = default_profiles()
        self.handlers: dict[tuple[str, str], object] = {}
        self.carts: dict[str, dict] = {}
        self.previews: dict[str, dict] = {}
        self.confirmations: dict[str, dict] = {}
        self.orders: dict[str, list[dict]] = {}

    def set_json(self, method: str, path: str, body: object, status: int = 200) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(status, json=body)

        self.handlers[(method, path)] = handler

    def set_handler(self, method: str, path: str, handler) -> None:
        self.handlers[(method, path)] = handler

    def token_requests(self, method: str, path: str) -> list[httpx.Request]:
        return [
            request
            for request in self.requests
            if request.method == method and request.url.path == path
        ]

    def seed_order(
        self,
        token: str,
        *,
        order_id: str | None = None,
        status: str = "PLACED",
        total: str = "360.00",
        restaurant_id: str = "R001",
        placed_at: datetime | None = None,
    ) -> dict:
        now = placed_at or datetime.now(UTC)
        order = {
            "order_id": order_id or str(uuid4()),
            "restaurant_id": restaurant_id,
            "status": status,
            "total": total,
            "currency": "INR",
            "items": [
                {
                    "dish_id": "D0001",
                    "dish_name_snapshot": "Mysore Masala Dosa",
                    "unit_price_snapshot": "180.00",
                    "quantity": 2,
                    "line_total": total,
                }
            ],
            "created_at": now.isoformat(),
            "_placed_at": now,
        }
        self.orders.setdefault(token, []).append(order)
        return {key: value for key, value in order.items() if not key.startswith("_")}

    def _profile_response(self, token: str) -> httpx.Response:
        profile = self.profiles.get(token)
        if profile is None:
            return httpx.Response(401, json={"error": {"code": "invalid_credentials"}})
        return httpx.Response(200, json=copy.deepcopy(profile))

    def _update_profile(self, token: str, request: httpx.Request) -> httpx.Response:
        profile = self.profiles.get(token)
        if profile is None:
            return httpx.Response(401, json={"error": {"code": "invalid_credentials"}})
        try:
            body = json.loads(request.content or b"{}")
        except ValueError:
            return _profile_error()
        if not isinstance(body, dict) or not set(body) <= PROFILE_FIELDS:
            return _profile_error()
        for key in PROFILE_FIELDS - CLEARABLE_PROFILE_FIELDS:
            if key in body and body[key] is None:
                return _profile_error()
        if "name" in body and (
            not isinstance(body["name"], str)
            or not body["name"].strip()
            or len(body["name"].strip()) > 120
        ):
            return _profile_error()
        if "city" in body and body["city"] not in CITIES:
            return _profile_error()
        if "diet" in body and body["diet"] not in DIETS:
            return _profile_error()
        if "allergens" in body:
            allergens = body["allergens"]
            if not isinstance(allergens, list) or any(
                not isinstance(item, str) or item not in ALLERGENS for item in allergens
            ):
                return _profile_error()
        if "default_budget" in body:
            try:
                budget = Decimal(str(body["default_budget"]))
            except (InvalidOperation, ValueError):
                return _profile_error()
            if (
                not budget.is_finite()
                or budget < 0
                or budget > Decimal("9999999999.99")
                or budget.as_tuple().exponent < -2
            ):
                return _profile_error()
            body["default_budget"] = format(budget.quantize(Decimal("0.01")), "f")
        if (
            "address" in body
            and body["address"] is not None
            and (
                not isinstance(body["address"], str)
                or not body["address"].strip()
                or len(body["address"].strip()) > 500
            )
        ):
            return _profile_error()
        if ("latitude" in body) != ("longitude" in body):
            return _profile_error()
        if "latitude" in body:
            latitude, longitude = body["latitude"], body["longitude"]
            if (latitude is None) != (longitude is None):
                return _profile_error()
            if latitude is not None and (
                not isinstance(latitude, (int, float))
                or not (-90 <= latitude <= 90)
                or not isinstance(longitude, (int, float))
                or not (-180 <= longitude <= 180)
            ):
                return _profile_error()
        changes = dict(body)
        if "latitude" not in changes and any(
            key in changes and changes[key] != profile[key] for key in ("city", "address")
        ):
            changes.update(latitude=None, longitude=None)
        if "allergens" in changes:
            changes["allergens"] = list(dict.fromkeys(changes["allergens"]))
        profile.update(changes)
        return httpx.Response(200, json=copy.deepcopy(profile))

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.delay_seconds:
            await asyncio.sleep(self.delay_seconds)
        header = request.headers.get("authorization", "")
        token = header[7:] if header.startswith("Bearer ") else ""
        path = request.url.path
        if request.method == "GET" and path == "/api/auth/me":
            user_id = USER_IDS.get(token)
            if user_id is None:
                return httpx.Response(401, json={"error": {"code": "invalid_credentials"}})
            return httpx.Response(200, json={"id": user_id, "email": f"{token}@example.com"})
        if token not in USER_IDS:
            return httpx.Response(401, json={"error": {"code": "invalid_credentials"}})
        handler = self.handlers.get((request.method, path))
        if handler is not None:
            result = handler(request)
            if inspect.isawaitable(result):
                result = await result
            return result
        if request.method == "GET" and path == "/api/profile":
            return self._profile_response(token)
        if request.method == "PATCH" and path == "/api/profile":
            return self._update_profile(token, request)
        if path == "/api/cart" or path.startswith("/api/cart/") or path.startswith("/api/orders"):
            return self._commerce(token, request)
        return httpx.Response(404, json={"error": {"code": "resource_not_found"}})

    def _error(self, status: int, code: str, message: str | None = None) -> httpx.Response:
        error = {"code": code}
        if message:
            error["message"] = message
        return httpx.Response(status, json={"error": error})

    def _active_cart(self, token: str) -> dict:
        cart = self.carts.get(token)
        if cart is None:
            cart = {
                "cart_id": str(uuid4()),
                "restaurant_id": None,
                "version": 1,
                "items": [],
                "hard_budget": None,
            }
            self.carts[token] = cart
        return cart

    def _cart_body(self, token: str) -> dict:
        cart = self.carts.get(token)
        if cart is None:
            return {
                "cart_id": None,
                "restaurant_id": None,
                "version": 1,
                "items": [],
                "subtotal": "0.00",
                "total": "0.00",
                "hard_budget": None,
                "warnings": [],
            }
        items = []
        subtotal = Decimal("0")
        for item in cart["items"]:
            line_total = Decimal(item["unit_price"]) * item["quantity"]
            subtotal += line_total
            items.append(
                {
                    "item_id": item["item_id"],
                    "dish_id": item["dish_id"],
                    "name": item["name"],
                    "quantity": item["quantity"],
                    "unit_price": item["unit_price"],
                    "line_total": format(line_total, ".2f"),
                }
            )
        return {
            "cart_id": cart["cart_id"],
            "restaurant_id": cart["restaurant_id"],
            "version": cart["version"],
            "items": items,
            "subtotal": format(subtotal, ".2f"),
            "total": format(subtotal, ".2f"),
            "hard_budget": cart["hard_budget"],
            "warnings": [],
        }

    def _cart_total(self, cart: dict) -> Decimal:
        return sum(
            (Decimal(item["unit_price"]) * item["quantity"] for item in cart["items"]),
            Decimal("0"),
        )

    def _commerce(self, token: str, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path
        try:
            body = json.loads(request.content or b"{}")
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}

        if method == "GET" and path == "/api/cart":
            self._active_cart(token)
            return httpx.Response(200, json=self._cart_body(token))

        if method == "POST" and path == "/api/cart/items":
            dish_id = body.get("dish_id")
            dish = DISHES.get(dish_id)
            if dish is None:
                return self._error(404, "dish_not_found")
            cart = self._active_cart(token)
            if cart["restaurant_id"] is not None and cart["restaurant_id"] != dish["restaurant_id"]:
                return self._error(
                    409,
                    "MIXED_RESTAURANT_CART",
                    "Cart already contains items from another restaurant.",
                )
            cart["restaurant_id"] = dish["restaurant_id"]
            existing = next((i for i in cart["items"] if i["dish_id"] == dish_id), None)
            if existing is not None:
                existing["quantity"] = body.get("quantity", existing["quantity"])
            else:
                cart["items"].append(
                    {
                        "item_id": str(uuid4()),
                        "dish_id": dish_id,
                        "name": dish["name"],
                        "quantity": body.get("quantity", 1),
                        "unit_price": dish["price"],
                    }
                )
            cart["version"] += 1
            return httpx.Response(201, json=self._cart_body(token))

        item_match = CART_ITEM_PATH.fullmatch(path)
        if item_match and method in {"PATCH", "DELETE"}:
            cart = self.carts.get(token)
            if cart is None:
                return self._error(404, "CART_NOT_FOUND")
            item = next((i for i in cart["items"] if i["item_id"] == item_match.group(1)), None)
            if item is None:
                return self._error(404, "cart_item_not_found")
            if method == "PATCH":
                item["quantity"] = body.get("quantity", item["quantity"])
            else:
                cart["items"].remove(item)
                if not cart["items"]:
                    cart["restaurant_id"] = None
            cart["version"] += 1
            return httpx.Response(200, json=self._cart_body(token))

        if method == "DELETE" and path == "/api/cart":
            cart = self._active_cart(token)
            cart["items"] = []
            cart["restaurant_id"] = None
            cart["version"] += 1
            return httpx.Response(200, json=self._cart_body(token))

        if method == "PUT" and path == "/api/cart/budget":
            cart = self._active_cart(token)
            raw_budget = body.get("hard_budget")
            cart["hard_budget"] = (
                None if raw_budget is None else format(Decimal(str(raw_budget)), ".2f")
            )
            cart["version"] += 1
            return httpx.Response(200, json=self._cart_body(token))

        if method == "POST" and path == "/api/orders/preview":
            cart = self.carts.get(token)
            if cart is None or not cart["items"]:
                return self._error(409, "CART_EMPTY", "Cart is empty.")
            total = self._cart_total(cart)
            preview_id = str(uuid4())
            required = ["ordinary", "high_value"] if total > Decimal("2000.00") else ["ordinary"]
            items = [
                {
                    "dish_id": item["dish_id"],
                    "name": item["name"],
                    "quantity": item["quantity"],
                    "unit_price": item["unit_price"],
                    "line_total": format(Decimal(item["unit_price"]) * item["quantity"], ".2f"),
                }
                for item in cart["items"]
            ]
            expires_at = datetime.now(UTC) + timedelta(minutes=5)
            preview = {
                "preview_id": preview_id,
                "token": token,
                "cart_id": cart["cart_id"],
                "cart_version": cart["version"],
                "items": items,
                "subtotal": format(total, ".2f"),
                "total": format(total, ".2f"),
                "required": required,
                "confirmed": set(),
                "expires_at": expires_at,
                "expired": False,
            }
            self.previews[preview_id] = preview
            return httpx.Response(
                200,
                json={
                    "preview_id": preview_id,
                    "cart_id": cart["cart_id"],
                    "cart_version": cart["version"],
                    "items": items,
                    "subtotal": format(total, ".2f"),
                    "total": format(total, ".2f"),
                    "currency": "INR",
                    "estimated_delivery_minutes": 35,
                    "required_confirmation_stages": required,
                    "expires_at": expires_at.isoformat(),
                    "warnings": [],
                },
            )

        if method == "POST" and path == "/api/orders/confirm":
            if body.get("confirmed") is not True:
                return self._error(409, "confirmation_not_confirmed", "confirmed must be true.")
            stage = body.get("stage")
            if stage not in ("ordinary", "high_value"):
                return self._error(422, "invalid_stage", "stage must be ordinary or high_value.")
            preview = self.previews.get(body.get("preview_id"))
            if preview is None or preview["token"] != token:
                return self._error(404, "preview_not_found")
            if preview["expired"]:
                return self._error(409, "CONFIRMATION_EXPIRED", "Preview expired.")
            cart = self.carts.get(token)
            if cart is None or cart["cart_id"] != preview["cart_id"]:
                return self._error(409, "CART_NOT_FOUND", "Cart not found.")
            if cart["version"] != preview["cart_version"]:
                return self._error(409, "CONFIRMATION_STALE", "Cart version changed.")
            if stage not in preview["required"]:
                return self._error(409, "invalid_stage", f"Stage {stage} not required.")
            if stage == "high_value" and "ordinary" not in preview["confirmed"]:
                return self._error(
                    409, "CONFIRMATION_REQUIRED", "Ordinary confirmation required first."
                )
            if stage == "ordinary" and "high_value" in preview["required"]:
                preview["confirmed"].add("ordinary")
                expires_at = datetime.now(UTC) + timedelta(minutes=5)
                return httpx.Response(
                    200,
                    json={
                        "status": "confirmed",
                        "confirmation_token": None,
                        "next_stage": "high_value",
                        "expires_at": expires_at.isoformat(),
                    },
                )
            conf = next(
                (
                    value
                    for value in self.confirmations.values()
                    if value["token"] == token
                    and value["preview_id"] == preview["preview_id"]
                    and value["stage"] == stage
                    and not value["consumed"]
                ),
                None,
            )
            if conf is None:
                conf_id = str(uuid4())
                expires_at = datetime.now(UTC) + timedelta(minutes=5)
                conf = {
                    "token": token,
                    "preview_id": preview["preview_id"],
                    "stage": stage,
                    "cart_id": cart["cart_id"],
                    "cart_version": cart["version"],
                    "total": preview["total"],
                    "consumed": False,
                    "expired": False,
                    "expires_at": expires_at,
                }
                self.confirmations[conf_id] = conf
            preview["confirmed"].add(stage)
            return httpx.Response(
                200,
                json={
                    "status": "confirmed",
                    "confirmation_token": conf_id,
                    "next_stage": None,
                    "expires_at": conf["expires_at"].isoformat(),
                },
            )

        if method == "POST" and path == "/api/orders":
            conf_id = body.get("confirmation_token")
            conf = self.confirmations.get(conf_id)
            if conf is None or conf["token"] != token:
                return self._error(409, "CONFIRMATION_NOT_FOUND", "Confirmation not found.")
            if conf["consumed"]:
                return self._error(409, "CONFIRMATION_ALREADY_USED", "Confirmation already used.")
            if conf["expired"]:
                return self._error(409, "CONFIRMATION_EXPIRED", "Confirmation expired.")
            cart = self.carts.get(token)
            if cart is None or cart["cart_id"] != conf["cart_id"]:
                return self._error(409, "CART_NOT_FOUND", "Cart not found.")
            if cart["version"] != conf["cart_version"]:
                return self._error(409, "CONFIRMATION_STALE", "Cart version changed.")
            total = self._cart_total(cart)
            if format(total, ".2f") != conf["total"]:
                return self._error(409, "CONFIRMATION_TOTAL_MISMATCH", "Cart total changed.")
            if total > Decimal("2000.00") and conf["stage"] != "high_value":
                return self._error(
                    409,
                    "ADDITIONAL_CONFIRMATION_REQUIRED",
                    "High-value confirmation required.",
                )
            if cart["hard_budget"] is not None and total > Decimal(cart["hard_budget"]):
                return self._error(422, "BUDGET_EXCEEDED", "Cart total exceeds hard budget.")
            conf["consumed"] = True
            now = datetime.now(UTC)
            order = {
                "order_id": str(uuid4()),
                "restaurant_id": cart["restaurant_id"],
                "status": "PLACED",
                "total": format(total, ".2f"),
                "currency": "INR",
                "items": [
                    {
                        "dish_id": item["dish_id"],
                        "dish_name_snapshot": item["name"],
                        "unit_price_snapshot": item["unit_price"],
                        "quantity": item["quantity"],
                        "line_total": format(Decimal(item["unit_price"]) * item["quantity"], ".2f"),
                    }
                    for item in cart["items"]
                ],
                "created_at": now.isoformat(),
                "_placed_at": now,
            }
            self.orders.setdefault(token, []).append(order)
            self.carts[token] = {
                "cart_id": str(uuid4()),
                "restaurant_id": None,
                "version": 1,
                "items": [],
                "hard_budget": None,
            }
            public = {key: value for key, value in order.items() if not key.startswith("_")}
            return httpx.Response(201, json=public)

        if method == "GET" and path == "/api/orders":
            orders = list(self.orders.get(token, []))
            orders.sort(key=lambda value: value["_placed_at"], reverse=True)
            page = int(request.url.params.get("page", "1"))
            page_size = int(request.url.params.get("page_size", "20"))
            start = (page - 1) * page_size
            items = [
                {
                    "order_id": order["order_id"],
                    "restaurant_id": order["restaurant_id"],
                    "status": order["status"],
                    "total": order["total"],
                    "currency": order["currency"],
                    "created_at": order["created_at"],
                }
                for order in orders[start : start + page_size]
            ]
            return httpx.Response(
                200,
                json={"items": items, "total": len(orders), "page": page, "page_size": page_size},
            )

        tracking_match = TRACKING_PATH.fullmatch(path)
        order_match = ORDER_PATH.fullmatch(path)
        if method == "GET" and (tracking_match or order_match):
            order_id = (tracking_match or order_match).group(1)
            order = next(
                (value for value in self.orders.get(token, []) if value["order_id"] == order_id),
                None,
            )
            if order is None:
                return self._error(404, "order_not_found")
            if order_match:
                public = {key: value for key, value in order.items() if not key.startswith("_")}
                return httpx.Response(200, json=public)
            placed_at = order["_placed_at"]
            return httpx.Response(
                200,
                json={
                    "order_id": order_id,
                    "status": "PLACED",
                    "current_status": "PLACED",
                    "placed_at": placed_at.isoformat(),
                    "estimated_delivery_at": None,
                    "estimated_delivery_minutes": 35,
                    "status_timeline": [
                        {
                            "status": "PLACED",
                            "timestamp": placed_at.isoformat(),
                            "at": placed_at.isoformat(),
                            "completed": True,
                        }
                    ],
                    "completed_stages": ["PLACED"],
                    "remaining_stages": [
                        "ACCEPTED",
                        "PREPARING",
                        "OUT_FOR_DELIVERY",
                        "DELIVERED",
                    ],
                    "is_terminal": False,
                    "simulated": True,
                    "restaurant_id": order["restaurant_id"],
                    "total": order["total"],
                    "currency": "INR",
                    "delivery_address": None,
                },
            )

        return httpx.Response(404, json={"error": {"code": "resource_not_found"}})


@pytest.fixture(autouse=True)
def clean_config_env(monkeypatch):
    for name in CONFIG_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def commerce_api():
    return FakeCommerceAPI()


@pytest.fixture
def app_factory(commerce_api):
    def factory(**overrides):
        settings = Settings(_env_file=None, app_env="test", **overrides)
        return create_app(settings, commerce_transport=httpx.MockTransport(commerce_api.handle))

    return factory
