import re
from dataclasses import dataclass, field
from uuid import UUID

import httpx
from mcp.server.mcpserver.context import Context
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.errors import (
    AuthenticationError,
    AuthorizationError,
    CommerceAPITimeoutError,
    CommerceAPIUnavailableError,
    MCPError,
)
from app.core.responses import send_json

TOKEN_PATTERN = re.compile(r"^[\x21-\x7e]+$")


@dataclass(frozen=True)
class AuthContext:
    """Identity and bearer token for one incoming MCP HTTP request."""

    user_id: UUID
    token: str = field(repr=False)


def parse_authorization_header(value: str | None) -> str | None:
    """Return the bearer token, or None for a missing, malformed or empty header."""
    if value is None:
        return None
    parts = value.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1]
    if not token or not TOKEN_PATTERN.fullmatch(token):
        return None
    return token


def current_auth(context: Context) -> AuthContext:
    """Return the authenticated identity for this request only."""
    request = context.request_context.request
    state = request.state if isinstance(request, Request) else None
    auth = getattr(state, "auth", None)
    if not isinstance(auth, AuthContext):
        raise AuthenticationError("Authentication is required.")
    return auth


class AuthenticationMiddleware:
    """ASGI middleware that authenticates every /mcp request.

    The official MCP SDK auth layer targets OAuth protected-resource flows with
    issuer and resource metadata. The existing Commerce API issues its own
    HS256 bearer tokens and validates them through GET /api/auth/me. This
    middleware reuses that endpoint and writes only request-scoped state.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if not path.startswith("/mcp"):
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        header = headers.get("authorization")
        if header is None:
            await self._challenge(
                send,
                401,
                "authentication_required",
                "Authentication required.",
                www_authenticate="Bearer",
            )
            return

        token = parse_authorization_header(header)
        if token is None:
            await self._challenge(
                send,
                401,
                "invalid_token",
                "Invalid or expired access token.",
                www_authenticate='Bearer error="invalid_token"',
            )
            return

        app = scope.get("app")
        client = getattr(getattr(app, "state", None), "commerce_client", None)
        if client is None:
            await self._challenge(
                send,
                503,
                "authentication_unavailable",
                "Authentication service is unavailable.",
            )
            return

        try:
            response = await client.get("/api/auth/me", token=token)
        except AuthenticationError:
            await self._challenge(
                send,
                401,
                "invalid_token",
                "Invalid or expired access token.",
                www_authenticate='Bearer error="invalid_token"',
            )
            return
        except AuthorizationError:
            await self._challenge(
                send, 403, "forbidden", "You are not allowed to perform this action."
            )
            return
        except CommerceAPITimeoutError:
            await self._challenge(
                send, 504, "authentication_timeout", "Authentication service timed out."
            )
            return
        except CommerceAPIUnavailableError:
            await self._challenge(
                send,
                503,
                "authentication_unavailable",
                "Authentication service is unavailable.",
            )
            return
        except (MCPError, httpx.HTTPError, ValueError):
            await self._challenge(
                send,
                502,
                "authentication_error",
                "Authentication service returned an unexpected response.",
            )
            return

        data = response.data
        raw_id = data.get("id") if isinstance(data, dict) else None
        try:
            user_id = UUID(raw_id) if isinstance(raw_id, str) else None
        except ValueError:
            user_id = None
        if user_id is None:
            await self._challenge(
                send,
                502,
                "authentication_error",
                "Authentication service returned an unexpected response.",
            )
            return

        scope.setdefault("state", {})["auth"] = AuthContext(user_id=user_id, token=token)
        await self.app(scope, receive, send)

    async def _challenge(
        self,
        send: Send,
        status_code: int,
        code: str,
        message: str,
        *,
        www_authenticate: str | None = None,
    ) -> None:
        headers = {"WWW-Authenticate": www_authenticate} if www_authenticate else None
        await send_json(
            send,
            status_code,
            {"error": {"code": code, "message": message}},
            headers=headers,
        )
