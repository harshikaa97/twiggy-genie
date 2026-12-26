# Twiggy Genie MCP server

Standalone MCP service built with the official Python MCP SDK (`mcp==2.4.1`).
It exposes a stateless Streamable HTTP endpoint at `/mcp` and a public
`GET /health` endpoint. It does not access PostgreSQL directly and contains no
Commerce API business logic.

## Configuration

Copy `.env.example` to `.env` in `mcp_server` (never commit `.env`). Environment
variables override the file.

| Variable | Default | Notes |
| --- | --- | --- |
| `MCP_HOST` | `127.0.0.1` | Bind host |
| `MCP_PORT` | `8001` | Bind port, 1-65535 |
| `COMMERCE_API_BASE_URL` | `http://localhost:8000` | Base URL for the Commerce API |
| `COMMERCE_API_TIMEOUT_SECONDS` | `10` | Positive finite number |
| `APP_ENV` | `development` | Environment label |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL` |

## Authentication architecture

- Every `/mcp` HTTP request needs `Authorization: Bearer <access_token>`.
  This includes initialization, discovery and tool calls. Each request is
  checked independently because the transport is stateless.
- `GET /health` stays public. It does not need authentication or a running
  Commerce API.
- The MCP service does not decode or store JWT signing keys. It validates the
  token through the existing Commerce API endpoint `GET /api/auth/me`. That
  endpoint verifies the HS256 signature, required claims and expiry, and loads
  the user. Invalid, expired and unknown-user tokens return `401`.
- Validation uses a small ASGI middleware. The official MCP SDK auth layer is
  built for OAuth protected-resource flows with issuer and resource metadata.
  The existing Commerce API uses its own bearer tokens and identity endpoint,
  so the SDK OAuth flow is not compatible. This service does not implement or
  claim MCP OAuth discovery or authorization-server support.
- Missing, malformed or empty bearer headers fail before any upstream call.
  Responses are `401` with a `WWW-Authenticate` header:
  - Missing header: `WWW-Authenticate: Bearer`, code `authentication_required`.
  - Malformed header or invalid/expired token:
    `WWW-Authenticate: Bearer error="invalid_token"`, code `invalid_token`.
  - Authentication service timeout returns `504`; an unavailable service
    returns `503`; an unexpected identity response returns `502`.
- The authenticated user ID and raw bearer token live only in the current
  request scope (`request.state.auth`). Tools read them with
  `app.core.auth.current_auth(context)`. There is no global or shared user
  state. The token is hidden from object representations and is never logged
  or returned to MCP clients.
- Tools must never accept a user ID or access token as a tool argument. Tools
  must not use a shared service account.

## Commerce API client

`app/clients/commerce.py` provides `CommerceApiClient`, an asynchronous HTTPX
client:

- Built from `COMMERCE_API_BASE_URL` and `COMMERCE_API_TIMEOUT_SECONDS`.
- Supports `GET`, `POST`, `PUT`, `PATCH` and `DELETE`, query parameters and
  JSON bodies.
- Accepts the bearer token for each call and sets `Authorization` only on that
  request. The shared HTTPX client has no authentication headers.
- Disables redirect following, so tokens are never forwarded to another host.
- Opens in the application lifespan and closes during shutdown.
- Makes one attempt per call. It does not retry operations, including
  non-idempotent POST requests.
- Accepts only relative API paths. Absolute URLs and unsafe paths are rejected.
- Maps upstream failures to structured exceptions in `app/core/errors.py`:
  authentication, authorization, not found, validation, conflict, rate
  limiting, timeout, unavailable and unexpected response. Safe upstream error
  codes and messages are kept when present. Stack traces, raw bodies and
  credentials are never returned to clients.

## Windows PowerShell: install

Run from the repository root:

```powershell
Set-Location mcp_server
if (!(Test-Path .env)) { Copy-Item .env.example .env }
..\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

## Windows PowerShell: start

Start the Commerce API first (see the root README). Then, from the
`mcp_server` directory:

```powershell
..\.venv\Scripts\python.exe -m app.main
```

The command uses `MCP_HOST` and `MCP_PORT`. Alternatively, run Uvicorn directly:

```powershell
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Public health check from a second PowerShell terminal:

```powershell
Invoke-RestMethod http://127.0.0.1:8001/health
```

## Windows PowerShell: get a Commerce API token

The Commerce API needs a migrated PostgreSQL database for these endpoints.
Start it on `http://127.0.0.1:8000` as described in the root README.

