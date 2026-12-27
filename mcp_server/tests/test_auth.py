import pytest
from conftest import (
    TOKEN_ALICE,
    TOKEN_EXPIRED,
    TOKEN_INVALID,
)
from starlette.testclient import TestClient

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


def post_mcp(client, authorization=None):
    headers = dict(MCP_HEADERS)
    if authorization is not None:
        headers["Authorization"] = authorization
    return client.post("/mcp", json=INITIALIZE, headers=headers)


def test_missing_authorization_header(app_factory, commerce_api):
    app = app_factory()
    with TestClient(app, base_url=BASE_URL) as client:
        response = post_mcp(client)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "authentication_required"
    assert commerce_api.requests == []


@pytest.mark.parametrize(
    "header",
    [
        "",
        "Basic abc",
        "Bearer",
        "Bearer ",
        "Bearer    ",
        "Bearer a b",
        "Token abc",
        "Bearer bad\x01token",
    ],
)
def test_malformed_bearer_header(app_factory, commerce_api, header):
    app = app_factory()
    with TestClient(app, base_url=BASE_URL) as client:
        response = post_mcp(client, header)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == 'Bearer error="invalid_token"'
    assert response.json()["error"]["code"] == "invalid_token"
    assert commerce_api.requests == []


def test_empty_bearer_token_is_rejected(app_factory, commerce_api):
    app = app_factory()
    with TestClient(app, base_url=BASE_URL) as client:
        response = post_mcp(client, "Bearer   ")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_token"
    assert commerce_api.requests == []


def test_invalid_token_is_rejected_without_echo(app_factory, commerce_api):
    app = app_factory()
    with TestClient(app, base_url=BASE_URL) as client:
        response = post_mcp(client, f"Bearer {TOKEN_INVALID}")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == 'Bearer error="invalid_token"'
    assert response.json()["error"]["code"] == "invalid_token"
    assert TOKEN_INVALID not in response.text
    assert "Bearer" not in response.text
    assert len(commerce_api.requests) == 1
    forwarded = commerce_api.requests[0]
    assert forwarded.url.path == "/api/auth/me"
    assert forwarded.headers["authorization"] == f"Bearer {TOKEN_INVALID}"


def test_expired_token_is_rejected_by_upstream(app_factory, commerce_api):
    app = app_factory()
    with TestClient(app, base_url=BASE_URL) as client:
        response = post_mcp(client, f"Bearer {TOKEN_EXPIRED}")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_token"
    assert len(commerce_api.requests) == 1
    assert commerce_api.requests[0].headers["authorization"] == f"Bearer {TOKEN_EXPIRED}"


def test_valid_token_initializes_mcp(app_factory, commerce_api):
    app = app_factory()
    with TestClient(app, base_url=BASE_URL) as client:
        response = post_mcp(client, f"Bearer {TOKEN_ALICE}")

    assert response.status_code == 200
    assert "Twiggy Genie MCP" in response.text
    assert len(commerce_api.requests) == 1
    assert commerce_api.requests[0].headers["authorization"] == f"Bearer {TOKEN_ALICE}"


def test_health_is_public_without_authentication(app_factory, commerce_api):
    app = app_factory()
    with TestClient(app, base_url=BASE_URL) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert commerce_api.requests == []


def test_authentication_is_required_on_each_request(app_factory, commerce_api):
    app = app_factory()
    with TestClient(app, base_url=BASE_URL) as client:
        assert post_mcp(client, f"Bearer {TOKEN_ALICE}").status_code == 200
        assert post_mcp(client).status_code == 401
        assert post_mcp(client, f"Bearer {TOKEN_ALICE}").status_code == 200

    assert len(commerce_api.requests) == 2
    assert all(
        request.headers["authorization"] == f"Bearer {TOKEN_ALICE}"
        for request in commerce_api.requests
    )


def test_tokens_are_not_logged(app_factory, commerce_api, caplog):
    app = app_factory()
    with caplog.at_level("DEBUG"):
        with TestClient(app, base_url=BASE_URL) as client:
            assert post_mcp(client, f"Bearer {TOKEN_ALICE}").status_code == 200
            assert post_mcp(client, f"Bearer {TOKEN_INVALID}").status_code == 401

    assert TOKEN_ALICE not in caplog.text
    assert TOKEN_INVALID not in caplog.text
    assert "Authorization" not in caplog.text


def test_auth_service_unavailable_returns_503():
    import httpx

    from app.core.config import Settings
    from app.main import create_app

    def unavailable(request):
        raise httpx.ConnectError("connection refused", request=request)

    app = create_app(
        Settings(_env_file=None, app_env="test"),
        commerce_transport=httpx.MockTransport(unavailable),
    )
    with TestClient(app, base_url=BASE_URL) as client:
        response = post_mcp(client, f"Bearer {TOKEN_ALICE}")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "authentication_unavailable"


def test_auth_service_timeout_returns_504():
    import httpx

    from app.core.config import Settings
    from app.main import create_app

    def timeout(request):
        raise httpx.ReadTimeout("timed out", request=request)

    app = create_app(
        Settings(_env_file=None, app_env="test"),
        commerce_transport=httpx.MockTransport(timeout),
    )
    with TestClient(app, base_url=BASE_URL) as client:
        response = post_mcp(client, f"Bearer {TOKEN_ALICE}")

    assert response.status_code == 504
    assert response.json()["error"]["code"] == "authentication_timeout"


def test_unexpected_auth_identity_payload_returns_502():
    import httpx

    from app.core.config import Settings
    from app.main import create_app

    def bad_identity(request):
        return httpx.Response(200, json={"email": "missing-id@example.com"})

    app = create_app(
        Settings(_env_file=None, app_env="test"),
        commerce_transport=httpx.MockTransport(bad_identity),
    )
    with TestClient(app, base_url=BASE_URL) as client:
        response = post_mcp(client, f"Bearer {TOKEN_ALICE}")

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "authentication_error"
