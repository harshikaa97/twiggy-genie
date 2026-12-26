import httpx
import pytest
from conftest import TOKEN_ALICE
from mcp_helpers import call_tools

RESTAURANT = {
    "id": "R001",
    "name": "Chaat Hub 1",
    "cuisine": "South Indian",
    "city": "Bengaluru",
    "rating": 4.7,
    "is_open": True,
    "minimum_delivery_estimate": {
        "straight_line_km": 1.2,
        "road_distance_km": 1.56,
        "prep_minutes": 10,
        "travel_minutes": 4,
        "total_minutes": 14,
    },
}
RESTAURANT_DETAILS = {
    **RESTAURANT,
    "open_hours": "10:00-23:00",
    "price_band": 2,
}
DISH = {
    "id": "D0001",
    "restaurant_id": "R001",
    "name": "Mysore Masala Dosa",
    "veg_type": "veg",
    "jain_friendly": False,
    "price": "343.00",
    "rating": 4.1,
    "prep_minutes": 10,
    "allergens": ["dairy"],
    "delivery_estimate": {
        "straight_line_km": 1.2,
        "road_distance_km": 1.56,
        "prep_minutes": 10,
        "travel_minutes": 4,
        "total_minutes": 14,
    },
}
DISH_DETAILS = {**DISH, "spice_level": 4}
EMPTY_PAGE = {"items": [], "total": 0, "page": 1, "page_size": 20}


def _requests_for(commerce_api, method: str, path: str) -> list[httpx.Request]:
    return commerce_api.token_requests(method, path)


def test_search_restaurants_without_optional_filters(app_factory, commerce_api):
    page = {"items": [RESTAURANT], "total": 1, "page": 1, "page_size": 20}
    commerce_api.set_json("GET", "/api/restaurants", page)
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("search_restaurants", {}))
    assert result.is_error is False
    assert result.structured_content == page
    requests = _requests_for(commerce_api, "GET", "/api/restaurants")
    assert len(requests) == 1
    request = requests[0]
    assert request.headers["authorization"] == f"Bearer {TOKEN_ALICE}"
    assert set(request.url.params.keys()) == {"sort", "page", "page_size"}
    assert request.url.params["sort"] == "rating"
    assert request.url.params["page"] == "1"
    assert request.url.params["page_size"] == "20"
    serialized = result.model_dump_json()
    assert TOKEN_ALICE not in serialized
    assert "11111111-1111-1111-1111-111111111111" not in serialized


def test_search_restaurants_forwards_all_supported_filters(app_factory, commerce_api):
    page = {"items": [RESTAURANT], "total": 21, "page": 2, "page_size": 10}
    commerce_api.set_json("GET", "/api/restaurants", page)
    app = app_factory()
    result = call_tools(
        app,
        TOKEN_ALICE,
        (
            "search_restaurants",
            {
                "q": "dosa",
                "cuisine": "South Indian",
                "min_restaurant_rating": 4.2,
                "min_dish_rating": 3.5,
                "max_price": 250.75,
                "max_prep_minutes": 20,
                "max_eta_minutes": 45,
                "max_distance_km": 7.5,
                "is_open": True,
                "diet": "jain",
                "jain_friendly": True,
                "excluded_allergens": ["soy", "dairy"],
                "sort": "eta",
                "page": 2,
                "page_size": 10,
            },
        ),
    )
    assert result.is_error is False
    assert result.structured_content == page
    request = _requests_for(commerce_api, "GET", "/api/restaurants")[0]
    params = request.url.params
    assert params["q"] == "dosa"
    assert params["cuisine"] == "South Indian"
    assert params["min_restaurant_rating"] == "4.2"
    assert params["min_dish_rating"] == "3.5"
    assert params["max_price"] == "250.75"
    assert params["max_prep_minutes"] == "20"
    assert params["max_eta_minutes"] == "45"
    assert params["max_distance_km"] == "7.5"
    assert params["is_open"] == "true"
    assert params["diet"] == "jain"
    assert params["jain_friendly"] == "true"
    assert params.get_list("excluded_allergens") == ["soy", "dairy"]
    assert params["sort"] == "eta"
    assert params["page"] == "2"
    assert params["page_size"] == "10"
    assert request.headers["authorization"] == f"Bearer {TOKEN_ALICE}"


