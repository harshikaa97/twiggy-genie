import asyncio
import copy
import inspect
import json
from decimal import Decimal, InvalidOperation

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
]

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
