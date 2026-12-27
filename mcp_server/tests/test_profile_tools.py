import json

import httpx
import pytest
from conftest import TOKEN_ALICE, TOKEN_BOB
from mcp_helpers import call_tools


def _body(request: httpx.Request) -> dict:
    return json.loads(request.content or b"{}")


def _profile_requests(commerce_api) -> list[httpx.Request]:
    return [request for request in commerce_api.requests if request.url.path == "/api/profile"]


def test_get_profile_returns_authenticated_user_profile(app_factory, commerce_api):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("get_profile", {}))
    assert result.is_error is False
    assert result.structured_content == commerce_api.profiles[TOKEN_ALICE]
    assert "email" not in result.structured_content
    assert result.structured_content.get("user_id") is None
    requests = _profile_requests(commerce_api)
    assert len(requests) == 1
    assert requests[0].method == "GET"
    assert requests[0].headers["authorization"] == f"Bearer {TOKEN_ALICE}"
    serialized = result.model_dump_json()
    assert TOKEN_ALICE not in serialized
    assert "alice@example.com" not in serialized
    assert "11111111-1111-1111-1111-111111111111" not in serialized


def test_get_profile_uses_each_users_token(app_factory, commerce_api):
    app = app_factory()
    results = call_tools(
        app,
        TOKEN_ALICE,
        ("get_profile", {}),
    )
    assert results.structured_content["name"] == "Alice"
    app_bob = app_factory()
    bob_result = call_tools(app_bob, TOKEN_BOB, ("get_profile", {}))
    assert bob_result.structured_content == commerce_api.profiles[TOKEN_BOB]
    forwarded = {r.headers["authorization"] for r in _profile_requests(commerce_api)}
    assert forwarded == {f"Bearer {TOKEN_ALICE}", f"Bearer {TOKEN_BOB}"}


def test_update_profile_updates_supported_fields_and_preserves_omitted(app_factory, commerce_api):
    app = app_factory()
    result = call_tools(
        app,
        TOKEN_ALICE,
        (
            "update_profile",
            {
                "name": "Alicia",
                "default_budget": 450.75,
            },
        ),
    )
    assert result.is_error is False
    assert result.structured_content["name"] == "Alicia"
    assert result.structured_content["default_budget"] == "450.75"
    assert result.structured_content["diet"] == "veg"
    assert result.structured_content["allergens"] == ["peanut"]
    assert result.structured_content["city"] == "Pune"
    updates = [r for r in _profile_requests(commerce_api) if r.method == "PATCH"]
    assert len(updates) == 1
    assert _body(updates[0]) == {"name": "Alicia", "default_budget": "450.75"}
    assert updates[0].headers["authorization"] == f"Bearer {TOKEN_ALICE}"


def test_update_profile_can_add_already_excluded_allergen_without_confirmation(
    app_factory, commerce_api
):
    app = app_factory()
    result = call_tools(
        app,
        TOKEN_ALICE,
        ("update_profile", {"allergens": ["peanut", "soy"]}),
    )
    assert result.is_error is False
    assert result.structured_content["allergens"] == ["peanut", "soy"]
    updates = [r for r in _profile_requests(commerce_api) if r.method == "PATCH"]
    assert _body(updates[0]) == {"allergens": ["peanut", "soy"]}


def test_update_profile_can_tighten_diet_without_confirmation(app_factory, commerce_api):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("update_profile", {"diet": "jain"}))
    assert result.is_error is False
    assert result.structured_content["diet"] == "jain"
    assert result.structured_content["allergens"] == ["peanut"]
    updates = [r for r in _profile_requests(commerce_api) if r.method == "PATCH"]
    assert _body(updates[0]) == {"diet": "jain"}


def test_update_profile_explicit_address_clear_is_sent_as_null(app_factory, commerce_api):
    commerce_api.profiles[TOKEN_ALICE]["address"] = "12 Main Street"
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("update_profile", {"address": None}))
    assert result.is_error is False
    assert result.structured_content["address"] is None
    assert result.structured_content["latitude"] is None
    assert result.structured_content["longitude"] is None
    assert result.structured_content["allergens"] == ["peanut"]
    updates = [r for r in _profile_requests(commerce_api) if r.method == "PATCH"]
    assert _body(updates[0]) == {"address": None}


def test_update_profile_explicit_coordinate_clear_is_sent_as_null(app_factory, commerce_api):
    app = app_factory()
    result = call_tools(
        app,
        TOKEN_ALICE,
        ("update_profile", {"latitude": None, "longitude": None}),
    )
    assert result.is_error is False
    assert result.structured_content["latitude"] is None
    assert result.structured_content["longitude"] is None
    updates = [r for r in _profile_requests(commerce_api) if r.method == "PATCH"]
    assert _body(updates[0]) == {"latitude": None, "longitude": None}


def test_update_profile_omitted_fields_are_not_cleared_or_replaced(app_factory, commerce_api):
    commerce_api.profiles[TOKEN_ALICE]["address"] = "12 Main Street"
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("update_profile", {"name": "Alice B"}))
    assert result.is_error is False
    profile = result.structured_content
    assert profile["name"] == "Alice B"
    assert profile["address"] == "12 Main Street"
    assert profile["latitude"] == 18.5204
    assert profile["longitude"] == 73.8567
    assert profile["allergens"] == ["peanut"]
    assert profile["diet"] == "veg"
    updates = [r for r in _profile_requests(commerce_api) if r.method == "PATCH"]
    assert _body(updates[0]) == {"name": "Alice B"}


