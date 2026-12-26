import json
import re
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from mcp.server.mcpserver.context import Context
from mcp.types import CallToolResult, TextContent

from app.clients.commerce import CommerceApiClient, CommerceResponse, HTTPMethod
from app.core.auth import current_auth
from app.core.errors import (
    CommerceAPIUnavailableError,
    MCPError,
    UnexpectedUpstreamResponseError,
    ValidationError,
)

IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
UUID_PATTERN = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


async def commerce_request(
    context: Context,
    method: HTTPMethod,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: Any | None = None,
) -> CommerceResponse:
    auth = current_auth(context)
    request = context.request_context.request
    app = getattr(request, "scope", {}).get("app") if request is not None else None
    client = getattr(getattr(app, "state", None), "commerce_client", None)
    if not isinstance(client, CommerceApiClient):
        raise CommerceAPIUnavailableError()
    return await client.request(method, path, token=auth.token, params=params, json=json_body)


def error_result(error: MCPError) -> CallToolResult:
    error_payload: dict[str, Any] = {"code": error.code, "message": error.message}
    if error.upstream_code:
        error_payload["backend_code"] = error.upstream_code
    if error.upstream_status is not None:
        error_payload["upstream_status"] = error.upstream_status
    if error.retry_after is not None:
        error_payload["retry_after"] = error.retry_after
    payload = {"error": error_payload}
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structured_content=payload,
        is_error=True,
    )


def validation_error_result(message: str) -> CallToolResult:
    return error_result(ValidationError(message))


def validate_identifier(value: str, kind: str) -> str:
    if not isinstance(value, str) or not IDENTIFIER_PATTERN.fullmatch(value):
        raise ValidationError(f"Invalid {kind} ID. Use an ID returned by the discovery tools.")
    return quote(value, safe="")


def validate_uuid(value: str, kind: str) -> str:
    if not isinstance(value, str) or not UUID_PATTERN.fullmatch(value):
        raise ValidationError(f"Invalid {kind} ID. Use the exact ID returned by the previous tool.")
    return value.lower()


def clean_params(values: dict[str, Any]) -> dict[str, Any]:
    params: dict[str, Any] = {}
    for key, value in values.items():
        if value is None:
            continue
        if isinstance(value, Decimal):
            params[key] = format(value, "f")
        elif isinstance(value, bool):
            params[key] = "true" if value else "false"
        elif isinstance(value, (list, tuple)):
            if value:
                params[key] = list(value)
        else:
            params[key] = value
    return params


def require_object(response: CommerceResponse) -> dict[str, Any]:
    if not isinstance(response.data, dict):
        raise UnexpectedUpstreamResponseError(upstream_status=response.status_code)
    return response.data
