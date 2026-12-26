import json

import httpx
import pytest
from conftest import TOKEN_ALICE, TOKEN_BOB
from mcp_helpers import call_tools, run_concurrent

RESTAURANT_DETAILS = {
    "id": "R001",
    "name": "Chaat Hub 1",
    "cuisine": "South Indian",
    "city": "Bengaluru",
    "rating": 4.7,
    "is_open": True,
    "open_hours": "10:00-23:00",
    "price_band": 2,
    "minimum_delivery_estimate": None,
}
DISH_DETAILS = {
    "id": "D0001",
    "restaurant_id": "R001",
    "name": "Mysore Masala Dosa",
    "veg_type": "veg",
    "jain_friendly": False,
    "spice_level": 4,
    "price": "343.00",
    "rating": 4.1,
    "prep_minutes": 10,
    "allergens": ["dairy"],
    "delivery_estimate": None,
}
EMPTY_PAGE = {"items": [], "total": 0, "page": 1, "page_size": 20}


def test_every_tool_forwards_the_authenticated_users_token(app_factory, commerce_api):
    commerce_api.set_json("GET", "/api/restaurants", EMPTY_PAGE)
    commerce_api.set_json("GET", "/api/restaurants/R001", RESTAURANT_DETAILS)
    commerce_api.set_json("GET", "/api/restaurants/R001/menu", EMPTY_PAGE)
    commerce_api.set_json("GET", "/api/dishes/D0001", DISH_DETAILS)
    app = app_factory()
    results = call_tools(
        app,
        TOKEN_ALICE,
        ("get_profile", {}),
        ("search_restaurants", {}),
        ("get_restaurant", {"restaurant_id": "R001"}),
        ("get_restaurant_menu", {"restaurant_id": "R001"}),
        ("get_dish", {"dish_id": "D0001"}),
        ("update_profile", {"name": "Alice Updated"}),
    )
    assert all(result.is_error is False for result in results)
    data_requests = [
        request for request in commerce_api.requests if request.url.path != "/api/auth/me"
    ]
    assert [(r.method, r.url.path) for r in data_requests] == [
        ("GET", "/api/profile"),
        ("GET", "/api/restaurants"),
        ("GET", "/api/restaurants/R001"),
        ("GET", "/api/restaurants/R001/menu"),
        ("GET", "/api/dishes/D0001"),
        ("PATCH", "/api/profile"),
    ]
    assert all(r.headers["authorization"] == f"Bearer {TOKEN_ALICE}" for r in data_requests)


def test_tool_responses_never_include_authentication_or_private_identity(app_factory, commerce_api):
    commerce_api.set_json("GET", "/api/restaurants", EMPTY_PAGE)
    commerce_api.set_json("GET", "/api/dishes/D0001", DISH_DETAILS)
    app = app_factory()
    results = call_tools(
        app,
        TOKEN_ALICE,
        ("get_profile", {}),
        ("search_restaurants", {}),
        ("get_dish", {"dish_id": "D0001"}),
        ("update_profile", {"name": "Alice Updated"}),
        ("update_profile", {"allergens": []}),
    )
    for result in results:
        serialized = result.model_dump_json()
        assert TOKEN_ALICE not in serialized
        assert "alice@example.com" not in serialized
        assert "11111111-1111-1111-1111-111111111111" not in serialized
        assert "password" not in serialized
        assert "access_token" not in serialized


def test_concurrent_discovery_and_profile_calls_stay_per_user(app_factory, commerce_api):
    commerce_api.delay_seconds = 0.02
    commerce_api.set_json("GET", "/api/restaurants", EMPTY_PAGE)
    commerce_api.set_json("GET", "/api/dishes/D0001", DISH_DETAILS)
    app = app_factory()
    alice_profile, bob_profile, alice_search, bob_dish = run_concurrent(
        app,
        [
            (TOKEN_ALICE, "get_profile", {}),
            (TOKEN_BOB, "get_profile", {}),
            (TOKEN_ALICE, "search_restaurants", {}),
            (TOKEN_BOB, "get_dish", {"dish_id": "D0001"}),
        ],
    )
    assert alice_profile.structured_content["name"] == "Alice"
    assert alice_profile.structured_content["city"] == "Pune"
    assert bob_profile.structured_content["name"] == "Bob"
    assert bob_profile.structured_content["city"] == "Delhi"
    assert alice_search.structured_content == EMPTY_PAGE
    assert bob_dish.structured_content == DISH_DETAILS
    data_requests = [
        request for request in commerce_api.requests if request.url.path != "/api/auth/me"
    ]
    assert len(data_requests) == 4
    profile_requests = [r for r in data_requests if r.url.path == "/api/profile"]
    assert {r.headers["authorization"] for r in profile_requests} == {
        f"Bearer {TOKEN_ALICE}",
        f"Bearer {TOKEN_BOB}",
    }
    search_requests = [r for r in data_requests if r.url.path == "/api/restaurants"]
    assert search_requests[0].headers["authorization"] == f"Bearer {TOKEN_ALICE}"
    dish_requests = [r for r in data_requests if r.url.path == "/api/dishes/D0001"]
    assert dish_requests[0].headers["authorization"] == f"Bearer {TOKEN_BOB}"
    for result in (alice_profile, bob_profile, alice_search, bob_dish):
        serialized = result.model_dump_json()
        assert TOKEN_ALICE not in serialized
        assert TOKEN_BOB not in serialized