def test_unrelated_update_keeps_existing_allergy_restrictions(app_factory, commerce_api):
    app = app_factory()
    result = call_tools(
        app,
        TOKEN_ALICE,
        ("update_profile", {"city": "Mumbai", "name": "Alice M"}),
    )
    assert result.is_error is False
    profile = result.structured_content
    assert profile["city"] == "Mumbai"
    assert profile["allergens"] == ["peanut"]
    assert profile["diet"] == "veg"
    assert profile["latitude"] is None
    assert profile["longitude"] is None
    updates = [r for r in _profile_requests(commerce_api) if r.method == "PATCH"]
    body = _body(updates[0])
    assert body == {"city": "Mumbai", "name": "Alice M"}
    assert "allergens" not in body
    assert "diet" not in body


@pytest.mark.parametrize(
    "arguments",
    [
        {"allergens": []},
        {"allergens": ["soy"]},
    ],
)
def test_removing_existing_allergen_is_blocked(app_factory, commerce_api, arguments):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("update_profile", arguments))
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == "confirmation_required"
    assert "trusted Genie profile UI" in error["message"]
    updates = [r for r in _profile_requests(commerce_api) if r.method == "PATCH"]
    assert updates == []
    assert commerce_api.profiles[TOKEN_ALICE]["allergens"] == ["peanut"]
    assert TOKEN_ALICE not in result.model_dump_json()


@pytest.mark.parametrize("arguments", [{"allergens": []}, {"allergens": ["soy"]}])
def test_model_supplied_sensitive_flag_cannot_remove_allergen(app_factory, commerce_api, arguments):
    app = app_factory()
    result = call_tools(
        app,
        TOKEN_ALICE,
        ("update_profile", {**arguments, "confirm_sensitive_change": True}),
    )
    assert result.is_error is True
    assert result.structured_content["error"]["code"] == "confirmation_required"
    updates = [r for r in _profile_requests(commerce_api) if r.method == "PATCH"]
    assert updates == []
    assert commerce_api.profiles[TOKEN_ALICE]["allergens"] == ["peanut"]


@pytest.mark.parametrize("new_diet", ["eggetarian", "nonveg"])
def test_relaxing_diet_is_blocked(app_factory, commerce_api, new_diet):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("update_profile", {"diet": new_diet}))
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == "confirmation_required"
    assert "trusted Genie profile UI" in error["message"]
    updates = [r for r in _profile_requests(commerce_api) if r.method == "PATCH"]
    assert updates == []
    assert commerce_api.profiles[TOKEN_ALICE]["diet"] == "veg"


@pytest.mark.parametrize("new_diet", ["eggetarian", "nonveg"])
def test_model_supplied_sensitive_flag_cannot_relax_diet(app_factory, commerce_api, new_diet):
    app = app_factory()
    result = call_tools(
        app,
        TOKEN_ALICE,
        ("update_profile", {"diet": new_diet, "confirm_sensitive_change": True}),
    )
    assert result.is_error is True
    assert result.structured_content["error"]["code"] == "confirmation_required"
    updates = [r for r in _profile_requests(commerce_api) if r.method == "PATCH"]
    assert updates == []
    assert commerce_api.profiles[TOKEN_ALICE]["diet"] == "veg"


@pytest.mark.parametrize(
    "arguments",
    [
        {"diet": "keto"},
        {"city": "pune"},
        {"allergens": ["unknown"]},
        {"default_budget": -1},
        {"default_budget": "NaN"},
        {"latitude": 200, "longitude": 10},
    ],
)
def test_update_profile_rejects_invalid_values_before_backend_requests(
    app_factory, commerce_api, arguments
):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("update_profile", arguments))
    assert result.is_error is True
    assert _profile_requests(commerce_api) == []


def test_update_profile_explicit_null_for_non_clearable_field_is_rejected(
    app_factory, commerce_api
):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("update_profile", {"name": None}))
    assert result.is_error is True
    assert result.structured_content["error"]["code"] == "validation_failed"
    assert result.structured_content["error"]["backend_code"] == "invalid_request"
    assert result.structured_content["error"]["upstream_status"] == 422
    assert commerce_api.profiles[TOKEN_ALICE]["name"] == "Alice"


def test_update_profile_backend_validation_error_is_structured(app_factory, commerce_api):
    commerce_api.set_json(
        "PATCH",
        "/api/profile",
        {"error": {"code": "invalid_request"}},
        status=422,
    )
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("update_profile", {"name": "Valid"}))
    assert result.is_error is True
    error = result.structured_content["error"]
    assert error["code"] == "validation_failed"
    assert error["backend_code"] == "invalid_request"
    assert error["upstream_status"] == 422
    assert "Traceback" not in result.model_dump_json()


def test_update_profile_sends_invalid_coordinate_pair_to_backend(app_factory, commerce_api):
    app = app_factory()
    result = call_tools(app, TOKEN_ALICE, ("update_profile", {"latitude": 18.5}))
    assert result.is_error is True
    assert result.structured_content["error"]["upstream_status"] == 422
    updates = [r for r in _profile_requests(commerce_api) if r.method == "PATCH"]
    assert _body(updates[0]) == {"latitude": 18.5}