def test_search_restaurants_preserves_unknown_eta_and_closed_state(app_factory, commerce_api):
    closed = {
        **RESTAURANT,
        "id": "R002",
        "is_open": False,
        "minimum_delivery_estimate": None,
    }
    page = {"items": [closed], "total": 1, "page": 1, "page_size": 20}
    commerce_api.set_json("GET", "/api/restaurants", page)
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("search_restaurants", {"is_open": False}))
    assert result.is_error is False
    assert result.structured_content == page
    assert result.structured_content["items"][0]["is_open"] is False
    assert result.structured_content["items"][0]["minimum_delivery_estimate"] is None
    request = _requests_for(commerce_api, "GET", "/api/restaurants")[0]
    assert request.url.params["is_open"] == "false"


def test_search_restaurants_empty_results_are_success(app_factory, commerce_api):
    commerce_api.set_json("GET", "/api/restaurants", EMPTY_PAGE)
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("search_restaurants", {"q": "nothing"}))
    assert result.is_error is False
    assert result.structured_content == EMPTY_PAGE
    assert result.structured_content["items"] == []
    assert result.structured_content["total"] == 0


def test_search_restaurants_pagination_metadata_and_bounds(app_factory, commerce_api):
    page = {"items": [], "total": 12, "page": 3, "page_size": 5}
    commerce_api.set_json("GET", "/api/restaurants", page)
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("search_restaurants", {"page": 3, "page_size": 5}))
    assert result.is_error is False
    assert result.structured_content == page
    request = _requests_for(commerce_api, "GET", "/api/restaurants")[0]
    assert request.url.params["page"] == "3"
    assert request.url.params["page_size"] == "5"


@pytest.mark.parametrize(
    "arguments",
    [{"page": 0}, {"page_size": 0}, {"page_size": 51}, {"sort": "invalid"}],
)
def test_search_restaurants_rejects_invalid_pagination_and_sort(
    app_factory, commerce_api, arguments
):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("search_restaurants", arguments))
    assert result.is_error is True
    assert _requests_for(commerce_api, "GET", "/api/restaurants") == []


def test_search_restaurants_passes_diet_narrowing_but_has_no_bypass(app_factory, commerce_api):
    commerce_api.set_json("GET", "/api/restaurants", EMPTY_PAGE)
    app = app_factory()
    result = call_tools(
        app,
        TOKEN_ALICE,
        (
            "search_restaurants",
            {"diet": "nonveg", "excluded_allergens": ["soy"]},
        ),
    )
    assert result.is_error is False
    request = _requests_for(commerce_api, "GET", "/api/restaurants")[0]
    assert request.url.params["diet"] == "nonveg"
    assert request.url.params.get_list("excluded_allergens") == ["soy"]
    assert "allergens" not in request.url.params
    assert "email" not in request.url.params
    assert "user_id" not in request.url.params


def test_get_restaurant_returns_details(app_factory, commerce_api):
    commerce_api.set_json("GET", "/api/restaurants/R001", RESTAURANT_DETAILS)
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_restaurant", {"restaurant_id": "R001"}))
    assert result.is_error is False
    assert result.structured_content == RESTAURANT_DETAILS
    requests = _requests_for(commerce_api, "GET", "/api/restaurants/R001")
    assert len(requests) == 1
    assert requests[0].headers["authorization"] == f"Bearer {TOKEN_ALICE}"
    assert "description" not in result.structured_content
    assert TOKEN_ALICE not in result.model_dump_json()


def test_get_restaurant_closed_restaurant_has_no_eta(app_factory, commerce_api):
    closed = {**RESTAURANT_DETAILS, "is_open": False, "minimum_delivery_estimate": None}
    commerce_api.set_json("GET", "/api/restaurants/R001", closed)
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_restaurant", {"restaurant_id": "R001"}))
    assert result.is_error is False
    assert result.structured_content["is_open"] is False
    assert result.structured_content["minimum_delivery_estimate"] is None