@pytest.mark.parametrize(
    ("tool_name", "arguments", "method", "path"),
    [
        ("get_profile", {}, "GET", "/api/profile"),
        ("update_profile", {"name": "Alice"}, "PATCH", "/api/profile"),
        ("search_restaurants", {}, "GET", "/api/restaurants"),
        ("get_restaurant", {"restaurant_id": "R001"}, "GET", "/api/restaurants/R001"),
        (
            "get_restaurant_menu",
            {"restaurant_id": "R001"},
            "GET",
            "/api/restaurants/R001/menu",
        ),
        ("get_dish", {"dish_id": "D0001"}, "GET", "/api/dishes/D0001"),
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
def test_tools_return_structured_errors_for_timeouts_and_unavailable_api(
    app_factory, commerce_api, tool_name, arguments, method, path, exception_factory, expected_code
):
    def handler(request: httpx.Request) -> httpx.Response:
        raise exception_factory(request)

    commerce_api.set_handler(method, path, handler)
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, (tool_name, arguments))
    assert result.is_error is True
    assert result.structured_content["error"]["code"] == expected_code
    assert result.content[0].text
    serialized = result.model_dump_json()
    assert "Traceback" not in serialized
    assert TOKEN_ALICE not in serialized
    assert "httpx" not in serialized
    assert "ReadTimeout" not in serialized
    assert "ConnectError" not in serialized
    assert "connection refused" not in serialized.lower()


@pytest.mark.parametrize(
    ("status", "expected_code", "body"),
    [
        (500, "commerce_api_unavailable", {"error": {"code": "internal_error"}}),
        (502, "commerce_api_unavailable", {"error": {"code": "bad_gateway"}}),
        (429, "rate_limited", {"error": {"code": "rate_limited"}}),
        (403, "authorization_failed", {"error": {"code": "forbidden"}}),
        (409, "conflict", {"error": {"code": "conflict"}}),
    ],
)
def test_tools_return_structured_upstream_errors(
    app_factory, commerce_api, status, expected_code, body
):
    def handler(request: httpx.Request) -> httpx.Response:
        headers = {"Retry-After": "5"} if status == 429 else None
        return httpx.Response(status, json=body, headers=headers)

    commerce_api.set_handler("GET", "/api/restaurants", handler)
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("search_restaurants", {}))
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == expected_code
    if status >= 500:
        assert "backend_code" not in error
    else:
        assert error["backend_code"] == body["error"]["code"]
    assert error["upstream_status"] == status
    if status == 429:
        assert error["retry_after"] == 5.0
    serialized = result.model_dump_json()
    assert "Traceback" not in serialized
    assert TOKEN_ALICE not in serialized
    assert "secret" not in serialized.lower()


def test_diet_and_allergen_filters_cannot_be_bypassed_through_tool_arguments(
    app_factory, commerce_api
):
    commerce_api.set_json("GET", "/api/restaurants/R001/menu", EMPTY_PAGE)
    app = app_factory()
    result = call_tools(
        app,
        TOKEN_ALICE,
        (
            "get_restaurant_menu",
            {
                "restaurant_id": "R001",
                "diet": "nonveg",
                "jain_friendly": False,
                "excluded_allergens": [],
                "page_size": 5,
            },
        ),
    )
    assert result.is_error is False
    request = commerce_api.token_requests("GET", "/api/restaurants/R001/menu")[0]
    assert request.url.params["diet"] == "nonveg"
    assert "jain_friendly" not in request.url.params
    assert "excluded_allergens" not in request.url.params
    assert request.headers["authorization"] == f"Bearer {TOKEN_ALICE}"
    assert result.structured_content == EMPTY_PAGE
    payload = json.loads(request.content or b"{}")
    assert payload == {}
