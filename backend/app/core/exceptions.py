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