Option 1: create a new account with signup:

```powershell
$api = 'http://127.0.0.1:8000/api'
$signup = @{
    email = "mcp-$([guid]::NewGuid())@example.com"
    password = 'use-a-long-password-123'
    name = 'MCP User'
    city = 'Pune'
    diet = 'veg'
    allergens = @()
} | ConvertTo-Json
$token = (Invoke-RestMethod -Method Post -Uri "$api/auth/signup" -ContentType 'application/json' -Body $signup).access_token
```

Option 2: log in with an existing account:

```powershell
$api = 'http://127.0.0.1:8000/api'
$login = @{
    email = 'user@example.com'
    password = 'your-existing-password'
} | ConvertTo-Json
$token = (Invoke-RestMethod -Method Post -Uri "$api/auth/login" -ContentType 'application/json' -Body $login).access_token
```

Option 3: request an evaluation token:

```powershell
$api = 'http://127.0.0.1:8000/api'
$request = @{
    city = 'Pune'
    diet = 'veg'
    allergens = @()
    budget = 500
} | ConvertTo-Json
$token = (Invoke-RestMethod -Method Post -Uri "$api/eval/token" -ContentType 'application/json' -Body $request).token
```

Do not print or commit tokens.

## Windows PowerShell: authenticated MCP request

Use the token from the previous section. This example initializes the stateless
MCP endpoint:

```powershell
$headers = @{
    Authorization = "Bearer $token"
    Accept = 'application/json, text/event-stream'
}
$body = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"powershell","version":"1.0"}}}'
Invoke-WebRequest -Method Post -Uri 'http://127.0.0.1:8001/mcp' -Headers $headers -ContentType 'application/json' -Body $body | Select-Object -ExpandProperty Content
```

The response contains `serverInfo.name` `Twiggy Genie MCP`. Each new request
needs the header again. A request without it returns `401`. For example, tool
discovery and the diagnostic call:

```powershell
$listBody = '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
Invoke-WebRequest -Method Post -Uri 'http://127.0.0.1:8001/mcp' -Headers $headers -ContentType 'application/json' -Body $listBody | Select-Object -ExpandProperty Content

$callBody = '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"twiggy_ping","arguments":{}}}'
Invoke-WebRequest -Method Post -Uri 'http://127.0.0.1:8001/mcp' -Headers $headers -ContentType 'application/json' -Body $callBody | Select-Object -ExpandProperty Content
```

Remove the token from the PowerShell session when finished:

```powershell
Remove-Variable token
```

## Windows PowerShell: test and lint

From the `mcp_server` directory:

```powershell
..\.venv\Scripts\python.exe -m pytest
..\.venv\Scripts\ruff.exe check .
..\.venv\Scripts\ruff.exe format --check .
```

Tests use in-process ASGI and mock HTTP transports. They do not need a
database, a running Commerce API or a network port.

## Docker

Build from the repository root:

```powershell
docker build -f mcp_server/Dockerfile -t twiggy-genie-mcp .
docker run --rm -p 8001:8001 twiggy-genie-mcp
```

The image sets `MCP_HOST=0.0.0.0` and `MCP_PORT=8001` and exposes port 8001.
Set `COMMERCE_API_BASE_URL` to an address the container can reach.

## Security guarantees and limitations

Guarantees in this implementation:

- `/mcp` rejects missing, malformed, empty, invalid and expired tokens.
- Authentication is checked independently on every `/mcp` request.
- User identity and token are request-scoped, with no cross-user sharing.
- Tokens are set per upstream request and are not added to shared client
  headers.
- Redirects are not followed, and non-idempotent requests are not retried.
- `/health` is public and does not call the Commerce API.
- Error responses contain no stack traces, database errors, raw credentials or
  internal configuration.

Limitations:

- Token validation depends on the Commerce API being reachable. There is no
  local signature check, token cache or offline validation.
- Token revocation and refresh are not implemented, matching the current
  Commerce API. A token stays valid until expiry.
- This is bearer authentication only. It is not full MCP OAuth and provides no
  OAuth discovery, authorization server, scopes or dynamic client
  registration.
- Transport encryption and access logs are deployment responsibilities. Use
  HTTPS and keep proxy access logs free of `Authorization` headers.
- Only `twiggy_ping` is registered. Restaurant, menu, profile, cart and order
  tools belong to later tasks.
