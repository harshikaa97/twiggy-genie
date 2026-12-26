from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.context import Context
from mcp.types import ToolAnnotations
from pydantic import Field, StrictBool

from app.core.errors import MCPError, OrderPlacementDisabledError
from app.tools.common import commerce_request, error_result, require_object, validate_uuid

READ_ONLY = ToolAnnotations(readOnlyHint=True, idempotentHint=True, destructiveHint=False)
StageValue = Literal["ordinary", "high_value"]

PREVIEW_ID_DESCRIPTION = (
    "Preview ID (UUID) returned by preview_order for the current cart snapshot. "
    "Never invent a preview ID."
)
ORDER_ID_DESCRIPTION = (
    "Order ID (UUID) returned by place_order or list_orders for the authenticated user. "
    "Never invent an order ID."
)
CONFIRMATION_TOKEN_DESCRIPTION = (
    "Single-use confirmation token (UUID) returned by confirm_order for the exact preview "
    "and cart snapshot approved by the user. Never invent a token and never reuse one."
)


def _settings_for(ctx: Context):
    request = ctx.request_context.request
    app = getattr(request, "scope", {}).get("app") if request is not None else None
    return getattr(getattr(app, "state", None), "settings", None)


def register_order_tools(server: MCPServer) -> None:
    @server.tool(
        name="preview_order",
        description=(
            "Create an authoritative checkout preview for the authenticated user's active "
            "cart. The Commerce API stores the preview and returns preview_id, cart_id, "
            "cart_version, items, subtotal, total, currency, estimated_delivery_minutes "
            "(null when unavailable), required_confirmation_stages, expires_at and "
            "warnings. Prices are INR decimal strings and times are minutes. This is a "
            "write tool because it stores a preview record. It never places or confirms an "
            "order. Present the returned summary to the user and ask for explicit "
            "confirmation before calling confirm_order. Do not invent prices, fees or "
            "ETAs; the backend preview is authoritative."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=False, idempotentHint=False, destructiveHint=False
        ),
    )
    async def preview_order(ctx: Context) -> dict[str, Any]:
        try:
            response = await commerce_request(ctx, "POST", "/api/orders/preview")
            return require_object(response)
        except MCPError as error:
            return error_result(error)

    @server.tool(
        name="confirm_order",
        description=(
            "Record a confirmation stage for one order preview using the Commerce API. "
            "stage is ordinary or high_value and confirmed must be true. For totals above "
            "INR 2000.00 the backend requires ordinary confirmation first; ordinary then "
            "returns next_stage='high_value' and no token, and a later high_value "
            "confirmation returns the token. This tool does not place an order and never "
            "calls placement. Call it only after the user explicitly approves the exact "
            "preview summary. A boolean tool argument is not independent proof of user "
            "consent. The returned confirmation_token is a single-use secret: do not show "
            "it to the user; pass it only to place_order. Preview expiry, stale carts, "
            "snapshot mismatch and stage errors come from the backend."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=False, idempotentHint=False, destructiveHint=False
        ),
    )
    async def confirm_order(
        ctx: Context,
        preview_id: Annotated[
            str,
            Field(min_length=1, max_length=64, description=PREVIEW_ID_DESCRIPTION),
        ],
        stage: Annotated[
            StageValue,
            Field(
                description=(
                    "Confirmation stage: ordinary for all orders, high_value only when "
                    "required_confirmation_stages includes it after ordinary confirmation."
                )
            ),
        ],
        confirmed: Annotated[
            StrictBool,
            Field(
                description=(
                    "Must be true to record the confirmation. Set it only after explicit "
                    "user approval of the preview."
                )
            ),
        ],
    ) -> dict[str, Any]:
        try:
            encoded = validate_uuid(preview_id, "preview")
            response = await commerce_request(
                ctx,
                "POST",
                "/api/orders/confirm",
                json_body={"preview_id": encoded, "stage": stage, "confirmed": confirmed},
            )
            return require_object(response)
        except MCPError as error:
            return error_result(error)

    @server.tool(
        name="place_order",
        description=(
            "Place one order using a single-use confirmation token from confirm_order. "
            "The Commerce API validates token ownership, expiry, consumption, preview "
            "binding, cart snapshot, total, confirmation stage and hard budget, then "
            "creates ordered items atomically. Returns order_id, restaurant_id, status, "
            "total (INR), currency, items and created_at. This tool is disabled by default "
            "until the trusted user-confirmation boundary exists. Never call it without "
            "explicit user approval of the preview and confirmation, never call it twice "
            "with one token, and never retry automatically; the service makes one attempt "
            "only. Do not show the token to the user."
        ),
        annotations=ToolAnnotations(
            readOnlyHint=False, idempotentHint=False, destructiveHint=False
        ),
    )
    async def place_order(
        ctx: Context,
        confirmation_token: Annotated[
            str,
            Field(min_length=1, max_length=64, description=CONFIRMATION_TOKEN_DESCRIPTION),
        ],
    ) -> dict[str, Any]:
        try:
            settings = _settings_for(ctx)
            if settings is None or not getattr(settings, "order_placement_enabled", False):
                raise OrderPlacementDisabledError()
            encoded = validate_uuid(confirmation_token, "confirmation token")
            response = await commerce_request(
                ctx,
                "POST",
                "/api/orders",
                json_body={"confirmation_token": encoded},
            )
            return require_object(response)
        except MCPError as error:
            return error_result(error)

    @server.tool(
        name="get_order_status",
        description=(
            "Get order status and tracking information for one order owned by the "
            "authenticated user. Uses the Commerce API tracking endpoint and returns its "
            "fields: order_id, status/current_status, placed_at, estimated_delivery_at, "
            "estimated_delivery_minutes (null when unavailable), status_timeline, "
            "completed_stages, remaining_stages, is_terminal, simulated tracking flags, "
            "restaurant_id, total (INR), currency and delivery_address. Status comes from "
            "the backend order simulator; this tool does not simulate or invent locations, "
            "progress or ETAs. Other users' orders return not found."
        ),
        annotations=READ_ONLY,
    )
    async def get_order_status(
        ctx: Context,
        order_id: Annotated[
            str,
            Field(min_length=1, max_length=64, description=ORDER_ID_DESCRIPTION),
        ],
    ) -> dict[str, Any]:
        try:
            encoded = validate_uuid(order_id, "order")
            response = await commerce_request(ctx, "GET", f"/api/orders/{encoded}/tracking")
            return require_object(response)
        except MCPError as error:
            return error_result(error)

    @server.tool(
        name="list_orders",
        description=(
            "List the authenticated user's order history, newest first, using backend "
            "pagination. Returns items with order_id, restaurant_id, status, total (INR), "
            "currency and created_at, plus total, page and page_size. page is one-based "
            "and defaults to 1; page_size defaults to 20 and is capped at 50 for bounded "
            "responses. It accepts no user ID and returns only the current user's orders."
        ),
        annotations=READ_ONLY,
    )
    async def list_orders(
        ctx: Context,
        page: Annotated[
            int,
            Field(ge=1, le=1_000_000, description="One-based page number. Default 1."),
        ] = 1,
        page_size: Annotated[
            int,
            Field(
                ge=1,
                le=50,
                description="Orders per page from 1 to 50. Default 20.",
            ),
        ] = 20,
    ) -> dict[str, Any]:
        try:
            response = await commerce_request(
                ctx, "GET", "/api/orders", params={"page": page, "page_size": page_size}
            )
            return require_object(response)
        except MCPError as error:
            return error_result(error)
