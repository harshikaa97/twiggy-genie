import re
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

from app.core.errors import (
    AuthenticationError,
    AuthorizationError,
    CommerceAPITimeoutError,
    CommerceAPIUnavailableError,
    ConflictError,
    MCPError,
    RateLimitError,
    ResourceNotFoundError,
    UnexpectedUpstreamResponseError,
    ValidationError,
)

HTTPMethod = Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
_SAFE_CODE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_SAFE_TOKEN = re.compile(r"^[\x21-\x7e]+$")


@dataclass(frozen=True)
class CommerceResponse:
    status_code: int
    data: Any


def _validate_path(path: str, base_url: str) -> None:
    if (
        not isinstance(path, str)
        or not path.startswith("/")
        or path.startswith("//")
        or "://" in path
        or any(character in path for character in "\\#?")
        or any(
            character.isspace() or ord(character) < 32 or ord(character) == 127
            for character in path
        )
        or any(segment in {".", ".."} for segment in path.split("/"))
    ):
        raise ValueError("Commerce API path must be a safe relative path")
    base = urlsplit(base_url)
    full = urlsplit(f"{base_url}{path}")
    if full.scheme != base.scheme or full.netloc != base.netloc:
        raise ValueError("Commerce API path must stay on the configured base URL")


def _validate_token(token: str) -> None:
    if not isinstance(token, str) or not token or not _SAFE_TOKEN.fullmatch(token):
        raise AuthenticationError("Bearer token is missing or invalid.")


def _safe_error_details(response: httpx.Response) -> tuple[str | None, str | None]:
    try:
        payload = response.json()
    except ValueError:
        return None, None
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return None, None
    code = error.get("code")
    if not isinstance(code, str) or not _SAFE_CODE.fullmatch(code):
        code = None
    message = error.get("message")
    if isinstance(message, str):
        message = message.strip()
        if (
            not message
            or len(message) > 200
            or any(ord(character) < 32 or ord(character) == 127 for character in message)
        ):
            message = None
    else:
        message = None
    return code, message


def _retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("retry-after")
    if raw is None:
        return None
    try:
        value = float(raw.strip())
    except ValueError:
        return None
    return value if value >= 0 and value != float("inf") else None


def _error_from_response(response: httpx.Response) -> MCPError:
    status = response.status_code
    code, message = _safe_error_details(response)
    if status in {400, 422}:
        return ValidationError(message, upstream_status=status, upstream_code=code)
    if status == 401:
        return AuthenticationError(message, upstream_status=status, upstream_code=code)
    if status == 403:
        return AuthorizationError(message, upstream_status=status, upstream_code=code)
    if status == 404:
        return ResourceNotFoundError(message, upstream_status=status, upstream_code=code)
    if status == 409:
        return ConflictError(message, upstream_status=status, upstream_code=code)
    if status == 429:
        return RateLimitError(
            message,
            upstream_status=status,
            upstream_code=code,
            retry_after=_retry_after(response),
        )
    if status >= 500:
        return CommerceAPIUnavailableError(upstream_status=status)
    return UnexpectedUpstreamResponseError(upstream_status=status)


class CommerceApiClient:
    """Asynchronous Commerce API client with request-specific bearer tokens."""

    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = httpx.Timeout(timeout_seconds)
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    @property
    def is_closed(self) -> bool:
        return self._client is None or self._client.is_closed

    async def start(self) -> None:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self._timeout,
                follow_redirects=False,
                transport=self._transport,
                headers={"Accept": "application/json"},
            )

    async def aclose(self) -> None:
        if self._client is not None:
            client = self._client
            self._client = None
            await client.aclose()

    async def __aenter__(self) -> "CommerceApiClient":
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        await self.aclose()

    async def request(
        self,
        method: HTTPMethod,
        path: str,
        *,
        token: str,
        params: dict[str, Any] | None = None,
        json: Any | None = None,
        timeout: float | None = None,
    ) -> CommerceResponse:
        normalized_method = method.upper()
        if normalized_method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
            raise ValueError("Unsupported HTTP method")
        _validate_token(token)
        _validate_path(path, self._base_url)
        if self._client is None:
            raise CommerceAPIUnavailableError("Commerce API client is not started.")

        headers = {"Authorization": f"Bearer {token}"}
        try:
            response = await self._client.request(
                normalized_method,
                f"{self._base_url}{path}",
                params=params,
                json=json,
                headers=headers,
                timeout=timeout if timeout is not None else self._timeout,
            )
        except httpx.TimeoutException:
            raise CommerceAPITimeoutError() from None
        except httpx.RequestError:
            raise CommerceAPIUnavailableError() from None

        if not 200 <= response.status_code < 300:
            raise _error_from_response(response)

        if response.status_code == 204 or not response.content:
            return CommerceResponse(status_code=response.status_code, data=None)
        try:
            data = response.json()
        except ValueError:
            raise UnexpectedUpstreamResponseError(upstream_status=response.status_code) from None
        return CommerceResponse(status_code=response.status_code, data=data)

    async def get(
        self,
        path: str,
        *,
        token: str,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> CommerceResponse:
        return await self.request("GET", path, token=token, params=params, timeout=timeout)

    async def post(
        self,
        path: str,
        *,
        token: str,
        json: Any | None = None,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> CommerceResponse:
        return await self.request(
            "POST", path, token=token, json=json, params=params, timeout=timeout
        )

    async def put(
        self,
        path: str,
        *,
        token: str,
        json: Any | None = None,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> CommerceResponse:
        return await self.request(
            "PUT", path, token=token, json=json, params=params, timeout=timeout
        )

    async def patch(
        self,
        path: str,
        *,
        token: str,
        json: Any | None = None,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> CommerceResponse:
        return await self.request(
            "PATCH", path, token=token, json=json, params=params, timeout=timeout
        )

    async def delete(
        self,
        path: str,
        *,
        token: str,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> CommerceResponse:
        return await self.request("DELETE", path, token=token, params=params, timeout=timeout)
