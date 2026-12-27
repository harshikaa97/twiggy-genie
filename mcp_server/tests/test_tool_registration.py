from conftest import TOKEN_ALICE
from mcp_helpers import list_tools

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
READ_ONLY_TOOLS = {
    "twiggy_ping",
    "get_profile",
    "search_restaurants",
    "get_restaurant",
    "get_restaurant_menu",
    "get_dish",
    "get_cart",
    "get_order_status",
    "list_orders",
}
WRITE_ONLY_TOOLS = {
    "update_profile",
    "add_to_cart",
    "update_cart_item",
    "remove_cart_item",
    "clear_cart",
    "set_cart_budget",
    "preview_order",
    "confirm_order",
    "place_order",
}
FORBIDDEN_ARGUMENTS = {
    "ctx",
    "context",
    "token",
    "access_token",
    "authorization",
    "user_id",
    "email",
    "password",
    "url",
    "path",
    "destination_url",
    "ignore_diet",
    "bypass_allergens",
    "include_unsafe",
    "confirm_sensitive_change",
    "confirm_budget_relaxation",
    "confirmation_token",
    "confirmed",
}


def _tools(app_factory):
    app = app_factory()
    return {tool.name: tool for tool in list_tools(app, TOKEN_ALICE).tools}


def test_all_expected_tools_registered(app_factory):
    tools = _tools(app_factory)
    assert set(tools) == EXPECTED_TOOLS
    assert len(tools) == 18


def test_tool_annotations(app_factory):
    tools = _tools(app_factory)
    for name in READ_ONLY_TOOLS:
        annotations = tools[name].annotations
        assert annotations.read_only_hint is True
        assert annotations.idempotent_hint is True
        assert annotations.destructive_hint is False
    for name in WRITE_ONLY_TOOLS:
        assert tools[name].annotations.read_only_hint is False, name
    assert tools["update_profile"].annotations.idempotent_hint is True
    assert tools["remove_cart_item"].annotations.destructive_hint is True
    assert tools["clear_cart"].annotations.destructive_hint is True
    for name in (
        "add_to_cart",
        "update_cart_item",
        "remove_cart_item",
        "clear_cart",
        "set_cart_budget",
        "preview_order",
        "confirm_order",
        "place_order",
    ):
        assert tools[name].annotations.idempotent_hint is False, name


def test_descriptions_are_clear_and_distinguish_ids(app_factory):
    tools = _tools(app_factory)
    for name, tool in tools.items():
        assert tool.description
        assert len(tool.description) > 30
    assert "restaurant ID" in tools["search_restaurants"].description
    assert "dish ID" in tools["search_restaurants"].description
    assert "restaurant ID" in tools["get_restaurant"].description
    assert "dish ID" in tools["get_restaurant"].description
    assert "dish ID" in tools["get_restaurant_menu"].description
    assert "restaurant ID" in tools["get_restaurant"].description
    assert "dish ID" in tools["get_dish"].description
    assert "restaurant ID" in tools["get_dish"].description
    assert "never a dish ID" in tools["get_restaurant"].description
    assert "never" in tools["get_dish"].description.lower()
    assert "trusted Genie checkout UI" in tools["preview_order"].description
    assert "fails closed" in tools["confirm_order"].description
    assert "confirmation_required" in tools["confirm_order"].description
    assert "fails closed" in tools["place_order"].description
    assert "ORDER_PLACEMENT_ENABLED" in tools["place_order"].description
    assert "trusted authenticated Genie profile UI" in tools["update_profile"].description
    assert "confirmation_required" in tools["set_cart_budget"].description


def test_tool_schemas_have_no_authentication_or_unsafe_arguments(app_factory):
    tools = _tools(app_factory)
    for name, tool in tools.items():
        schema = tool.input_schema or {}
        properties = schema.get("properties", {})
        assert set(properties).isdisjoint(FORBIDDEN_ARGUMENTS), name
        assert schema.get("type", "object") == "object"
        for field, spec in properties.items():
            assert spec.get("description"), (name, field)


def test_tool_schemas_have_typed_inputs(app_factory):
    tools = _tools(app_factory)
    search = tools["search_restaurants"].input_schema
    props = search["properties"]
    assert props["page"]["type"] == "integer"
    assert props["page_size"]["type"] == "integer"
    assert props["sort"]["enum"] == ["rating", "name", "eta", "distance"]
    assert props["jain_friendly"]["type"] == "boolean"
    assert search.get("required", []) == []
    menu = tools["get_restaurant_menu"].input_schema
    assert menu["required"] == ["restaurant_id"]
    assert menu["properties"]["restaurant_id"]["type"] == "string"
    assert menu["properties"]["sort"]["enum"] == ["rating", "name", "price", "prep", "eta"]
    assert tools["get_restaurant"].input_schema["required"] == ["restaurant_id"]
    assert tools["get_dish"].input_schema["required"] == ["dish_id"]
    assert tools["get_profile"].input_schema.get("properties", {}) == {}
    assert tools["get_profile"].input_schema.get("required", []) == []
    update = tools["update_profile"].input_schema
    assert update.get("required", []) == []
    assert "allergens" in update["properties"]

    def enum_values(spec):
        if "enum" in spec:
            return spec["enum"]
        for option in spec.get("anyOf", []):
            if "enum" in option:
                return option["enum"]
        return None

    assert enum_values(update["properties"]["city"]) == [
        "Bengaluru",
        "Chennai",
        "Delhi",
        "Hyderabad",
        "Mumbai",
        "Pune",
    ]
    assert enum_values(update["properties"]["diet"]) == [
        "veg",
        "jain",
        "eggetarian",
        "nonveg",
    ]
    add = tools["add_to_cart"].input_schema
    assert add["required"] == ["dish_id", "quantity"]
    assert add["properties"]["quantity"]["minimum"] == 1
    assert add["properties"]["quantity"]["maximum"] == 50
    update_item = tools["update_cart_item"].input_schema
    assert update_item["required"] == ["item_id", "quantity"]
    assert update_item["properties"]["item_id"]["type"] == "string"
    budget = tools["set_cart_budget"].input_schema
    assert budget["required"] == ["hard_budget"]
    confirm = tools["confirm_order"].input_schema
    assert confirm["required"] == ["preview_id", "stage"]
    assert enum_values(confirm["properties"]["stage"]) == ["ordinary", "high_value"]
    place = tools["place_order"].input_schema
    assert place.get("properties", {}) == {}
    assert place.get("required", []) == []
    assert tools["get_order_status"].input_schema["required"] == ["order_id"]
    orders = tools["list_orders"].input_schema
    assert orders.get("required", []) == []
    assert orders["properties"]["page_size"]["maximum"] == 50
    assert tools["clear_cart"].input_schema.get("properties", {}) == {}
    assert tools["preview_order"].input_schema.get("properties", {}) == {}
