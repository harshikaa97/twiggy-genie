"""Structured, safe exceptions for the MCP service."""


class MCPError(Exception):
    code = "mcp_error"
    default_message = "An error occurred."
    status_code = 500

    def __init__(
        self,
        message: str | None = None,
        *,
        upstream_status: int | None = None,
        upstream_code: str | None = None,
        retry_after: float | None = None,
    ) -> None:
        self.message = message or self.default_message
        self.upstream_status = upstream_status
        self.upstream_code = upstream_code
        self.retry_after = retry_after
        super().__init__(self.message)


class AuthenticationError(MCPError):
    code = "authentication_failed"
    default_message = "Authentication failed."
    status_code = 401


class AuthorizationError(MCPError):
    code = "authorization_failed"
    default_message = "You are not allowed to perform this action."
    status_code = 403


class ResourceNotFoundError(MCPError):
    code = "resource_not_found"
    default_message = "Resource not found."
    status_code = 404


class ValidationError(MCPError):
    code = "validation_failed"
    default_message = "The request is invalid."
    status_code = 422


class ConflictError(MCPError):
    code = "conflict"
    default_message = "The request conflicts with the current state."
    status_code = 409


class ConfirmationRequiredError(MCPError):
    code = "confirmation_required"
    default_message = "Explicit user confirmation is required for this change."
    status_code = 409


class OrderPlacementDisabledError(MCPError):
    code = "order_placement_disabled"
    default_message = (
        "Order placement is disabled by configuration until the trusted user-confirmation "
        "boundary is available."
    )
    status_code = 503


class RateLimitError(MCPError):
    code = "rate_limited"
    default_message = "Too many requests. Try again later."
    status_code = 429


class CommerceAPITimeoutError(MCPError):
    code = "commerce_api_timeout"
    default_message = "The Commerce API timed out."
    status_code = 504


class CommerceAPIUnavailableError(MCPError):
    code = "commerce_api_unavailable"
    default_message = "The Commerce API is unavailable."
    status_code = 503


class UnexpectedUpstreamResponseError(MCPError):
    code = "unexpected_upstream_response"
    default_message = "The Commerce API returned an unexpected response."
    status_code = 502
