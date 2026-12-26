from decimal import Decimal
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.context import Context
from mcp.types import ToolAnnotations
from pydantic import Field, StrictInt

from app.core.errors import ConfirmationRequiredError, MCPError
from app.tools.common import (
    commerce_request,
    error_result,
    require_object,
    validate_identifier,
    validate_uuid,
)
from app.tools.discovery import DISH_ID_DESCRIPTION, UNTRUSTED_TEXT_NOTE

READ_ONLY = ToolAnnotations(readOnlyHint=True, idempotentHint=True, destructiveHint=False)

CART_ITEM_ID_DESCRIPTION = (
    "Cart item ID from the items[].item_id field of get_cart or another cart response. "
    "Cart item IDs identify one cart line; dish IDs identify a dish. Never use a dish ID "
    "or an invented ID."
)
CART_NOTE = (
    " The Commerce API enforces one restaurant per cart, dietary and allergen rules, "
    "availability, quantities from 1 to 50, ownership and hard budgets. This tool never "
    "removes other items or replaces the restaurant." + UNTRUSTED_TEXT_NOTE
)


def register_cart_tools(server: MCPServer) -> None:
    @server.tool(
        name="get_cart",
        description=(
            "Get the authenticated user's active cart. Returns cart_id, restaurant_id, "
            "version, items (item_id, dish_id, name, quantity, unit_price, line_total), "
            "subtotal, total, hard_budget and warnings as the Commerce API provides them. "
            "Prices are INR decimal strings. An empty cart has items: [] and may have a "
            "cart_id with no restaurant. Backend behaviour defines whether a new empty "
            "cart is created. No values are calculated locally."
        ),
        annotations=READ_ONLY,
    )
    async def get_cart(ctx: Context) -> dict[str, Any]:
        try:
            response = await commerce_request(ctx, "GET", "/api/cart")
            return require_object(response)
        except MCPError as error:
            return error_result(error)

    @server.tool(
        name="add_to_cart",
        description=(
            "Add a dish to the authenticated user's active cart. quantity is an integer "
            "from 1 to 50. If the dish is already in the cart, the backend sets its "
            "quantity to the supplied value; it does not add to the current quantity. "
            "Returns the updated cart. The backend rejects a dish from another "
            "restaurant, incompatible diet or allergens, a closed or unavailable "
            "restaurant or dish, and budget violations." + CART_NOTE
        ),
        annotations=ToolAnnotations(
            readOnlyHint=False, idempotentHint=False, destructiveHint=False
        ),
    )
    async def add_to_cart(
        ctx: Context,
        dish_id: Annotated[
            str,
            Field(min_length=1, max_length=64, description=DISH_ID_DESCRIPTION),
        ],
        quantity: Annotated[
            StrictInt,
            Field(ge=1, le=50, description="Item quantity as an integer from 1 to 50."),
        ],
    ) -> dict[str, Any]:
        try:
            validate_identifier(dish_id, "dish")
            response = await commerce_request(
                ctx,
                "POST",
                "/api/cart/items",
                json_body={"dish_id": dish_id, "quantity": quantity},
            )
            return require_object(response)
        except MCPError as error:
            return error_result(error)

    @server.tool(
        name="update_cart_item",
        description=(
            "Update the quantity of one existing cart item by cart item ID. quantity is an "
            "integer from 1 to 50; zero is not removal, use remove_cart_item instead. "
            "Returns the updated cart. The Commerce API validates ownership, quantities, "
            "diet, allergens, availability and budgets. item_id is a cart item ID, not a "
            "dish ID." + CART_NOTE
        ),
        annotations=ToolAnnotations(
            readOnlyHint=False, idempotentHint=False, destructiveHint=False
        ),
    )
    async def update_cart_item(
        ctx: Context,
        item_id: Annotated[
            str,
            Field(min_length=1, max_length=64, description=CART_ITEM_ID_DESCRIPTION),
        ],
        quantity: Annotated[
            StrictInt,
            Field(ge=1, le=50, description="New item quantity as an integer from 1 to 50."),
        ],
    ) -> dict[str, Any]:
        try:
            encoded = validate_uuid(item_id, "cart item")
            response = await commerce_request(
                ctx,
                "PATCH",
                f"/api/cart/items/{encoded}",
                json_body={"quantity": quantity},
            )
            return require_object(response)
        except MCPError as error:
            return error_result(error)

    @server.tool(
        name="remove_cart_item",
        description=(
            "Remove one item from the authenticated user's active cart by cart item ID. "
            "Returns the updated cart. This is a destructive change to the cart. The "
            "backend enforces ownership, cart state and guardrails. item_id is a cart item "
            "ID, not a dish ID." + CART_NOTE
        ),
        annotations=ToolAnnotations(readOnlyHint=False, idempotentHint=False, destructiveHint=True),
    )
    async def remove_cart_item(
        ctx: Context,
        item_id: Annotated[
            str,
            Field(min_length=1, max_length=64, description=CART_ITEM_ID_DESCRIPTION),
        ],
    ) -> dict[str, Any]:
        try:
            encoded = validate_uuid(item_id, "cart item")
            response = await commerce_request(ctx, "DELETE", f"/api/cart/items/{encoded}")
            return require_object(response)
        except MCPError as error:
            return error_result(error)

    @server.tool(
        name="clear_cart",
        description=(
            "Remove all items and the restaurant binding from the authenticated user's "
            "active cart using one backend operation. This is destructive. Call it only "
            "when the user explicitly requests clearing or replacing their cart. Returns "
            "the empty cart."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, idempotentHint=False, destructiveHint=True),
    )
    async def clear_cart(ctx: Context) -> dict[str, Any]:
        try:
            response = await commerce_request(ctx, "DELETE", "/api/cart")
            return require_object(response)
        except MCPError as error:
            return error_result(error)

    @server.tool(
        name="set_cart_budget",
        description=(
            "Set or remove the hard budget for the authenticated user's active cart. "
            "hard_budget is an exact INR amount with at most two decimal places, or null "
            "to remove the hard budget. The Commerce API enforces the hard budget at "
            "preview and placement. Lowering a budget needs no confirmation. Increasing "
            "or removing an existing hard budget is a relaxation: call this only when the "
            "user explicitly requests it and then set confirm_budget_relaxation=true. "
            "Never raise or remove a budget on your own and never infer permission from a "
            "price search. Returns the updated cart." + CART_NOTE
        ),
        annotations=ToolAnnotations(
            readOnlyHint=False, idempotentHint=False, destructiveHint=False
        ),
    )
    async def set_cart_budget(
        ctx: Context,
        hard_budget: Annotated[
            Decimal | None,
            Field(
                ge=0,
                max_digits=12,
                decimal_places=2,
                description=(
                    "New hard budget in INR with at most two decimal places. Pass null to "
                    "remove the hard budget. The argument is required."
                ),
            ),
        ],
        confirm_budget_relaxation: Annotated[
            bool,
            Field(
                description=(
                    "Set true only after the user explicitly confirms increasing or "
                    "removing an existing hard budget. Never sent to the backend."
                )
            ),
        ] = False,
    ) -> dict[str, Any]:
        try:
            if not confirm_budget_relaxation:
                current = require_object(await commerce_request(ctx, "GET", "/api/cart"))
                current_budget = current.get("hard_budget")
                if current_budget is not None:
                    try:
                        current_amount = Decimal(str(current_budget))
                    except Exception:
                        current_amount = None
                    if current_amount is not None and (
                        hard_budget is None or hard_budget > current_amount
                    ):
                        raise ConfirmationRequiredError(
                            "This change increases or removes the existing hard budget. "
                            "Ask the user to confirm explicitly, then retry with "
                            "confirm_budget_relaxation=true."
                        )
            payload = {"hard_budget": format(hard_budget, "f") if hard_budget is not None else None}
            response = await commerce_request(ctx, "PUT", "/api/cart/budget", json_body=payload)
            return require_object(response)
        except MCPError as error:
            return error_result(error)
