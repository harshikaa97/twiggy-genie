import asyncio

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


class FakeCommerceAPI:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.delay_seconds: float = 0.0

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.delay_seconds:
            await asyncio.sleep(self.delay_seconds)
        if request.method == "GET" and request.url.path == "/api/auth/me":
            header = request.headers.get("authorization", "")
            token = header[7:] if header.startswith("Bearer ") else ""
            user_id = USER_IDS.get(token)
            if user_id is None:
                return httpx.Response(401, json={"error": {"code": "invalid_credentials"}})
            return httpx.Response(200, json={"id": user_id, "email": f"{token}@example.com"})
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
