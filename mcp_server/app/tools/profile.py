from decimal import Decimal
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.context import Context
from mcp.types import ToolAnnotations
from pydantic import Field

from app.core.errors import ConfirmationRequiredError, MCPError
from app.tools.common import commerce_request, error_result, require_object

DietValue = Literal["veg", "jain", "eggetarian", "nonveg"]
AllergenValue = Literal["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"]
CityValue = Literal["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"]

PROFILE_FIELDS = (
    "name",
    "city",
    "diet",
    "allergens",
    "default_budget",
    "address",
    "latitude",
    "longitude",
)
DIET_RANK = {"jain": 0, "veg": 1, "eggetarian": 2, "nonveg": 3}


def _raw_arguments(ctx: Context) -> dict[str, Any]:
    params = ctx.request_context.params
    arguments = params.get("arguments") if hasattr(params, "get") else None
    return arguments if isinstance(arguments, dict) else {}


def _is_sensitive_change(current: dict[str, Any], payload: dict[str, Any]) -> bool:
    if "allergens" in payload and isinstance(payload["allergens"], list):
        current_allergens = current.get("allergens")
        if isinstance(current_allergens, list):
            if set(current_allergens) - set(payload["allergens"]):
                return True
    if "diet" in payload and isinstance(payload["diet"], str):
        current_diet = current.get("diet")
        if current_diet != payload["diet"]:
            current_rank = DIET_RANK.get(current_diet) if isinstance(current_diet, str) else None
            new_rank = DIET_RANK.get(payload["diet"])
            if current_rank is None or new_rank is None or new_rank > current_rank:
                return True
    return False


def register_profile_tools(server: MCPServer) -> None:
    @server.tool(
        name="get_profile",
        description=(
            "Get the authenticated user's food ordering profile: name, city, dietary "
            "preference, allergens, default budget, address and delivery coordinates. "
            "Use this before recommending food or changing preferences. It returns no "
            "credentials, email address or user ID."
        ),
        annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True, destructiveHint=False),
    )
    async def get_profile(ctx: Context) -> dict[str, Any]:
        try:
            response = await commerce_request(ctx, "GET", "/api/profile")
            return require_object(response)
        except MCPError as error:
            return error_result(error)

    @server.tool(
        name="update_profile",
        description=(
            "Update the authenticated user's profile. Omitted fields stay unchanged. "
            "Pass null for address, latitude and longitude to clear them; supply latitude "
            "and longitude together. Allergens are replaced by the full list supplied. "
            "Call this only when the user explicitly asks to change a profile field. "
            "Removing an existing allergen or relaxing the diet is a sensitive change: "
            "the user must confirm explicitly, then call again with "
            "confirm_sensitive_change=true. Never infer permission from a food search."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, idempotentHint=True, destructiveHint=False),
    )
    async def update_profile(
        ctx: Context,
        name: Annotated[
            str | None,
            Field(
                min_length=1,
                max_length=120,
                description="New display name. Omit to keep the current name.",
            ),
        ] = None,
        city: Annotated[
            CityValue | None,
            Field(
                description=(
                    "New city: Bengaluru, Chennai, Delhi, Hyderabad, Mumbai or Pune. "
                    "Omit to keep the current city."
                )
            ),
        ] = None,
        diet: Annotated[
            DietValue | None,
            Field(
                description=(
                    "New dietary preference: veg, jain, eggetarian or nonveg. Changing "
                    "to a less restrictive diet needs confirm_sensitive_change=true. "
                    "Omit to keep the current diet."
                )
            ),
        ] = None,
        allergens: Annotated[
            list[AllergenValue] | None,
            Field(
                description=(
                    "Complete replacement list of allergens to avoid. Canonical values: "
                    "dairy, egg, gluten, peanut, shellfish, soy, tree_nut. Omit to keep "
                    "current allergens. Removing any current allergen needs "
                    "confirm_sensitive_change=true."
                )
            ),
        ] = None,
        default_budget: Annotated[
            Decimal | None,
            Field(
                ge=0,
                max_digits=12,
                decimal_places=2,
                description="Default soft budget in INR. Omit to keep the current budget.",
            ),
        ] = None,
        address: Annotated[
            str | None,
            Field(
                max_length=500,
                description=(
                    "New street address. Pass null to clear the address. Omit to keep it unchanged."
                ),
            ),
        ] = None,
        latitude: Annotated[
            float | None,
            Field(
                ge=-90,
                le=90,
                description=(
                    "Delivery latitude. Supply with longitude. Pass null with "
                    "longitude=null to clear both coordinates."
                ),
            ),
        ] = None,
        longitude: Annotated[
            float | None,
            Field(
                ge=-180,
                le=180,
                description=(
                    "Delivery longitude. Supply with latitude. Pass null with "
                    "latitude=null to clear both coordinates."
                ),
            ),
        ] = None,
        confirm_sensitive_change: Annotated[
            bool,
            Field(
                description=(
                    "Set true only after the user explicitly confirms removing an "
                    "existing allergen or relaxing the dietary preference."
                )
            ),
        ] = False,
    ) -> dict[str, Any]:
        raw_arguments = _raw_arguments(ctx)
        values = {
            "name": name,
            "city": city,
            "diet": diet,
            "allergens": allergens,
            "default_budget": default_budget,
            "address": address,
            "latitude": latitude,
            "longitude": longitude,
        }
        payload: dict[str, Any] = {}
        for field in PROFILE_FIELDS:
            if field not in raw_arguments:
                continue
            value = values[field]
            if field == "default_budget" and value is not None:
                payload[field] = format(value, "f")
            elif field == "allergens" and value is not None:
                payload[field] = list(value)
            else:
                payload[field] = value
        try:
            if "allergens" in payload or "diet" in payload:
                current = require_object(await commerce_request(ctx, "GET", "/api/profile"))
                if _is_sensitive_change(current, payload) and not confirm_sensitive_change:
                    raise ConfirmationRequiredError(
                        "This update removes an existing allergen or relaxes the dietary "
                        "preference. Ask the user to confirm explicitly, then retry with "
                        "confirm_sensitive_change=true."
                    )
            response = await commerce_request(ctx, "PATCH", "/api/profile", json_body=payload)
            return require_object(response)
        except MCPError as error:
            return error_result(error)