@pytest.mark.parametrize(
    "restaurant_id",
    ["R001/menu", "../R001", "R001?x=1", "R 001", "-R001", "R001%2Fmenu"],
)
def test_get_restaurant_rejects_invalid_identifier(app_factory, commerce_api, restaurant_id):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_restaurant", {"restaurant_id": restaurant_id}))
    assert result.is_error is True
    assert result.structured_content["error"]["code"] == "validation_failed"
    assert _requests_for(commerce_api, "GET", "/api/restaurants/R001") == []
    assert _requests_for(commerce_api, "GET", "/api/restaurants") == []


def test_get_restaurant_not_found_or_profile_incompatible(app_factory, commerce_api):
    commerce_api.set_json(
        "GET",
        "/api/restaurants/R404",
        {"error": {"code": "http_error", "status": 404}},
        status=404,
    )
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_restaurant", {"restaurant_id": "R404"}))
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == "resource_not_found"
    assert error["backend_code"] == "http_error"
    assert error["upstream_status"] == 404
    assert "Traceback" not in result.model_dump_json()
    assert TOKEN_ALICE not in result.model_dump_json()


def test_get_restaurant_menu_forwards_filters(app_factory, commerce_api):
    page = {"items": [DISH], "total": 25, "page": 2, "page_size": 10}
    commerce_api.set_json("GET", "/api/restaurants/R001/menu", page)
    app = app_factory()
    result = call_tools(
        app,
        TOKEN_ALICE,
        (
            "get_restaurant_menu",
            {
                "restaurant_id": "R001",
                "q": "dosa",
                "diet": "veg",
                "jain_friendly": True,
                "excluded_allergens": ["dairy", "soy"],
                "min_dish_rating": 3.5,
                "max_price": 300.5,
                "max_prep_minutes": 15,
                "max_eta_minutes": 30,
                "max_distance_km": 5.0,
                "sort": "price",
                "page": 2,
                "page_size": 10,
            },
        ),
    )
    assert result.is_error is False
    assert result.structured_content == page
    request = _requests_for(commerce_api, "GET", "/api/restaurants/R001/menu")[0]
    assert request.headers["authorization"] == f"Bearer {TOKEN_ALICE}"
    params = request.url.params
    assert params["q"] == "dosa"
    assert params["diet"] == "veg"
    assert params["jain_friendly"] == "true"
    assert params.get_list("excluded_allergens") == ["dairy", "soy"]
    assert params["min_dish_rating"] == "3.5"
    assert params["max_price"] == "300.5"
    assert params["max_prep_minutes"] == "15"
    assert params["max_eta_minutes"] == "30"
    assert params["max_distance_km"] == "5.0"
    assert params["sort"] == "price"
    assert params["page"] == "2"
    assert params["page_size"] == "10"


def test_get_restaurant_menu_default_query(app_factory, commerce_api):
    page = {"items": [DISH], "total": 1, "page": 1, "page_size": 20}
    commerce_api.set_json("GET", "/api/restaurants/R001/menu", page)
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_restaurant_menu", {"restaurant_id": "R001"}))
    assert result.is_error is False
    assert result.structured_content == page
    request = _requests_for(commerce_api, "GET", "/api/restaurants/R001/menu")[0]
    assert set(request.url.params.keys()) == {"sort", "page", "page_size"}
    assert request.url.params["sort"] == "rating"
    assert request.url.params["page"] == "1"
    assert request.url.params["page_size"] == "20"
    assert "description" not in request.url.path


