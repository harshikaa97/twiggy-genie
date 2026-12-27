import logging
from pathlib import Path
from traceback import walk_tb

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.core.security import Unauthorized
from app.guardrails.schemas import GuardrailBlocked
from app.services.accounts import DuplicateEmail, ProfileNotFound, UnsupportedCity

# Only these application-owned codes may cross the generic HTTPException
# boundary. Messages are fixed here so an arbitrary ``detail`` value can never
# expose credentials, SQL, paths, tokens or exception text.
APPROVED_HTTP_ERRORS = {
    "ALLERGEN_CONFLICT": "Dish conflicts with the profile allergen restrictions.",
    "BUDGET_EXCEEDED": "Cart total exceeds hard budget.",
    "CART_EMPTY": "Cart is empty.",
    "CART_NOT_FOUND": "Cart not found.",
    "CONFIRMATION_ALREADY_USED": "Confirmation already used.",
    "CONFIRMATION_EXPIRED": "Confirmation expired.",
    "CONFIRMATION_NOT_FOUND": "Confirmation not found.",
    "CONFIRMATION_REQUIRED": "Confirmation required.",
    "CONFIRMATION_SNAPSHOT_MISMATCH": "Cart snapshot changed.",
    "CONFIRMATION_STALE": "Cart version changed.",
    "CONFIRMATION_TOTAL_MISMATCH": "Cart total changed.",
    "ADDITIONAL_CONFIRMATION_REQUIRED": "High-value confirmation required.",
    "MIXED_RESTAURANT_CART": "Cart already contains items from another restaurant.",
    "RESTAURANT_CLOSED": "Restaurant is closed.",
    "CITY_MISMATCH": "Restaurant is outside the profile city.",
    "DISH_RESTAURANT_MISMATCH": "Dish does not belong to the selected restaurant.",
    "DIET_VIOLATION": "Dish conflicts with the profile diet.",
    "INVALID_AMOUNT": "Cart amount is invalid.",
    "INVALID_DIETARY_DATA": "Dietary data is invalid.",
    "INVALID_QUANTITY": "Quantity must be between 1 and 50.",
    "UNKNOWN_ALLERGEN_DATA": "Allergen data is invalid.",
    "RESOURCE_NOT_FOUND": "Resource not found.",
    "dish_not_found": "Dish not found.",
    "restaurant_not_found": "Restaurant not found.",
    "profile_not_found": "Profile not found.",
    "user_not_found": "User not found.",
    "cart_item_not_found": "Cart item not found.",
    "order_not_found": "Order not found.",
    "conversation_not_found": "Conversation not found.",
    "preview_not_found": "Preview not found.",
    "confirmation_not_confirmed": "Confirmation was not accepted.",
    "invalid_stage": "Invalid confirmation stage.",
    "resource_not_found": "Resource not found.",
}


def install_handlers(app: FastAPI) -> None:
    @app.exception_handler(GuardrailBlocked)
    async def guardrail_blocked(request: Request, exc: GuardrailBlocked):
        codes = [v.code.value for v in exc.result.blocking]
        code = codes[0] if codes else "guardrail_blocked"
        conflict_codes = {
            "CART_EMPTY",
            "MIXED_RESTAURANT_CART",
            "RESTAURANT_CLOSED",
            "CITY_MISMATCH",
            "CONFIRMATION_REQUIRED",
            "CONFIRMATION_EXPIRED",
            "CONFIRMATION_ALREADY_USED",
            "CONFIRMATION_STALE",
            "CONFIRMATION_SNAPSHOT_MISMATCH",
            "CONFIRMATION_TOTAL_MISMATCH",
            "ADDITIONAL_CONFIRMATION_REQUIRED",
            "CART_NOT_FOUND",
            "CONFIRMATION_NOT_FOUND",
        }
        status_code = 409 if code in conflict_codes else 422
        return JSONResponse(
            {
                "error": {
                    "code": code,
                    "violations": [
                        {
                            "code": v.code.value,
                            "severity": v.severity.value,
                            "message": v.message,
                            "entity_type": v.entity_type,
                            "entity_id": v.entity_id,
                            "details": v.details,
                        }
                        for v in exc.result.violations
                    ],
                }
            },
            status_code=status_code,
        )

    @app.exception_handler(Unauthorized)
    async def unauthorized(request: Request, exc: Unauthorized):
        return JSONResponse(
            {"error": {"code": "invalid_credentials"}},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
        )

    @app.exception_handler(DuplicateEmail)
    async def duplicate(request: Request, exc: DuplicateEmail):
        return JSONResponse({"error": {"code": "email_in_use"}}, status_code=409)

    @app.exception_handler(ProfileNotFound)
    async def missing_profile(request: Request, exc: ProfileNotFound):
        return JSONResponse({"error": {"code": "profile_not_found"}}, status_code=404)

    @app.exception_handler(UnsupportedCity)
    async def unsupported_city(request: Request, exc: UnsupportedCity):
        return JSONResponse({"error": {"code": "unsupported_city"}}, status_code=422)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        detail = exc.detail if isinstance(exc.detail, dict) else None
        domain_error = detail.get("error") if detail else None
        code = domain_error.get("code") if isinstance(domain_error, dict) else None
        if isinstance(code, str) and code in APPROVED_HTTP_ERRORS:
            return JSONResponse(
                {
                    "error": {
                        "code": code,
                        "message": APPROVED_HTTP_ERRORS[code],
                    }
                },
                status_code=exc.status_code,
                headers=exc.headers,
            )
        return JSONResponse(
            {"error": {"code": "http_error", "status": exc.status_code}},
            status_code=exc.status_code,
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        fields = [{"location": error["loc"], "type": error["type"]} for error in exc.errors()]
        return JSONResponse(
            {"error": {"code": "invalid_request", "fields": fields}}, status_code=422
        )

    app.add_middleware(SafeRequestErrors)


class SafeRequestErrors:
    """Handle before Starlette's server-error layer can re-raise a sensitive exception."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        started = False

        async def track_start(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, track_start)
        except Exception as exc:
            # Only static route and code metadata: no URL, messages, source lines or locals.
            route = getattr(scope.get("route"), "path", "<unmatched>")
            method = (
                scope["method"]
                if scope["method"] in {"GET", "POST", "PATCH", "PUT", "DELETE", "HEAD", "OPTIONS"}
                else "OTHER"
            )
            frames = [
                f"{Path(frame.f_code.co_filename).name}:{line} in {frame.f_code.co_name}"
                for frame, line in walk_tb(exc.__traceback__)
            ]
            logging.getLogger("twiggy").error(
                "Unhandled %s on %s %s; traceback:\n%s",
                type(exc).__name__,
                method,
                route,
                "\n".join(frames),
            )
            if started:
                raise RuntimeError("Response interrupted") from None
            response = JSONResponse({"error": {"code": "internal_error"}}, status_code=500)
            await response(scope, receive, send)