def test_get_restaurant_menu_preserves_dish_data_and_null_eta(app_factory, commerce_api):
    dish_without_eta = {**DISH, "delivery_estimate": None}
    page = {"items": [dish_without_eta], "total": 1, "page": 1, "page_size": 20}
    commerce_api.set_json("GET", "/api/restaurants/R001/menu", page)
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_restaurant_menu", {"restaurant_id": "R001"}))
    assert result.is_error is False
    item = result.structured_content["items"][0]
    assert item["id"] == "D0001"
    assert item["restaurant_id"] == "R001"
    assert item["price"] == "343.00"
    assert item["allergens"] == ["dairy"]
    assert item["delivery_estimate"] is None


def test_get_restaurant_menu_empty_results_for_closed_restaurant(app_factory, commerce_api):
    commerce_api.set_json("GET", "/api/restaurants/R001/menu", EMPTY_PAGE)
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_restaurant_menu", {"restaurant_id": "R001"}))
    assert result.is_error is False
    assert result.structured_content == EMPTY_PAGE


def test_get_restaurant_menu_not_found_or_profile_incompatible(app_factory, commerce_api):
    commerce_api.set_json(
        "GET",
        "/api/restaurants/R404/menu",
        {"error": {"code": "http_error", "status": 404}},
        status=404,
    )
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_restaurant_menu", {"restaurant_id": "R404"}))
    assert result.is_error is True
    assert result.structured_content["error"]["code"] == "resource_not_found"
    assert result.structured_content["error"]["upstream_status"] == 404


@pytest.mark.parametrize(
    "menu",
    [
        {"restaurant_id": "R001/menu"},
        {"restaurant_id": "../R001"},
    ],
)
def test_get_restaurant_menu_rejects_invalid_identifier(app_factory, commerce_api, menu):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_restaurant_menu", menu))
    assert result.is_error is True
    assert result.structured_content["error"]["code"] == "validation_failed"
    assert commerce_api.token_requests("GET", "/api/restaurants/R001/menu") == []


def test_get_dish_returns_details(app_factory, commerce_api):
    commerce_api.set_json("GET", "/api/dishes/D0001", DISH_DETAILS)
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_dish", {"dish_id": "D0001"}))
    assert result.is_error is False
    assert result.structured_content == DISH_DETAILS
    requests = _requests_for(commerce_api, "GET", "/api/dishes/D0001")
    assert len(requests) == 1
    assert requests[0].headers["authorization"] == f"Bearer {TOKEN_ALICE}"
    assert result.structured_content["spice_level"] == 4
    assert result.structured_content["price"] == "343.00"


def test_get_dish_unavailable_eta_is_preserved_as_null(app_factory, commerce_api):
    unavailable = {**DISH_DETAILS, "delivery_estimate": None}
    commerce_api.set_json("GET", "/api/dishes/D0001", unavailable)
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_dish", {"dish_id": "D0001"}))
    assert result.is_error is False
    assert result.structured_content["delivery_estimate"] is None


def test_get_dish_not_found_or_profile_incompatible(app_factory, commerce_api):
    commerce_api.set_json(
        "GET",
        "/api/dishes/D404",
        {"error": {"code": "http_error", "status": 404}},
        status=404,
    )
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_dish", {"dish_id": "D404"}))
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == "resource_not_found"
    assert error["backend_code"] == "http_error"
    assert error["upstream_status"] == 404


@pytest.mark.parametrize("dish_id", ["D0001/extra", "../D0001", "D0001?x=1", "D 1"])
def test_get_dish_rejects_invalid_identifier(app_factory, commerce_api, dish_id):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_dish", {"dish_id": dish_id}))
    assert result.is_error is True
    assert result.structured_content["error"]["code"] == "validation_failed"
    assert commerce_api.token_requests("GET", f"/api/dishes/{dish_id}") == []
    assert commerce_api.token_requests("GET", "/api/dishes/D0001") == []


def test_upstream_unexpected_non_object_payload_is_error(app_factory, commerce_api):
    commerce_api.set_json("GET", "/api/restaurants", ["not", "an", "object"])
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("search_restaurants", {}))
    assert result.is_error is True
    assert result.structured_content["error"]["code"] == "unexpected_upstream_response"
    assert result.structured_content["error"]["upstream_status"] == 200
