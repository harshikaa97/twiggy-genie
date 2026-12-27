# Twiggy Genie

Twiggy Genie is an AI food-ordering platform for Indian cities. It combines:

- A Next.js web app with an authenticated chat assistant ("Genie").
- A FastAPI Commerce API that owns accounts, profiles, catalogue discovery, cart, budgets, checkout, confirmations and simulated order tracking.
- A standalone MCP server that exposes 18 authenticated tools to the assistant.
- A PostgreSQL database managed by Alembic migrations.

The assistant uses an OpenAI-compatible LLM. All food, cart and order rules stay in the Commerce API. Deterministic guardrails enforce diet, allergen, availability, budget, confirmation and ownership rules without an LLM.

> **Status note:** The repository is under active work for a competition submission. The production chat integration is being debugged. This document describes the code that is present in the repository now. It does not claim that the deployment is fully working.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the architecture diagram and design boundaries.

---

## Three-layer architecture

| Layer | Path | Technology | Role |
| --- | --- | --- | --- |
| Frontend / agent | `frontend/` | Next.js 15, React 19, TypeScript, Tailwind CSS, Vitest | Login, signup, profile, chat workspace, cart, trusted checkout, order history and tracking. The chat route runs the LLM tool-calling loop and talks to the MCP server. |
| MCP server | `mcp_server/` | Python, official MCP SDK (`mcp==2.4.1`), Streamable HTTP, HTTPX | Thin authenticated bridge. Validates bearer tokens through `GET /api/auth/me` and forwards tool calls to the Commerce API. It has no database access and no business rules. |
| Commerce API | `backend/` | Python 3.13, FastAPI, SQLAlchemy 2, psycopg 3, Alembic, Pydantic, PyJWT, pwdlib/Argon2 | Source of truth for identity, catalogue, cart, budgets, previews, confirmations, orders, simulated tracking, guardrails and conversation storage. |

A trust boundary splits checkout: model-facing MCP tools cannot confirm or place orders. Only trusted Next.js server routes (`/api/checkout/preview`, `/api/checkout/confirm`, `/api/checkout/place`) call the Commerce API confirmation and placement endpoints after an explicit user action in the UI. The confirmation token stays in an httpOnly cookie and never enters model context.

---

## Technology stack

- **Backend:** Python 3.13, FastAPI 0.168.4, Pydantic 2.14.4, pydantic-settings 2.16.4, SQLAlchemy 2.0.59, psycopg 3.3.10, Alembic 1.20.1, PyJWT 2.15.1, pwdlib (Argon2), Uvicorn 0.58.0.
- **MCP server:** `mcp==2.4.1`, Starlette/Uvicorn, HTTPX, Pydantic Settings.
- **Frontend:** Next.js ^15.1.3, React ^19, TypeScript ^5.7, Tailwind CSS ^3.4, `@modelcontextprotocol/sdk` ^1.32.3, AJV, react-markdown, Vitest ^5.
- **Database:** PostgreSQL (production and tests). SQLite is used by some offline backend tests only.
- **Deployment:** Backend and MCP server each have a provider-neutral Dockerfile. The frontend is a standard Next.js app.

---

## Repository layout

```text
backend/            FastAPI Commerce API, guardrails, services, repositories, migrations, tests
mcp_server/         Standalone authenticated MCP service, tests, Dockerfile, smoke script
frontend/           Next.js app, API routes, agent orchestrator, MCP client, UI, tests
docs/               Trusted checkout contract, dataset audit
dataset/            Canonical catalogue JSON (gitignored; do not redistribute without rights)
Dockerfile          Backend container image
ARCHITECTURE.md     Architecture diagram and design details
```

---

## Local setup

### Prerequisites

- Python 3.13 and a virtual environment at `.venv` in the repository root.
- Node.js and npm for the frontend.
- A PostgreSQL database for the Commerce API. `GET /health` works without a database.

### 1. Commerce API

From the repository root in PowerShell:

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt
Set-Location backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --no-access-log
```

Check health at `http://127.0.0.1:8000/health`.

For migrations, set `DATABASE_URL` in the root `.env` to a PostgreSQL URL, then from `backend/`:

```powershell
..\.venv\Scripts\python.exe -m alembic upgrade head
```

Load the catalogue after validating it and after approving the database target:

```powershell
..\.venv\Scripts\python.exe -m scripts.seed_catalogue --dry-run
..\.venv\Scripts\python.exe -m scripts.seed_catalogue
..\.venv\Scripts\python.exe -m scripts.verify_catalogue
```

The dataset files belong at `dataset/restaurants.json` and `dataset/dishes.json`. The raw files are gitignored. The canonical v1 dataset contains 120 restaurants, 3,000 dishes, 3,133 dish-allergen links and 875 dishes with an explicit empty allergen array.

### 2. MCP server

From the repository root in PowerShell:

```powershell
if (!(Test-Path mcp_server\.env)) { Copy-Item mcp_server\.env.example mcp_server\.env }
Set-Location mcp_server
..\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
..\.venv\Scripts\python.exe -m app.main
```

Check health at `http://127.0.0.1:8001/health`. Set `COMMERCE_API_BASE_URL` to the running Commerce API.

### 3. Frontend

From the repository root:

```powershell
Set-Location frontend
npm install
if (!(Test-Path .env.local)) { Copy-Item .env.example .env.local }
npm run dev
```

Open `http://localhost:3000`. Edit `frontend/.env.local` with real server-side values. Never prefix secrets with `NEXT_PUBLIC_`.

---

## Environment variables

Copy the matching `.env.example` file. Do not commit `.env`, `.env.local` or any secret. Environment variables override file values.

### Backend (`backend/` reads the root `.env`)

| Variable | Default / sample | Purpose |
| --- | --- | --- |
| `APP_ENV` | `development` | Environment name. Non-development/test enables strict production checks. |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`. |
| `DATABASE_URL` | `postgresql+psycopg://localhost/twiggy_genie` | PostgreSQL connection URL. The localhost default is rejected outside development/test. |
| `JWT_SECRET_KEY` | empty | Private random signing key, at least 32 bytes. Required outside development/test. Use the same value for all workers. |
| `JWT_ALGORITHM` | `HS256` | Only `HS256` is supported. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | Positive integer token lifetime. |
| `CORS_ORIGINS` | `["http://localhost:3000"]` | JSON array, single origin, or comma-separated origins. Wildcards are rejected in production. |
| `EVALUATION_TOKENS_ENABLED` | `true` | Enables or disables `POST /api/eval/token`. |
| `CONFIRMATION_TTL_SECONDS` | `300` | Preview and confirmation lifetime. |
| `DEFAULT_BUDGET` | `500` | Profile default budget in INR (soft warning threshold). |
| `DELIVERY_SPEED_KMPH` | `25` | Simulated travel speed. |
| `DELIVERY_ROAD_FACTOR` | `1.3` | Road distance multiplier over Haversine distance. |
| `ORDER_SIMULATION_INTERVAL_SECONDS` | `30` | Seconds per simulated delivery stage. |
| `ORDER_SIMULATION_DEMO_MODE` | `false` | One-second stage interval when true. |
| `ORDER_SIMULATION_FAST_DEMO` | unset | Alternative one-second demo flag. |

### MCP server (`mcp_server/.env`)

| Variable | Default | Purpose |
| --- | --- | --- |
| `APP_ENV` | `development` | Environment label. |
| `LOG_LEVEL` | `INFO` | Log level. |
| `MCP_HOST` | `127.0.0.1` | Bind host. The image sets `0.0.0.0`. |
| `MCP_PORT` | `8001` | Bind port. |
| `COMMERCE_API_BASE_URL` | `http://localhost:8000` | Commerce API origin for upstream calls. |
| `COMMERCE_API_TIMEOUT_SECONDS` | `10` | Upstream timeout. |
| `ORDER_PLACEMENT_ENABLED` | `false` | Compatibility gate only. `false` makes model-facing `place_order` return `order_placement_disabled`; `true` still returns `confirmation_required`. It never grants consent. |

### Frontend (`frontend/.env.local`, server-only)

| Variable | Purpose |
| --- | --- |
| `COMMERCE_API_BASE_URL` | Commerce API origin without `/api`. The template shows the Render URL pattern. |
| `APP_ORIGIN` | Public origin of the Next.js app. Required in production for CSRF origin checks. Must be HTTPS in production. |
| `MCP_SERVER_URL` | MCP Streamable HTTP endpoint ending in `/mcp`. Required in production. |
| `LLM_API_KEY` | Server-side key for the OpenAI-compatible provider. |
| `LLM_BASE_URL` | HTTPS base URL for the provider; `/chat/completions` is appended. |
| `LLM_MODEL` | Provider model name. |
| `LLM_REQUEST_TIMEOUT_MS` | LLM call timeout, default 30000. |
| `MCP_REQUEST_TIMEOUT_MS` | MCP request timeout, default 45000. |
| `AGENT_TOTAL_TIMEOUT_MS` | Total agent turn timeout, default 90000. |
| `AGENT_MAX_ITERATIONS` | Maximum LLM iterations, default 5. |
| `AGENT_MAX_TOOL_CALLS` | Maximum tool calls per turn, default 8. |

---

## Commerce API endpoints

Base prefix is `/api`. All routes except `/health`, signup, login and `POST /api/eval/token` need `Authorization: Bearer <access_token>`.

### System and authentication

| Endpoint | Auth | Result |
| --- | --- | --- |
| `GET /health` | Public | Liveness only; returns status, app name and environment. Does not check the database. |
| `POST /api/auth/signup` | Public | 201 with `access_token` and `token_type`. Creates user and profile in one transaction. |
| `POST /api/auth/login` | Public | 200 with `access_token` and `token_type`. |
| `GET /api/auth/me` | Bearer | Own UUID and normalized email. |
| `GET /api/profile` | Bearer | Current profile. |
| `PATCH /api/profile` | Bearer | Updates only supplied fields. Address/city change clears coordinates unless a pair is supplied. |
| `POST /api/eval/token` | Public | 200 with exactly `{"token":"..."}` for a new evaluation user. |

### Discovery (profile-scoped)

| Endpoint | Result |
| --- | --- |
| `GET /api/restaurants` | Filter by `q`, `cuisine`, `min_restaurant_rating`, `min_dish_rating`, `max_price`, `max_prep_minutes`, `max_eta_minutes`, `max_distance_km`, `is_open`, `diet`, `jain_friendly`, `excluded_allergens`, `sort` (`rating`, `name`, `eta`, `distance`), `page`, `page_size`. |
| `GET /api/restaurants/{restaurant_id}` | Restaurant details and minimum delivery estimate. |
| `GET /api/restaurants/{restaurant_id}/menu` | Filter by `q`, `diet`, `jain_friendly`, `excluded_allergens`, `min_dish_rating`, `max_price`, `max_prep_minutes`, `max_eta_minutes`, `max_distance_km`, `sort` (`rating`, `name`, `price`, `prep`, `eta`), `page`, `page_size`. |
| `GET /api/dishes/{dish_id}` | Dish details for a compatible dish in the profile city. |

Pagination uses `page` (one-based) and `page_size` (default 20, maximum 100). Profile city, diet and allergens are always enforced. Query filters can only narrow them.

### Cart and checkout

| Endpoint | Result |
| --- | --- |
| `GET /api/cart` | Current active cart, items, totals and hard budget. |
| `POST /api/cart/items` | Add item `{dish_id, quantity}`. Quantity 1-50. Same dish sets quantity. |
| `PATCH /api/cart/items/{item_id}` | Update quantity `{quantity}`. |
| `DELETE /api/cart/items/{item_id}` | Remove one item. |
| `DELETE /api/cart` | Clear active cart. |
| `PUT /api/cart/budget` | Set or clear hard budget `{hard_budget: Decimal\|null}`. |
| `POST /api/orders/preview` | Create authoritative checkout preview. No body. |
| `POST /api/orders/confirm` | Confirm a stage `{preview_id, stage, confirmed}`. `stage` is `ordinary` or `high_value`. |
| `POST /api/orders` | Place order `{confirmation_token}`. 201 on success. |
| `GET /api/orders` | Paginated order history. |
| `GET /api/orders/{order_id}` | Order details. |
| `GET /api/orders/{order_id}/tracking` | Simulated tracking payload. |

Order status lifecycle: `PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED`. `CANCELLED` and `DELIVERED` are terminal. Status is derived at read time from `placed_at` and the configured interval. No background worker exists.

### Conversations (Genie chat history)

| Endpoint | Result |
| --- | --- |
| `POST /api/conversations` | Create a conversation. |
| `GET /api/conversations` | List the caller's conversations. |
| `GET /api/conversations/{conversation_id}` | Conversation messages. |
| `POST /api/conversations/{conversation_id}/turns` | Append a turn. Sensitive keys are filtered before storage. |

---

## MCP tools and authentication

The MCP server exposes stateless Streamable HTTP at `/mcp` and a public `GET /health`. Every `/mcp` request, including initialize, `tools/list` and `tools/call`, needs:

```text
Authorization: Bearer <commerce-access-token>
Accept: application/json, text/event-stream
```

Authentication steps:

1. The MCP server reads the bearer header.
2. It calls `GET /api/auth/me` on the Commerce API with that token.
3. The Commerce API verifies the HS256 signature, claims and expiry.
4. The user ID and token are stored only in the request scope for that request.
5. Tools forward the same token to the Commerce API. No tool accepts a user ID or token argument.

Missing headers return `401` with `WWW-Authenticate: Bearer` and code `authentication_required`. Invalid or expired tokens return `401` with `WWW-Authenticate: Bearer error="invalid_token"` and code `invalid_token`. Upstream timeouts return `504`, upstream unavailability returns `503`, and unexpected identity responses return `502`. This is bearer authentication only. It is not MCP OAuth.

### Tools (18 total)

| Tool | Type | Commerce API endpoint |
| --- | --- | --- |
| `twiggy_ping` | Read-only diagnostic | None |
| `get_profile` | Read-only | `GET /api/profile` |
| `update_profile` | Write; sensitive changes blocked | `GET /api/profile`, `PATCH /api/profile` |
| `search_restaurants` | Read-only | `GET /api/restaurants` |
| `get_restaurant` | Read-only | `GET /api/restaurants/{restaurant_id}` |
| `get_restaurant_menu` | Read-only | `GET /api/restaurants/{restaurant_id}/menu` |
| `get_dish` | Read-only | `GET /api/dishes/{dish_id}` |
| `get_cart` | Read-only | `GET /api/cart` |
| `add_to_cart` | Cart write | `POST /api/cart/items` |
| `update_cart_item` | Cart write | `PATCH /api/cart/items/{item_id}` |
| `remove_cart_item` | Destructive write | `DELETE /api/cart/items/{item_id}` |
| `clear_cart` | Destructive write | `DELETE /api/cart` |
| `set_cart_budget` | Set or tighten only | `GET /api/cart`, `PUT /api/cart/budget` |
| `preview_order` | Checkout preview write | `POST /api/orders/preview` |
| `confirm_order` | Boundary; always fails closed | None |
| `place_order` | Boundary; always fails closed | None |
| `get_order_status` | Read-only | `GET /api/orders/{order_id}/tracking` |
| `list_orders` | Read-only | `GET /api/orders` |

Allowed tools forward to the Commerce API and return its JSON. Failures return `isError: true` with structured content such as:

```json
{"error":{"code":"resource_not_found","message":"Resource not found.","backend_code":"http_error","upstream_status":404}}
```

Safe backend codes are preserved for 4xx responses. 5xx details are hidden. No tool response contains a confirmation token or raw bearer token. See [mcp_server/README.md](mcp_server/README.md) for full argument schemas, units and examples.

---

## How to obtain a test token from `POST /api/eval/token`

The endpoint is public while `EVALUATION_TOKENS_ENABLED=true`. It creates a new persistent user with a fresh UUID-based internal email, a random password and a profile with no delivery address. The profile uses city-centre coordinates. The response contains only the bearer token.

Request body fields (extra fields are rejected):

| Field | Type | Notes |
| --- | --- | --- |
| `city` | string | `Bengaluru`, `Chennai`, `Delhi`, `Hyderabad`, `Mumbai` or `Pune`. |
| `diet` | string | `veg`, `jain`, `eggetarian` or `nonveg`. |
| `allergens` | array | Explicit list; empty array is valid. Canonical: `dairy`, `egg`, `gluten`, `peanut`, `shellfish`, `soy`, `tree_nut`. Aliases are normalized. |
| `budget` | number | Optional default budget in INR, default 500. Non-negative, at most two decimals. |

Example (PowerShell):

```powershell
$api = 'http://127.0.0.1:8000/api'
$body = @{
    city       = 'Pune'
    diet       = 'veg'
    allergens  = @()
    budget     = 500
} | ConvertTo-Json
$token = (Invoke-RestMethod -Method Post -Uri "$api/eval/token" -ContentType 'application/json' -Body $body).token
```

Example (curl, Git Bash):

```bash
curl -s -X POST http://127.0.0.1:8000/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"city":"Pune","diet":"veg","allergens":[],"budget":500}'
```

Response:

```json
{"token":"<bearer-token>"}
```

Do not print, log or commit the token. If `EVALUATION_TOKENS_ENABLED=false`, the route returns 404. Tokens expire after `ACCESS_TOKEN_EXPIRE_MINUTES`, but accounts persist. Secret rotation invalidates all outstanding tokens.

---

## How to connect a real MCP client

The server implements Streamable HTTP transport without sessions. Each request must carry its own bearer header. Redirects are not followed, so clients must use the direct `/mcp` URL.

### Client configuration

Use a client that supports MCP Streamable HTTP and per-request headers. A typical server entry looks like this (field names depend on your client):

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "type": "streamable-http",
      "url": "https://<your-mcp-host>/mcp",
      "headers": {
        "Authorization": "Bearer <commerce-access-token>"
      }
    }
  }
}
```

For local runs, use `http://127.0.0.1:8001/mcp`. Do not commit a real token in a client configuration file.

### Raw HTTP check (PowerShell)

```powershell
$headers = @{
    Authorization = "Bearer $token"
    Accept        = 'application/json, text/event-stream'
}
$initBody = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"powershell","version":"1.0"}}}'
Invoke-WebRequest -Method Post -Uri 'http://127.0.0.1:8001/mcp' -Headers $headers -ContentType 'application/json' -Body $initBody | Select-Object -ExpandProperty Content

$listBody = '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
Invoke-WebRequest -Method Post -Uri 'http://127.0.0.1:8001/mcp' -Headers $headers -ContentType 'application/json' -Body $listBody | Select-Object -ExpandProperty Content

$profileBody = '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"get_profile","arguments":{}}}'
Invoke-WebRequest -Method Post -Uri 'http://127.0.0.1:8001/mcp' -Headers $headers -ContentType 'application/json' -Body $profileBody | Select-Object -ExpandProperty Content
```

The MCP server must be able to reach `COMMERCE_API_BASE_URL`. A token is valid only with the same `JWT_SECRET_KEY` as the Commerce API that issued it.

### Frontend as MCP client

`frontend/src/lib/agent/mcp-client.ts` uses `@modelcontextprotocol/sdk` with `StreamableHTTPClientTransport`. It sends the user's session bearer token on every request, disables redirects and reconnection retries, and lists tools once per chat turn.

---

## Confirmation ID mechanism

Checkout uses preview records and single-use confirmation tokens.

1. `POST /api/orders/preview` validates the current cart and stores a preview with `preview_id`, cart version, snapshot hash, total, required stages and expiry (`CONFIRMATION_TTL_SECONDS`).
2. `POST /api/orders/confirm` with `{preview_id, stage, confirmed: true}`:
   - Totals at or below INR 2000.00 need `stage: "ordinary"` and return `confirmation_token`.
   - Totals strictly above INR 2000.00 need `ordinary` first (returns `next_stage: "high_value"` and no token), then `high_value` (returns the token).
3. `POST /api/orders` with `{confirmation_token}` places the order. Placement validates ownership, expiry, consumption, preview binding, cart version, snapshot, total, stage, hard budget and cart guardrails inside one transaction. It consumes the token, marks the cart ordered and creates immutable order items atomically. Unique constraints on `cart_id` and `confirmation_id` prevent duplicate orders.

Rejection codes include `CONFIRMATION_REQUIRED`, `CONFIRMATION_EXPIRED`, `CONFIRMATION_ALREADY_USED`, `CONFIRMATION_STALE`, `CONFIRMATION_SNAPSHOT_MISMATCH`, `CONFIRMATION_TOTAL_MISMATCH`, `ADDITIONAL_CONFIRMATION_REQUIRED` and `CONFIRMATION_NOT_FOUND`.

The model-facing MCP tools `confirm_order` and `place_order` always fail closed and call no backend endpoint. The trusted Next.js routes perform confirmation and placement after a user action in the checkout UI. The confirmation token is set in an httpOnly cookie (`twiggy_checkout_confirmation`) by `/api/checkout/confirm` and read server-side by `/api/checkout/place`. It is never returned to the browser as JSON and never enters model context.

---

## Deterministic guardrails

`backend/app/guardrails/` is the single policy layer. It uses structured fields and Decimal math. It has no LLM, natural-language matching, external API or agent dependency. Discovery reuses the same diet and allergen rule definitions for SQL filtering; parity tests compare SQL and in-memory results.

- **Diet:** `veg` accepts veg; `jain` accepts Jain-friendly veg; `eggetarian` accepts veg and egg; `nonveg` accepts veg, egg and nonveg. Invalid or missing profile diet fails closed and never defaults to nonveg. Request filters can only narrow.
- **Allergens:** Seven canonical tokens. Effective exclusions are profile allergens plus extra exclusions. Unknown, null or malformed allergen data fails closed. Vegetarian or Jain labels never imply allergen safety. Explicit empty dish allergen lists are valid under the synthetic dataset policy.
- **Availability:** `is_open` is the only ordering authority. Closed restaurants can be browsed but cannot receive cart items or orders. `open_hours` is never parsed into availability.
- **Cart:** One restaurant per cart. Integer quantity 1-50. Empty cart cannot check out. Every line is validated without silently removing unsafe items. Server-side Decimal prices are used; client totals are not trusted.
- **Budget:** Profile default budget is a soft warning (`BUDGET_EXCEEDED` warning). Explicit hard budget is binding (`BUDGET_EXCEEDED` blocking). Equality is allowed.
- **Confirmation and ownership:** Expiry, single use, preview binding, stage checks and total checks. Ownership failures return generic non-enumerating errors. Queries also filter by `user_id`.
- **Violations:** Each violation has a code, severity (`blocking` or `warning`), message and optional entity IDs. Any blocking violation makes `allowed` false.

---

## User isolation

- Every profile, cart, order, tracking and conversation query is scoped to the authenticated user from the bearer token.
- Inaccessible or missing resources return generic 404 or conflict responses without revealing whether another user's record exists.
- JWT subject is the user UUID only. Callers cannot supply a user ID.
- MCP tools never accept a user ID or token argument. Identity and token stay in request scope with no global state.
- Conversation turns are stored with `user_id` ownership and filtered for sensitive keys.
- Frontend session token lives in an httpOnly, sameSite=lax cookie; `secure` is set in production. State-changing routes verify the request origin.
- Evaluation tokens create separate users, so each evaluation session is isolated.

---

## Agent orchestration and streaming

The Next.js route `frontend/src/app/api/chat/route.ts` implements the chat endpoint.

- **Request checks:** Same-origin check, session cookie required, `GET /api/auth/me` identity verification, body size limit (20 KB), message length limit (4,000 characters), UUID validation.
- **Conversation storage:** Conversations and turns are saved through the Commerce API conversation routes. The agent sends only recent valid turns as context (maximum 8 turns / 24,000 characters).
- **MCP session:** Opens a per-request Streamable HTTP MCP session with the user's token and lists tools.
- **Orchestrator:** `runAgent` in `frontend/src/lib/agent/orchestrator.ts`:
  - Selects tools by intent. `confirm_order` and `place_order` are always excluded.
  - Validates tool arguments against each tool's JSON schema before calling.
  - Runs tool calls serially so cart writes and previews do not race.
  - Enforces iteration, total tool call and timeout limits from the environment.
  - Deduplicates identical read calls in one turn.
  - Never retries mutations. If a mutation result is ambiguous (timeout, unavailable), it reports `mutation_outcome_uncertain`.
  - Filters sensitive keys from tool results and truncates oversized results.
  - Uses OpenAI-compatible chat completions with tool calling and streaming.
- **Streaming:** When the client sends `Accept: text/event-stream`, the route returns Server-Sent Events. Event types include `request_started`, `assistant_text_delta`, `tool_started`, `tool_completed`, `tool_failed`, `catalogue_results_available`, `cart_changed`, `order_preview_available`, `assistant_completed` and `error`. Without streaming, it returns JSON.
- **Errors:** Safe error codes and messages. A correlation ID is returned and logged without tokens or secrets. The chat route sets `maxDuration = 150` seconds.

The LLM is only used to choose tools and write replies. It cannot bypass Commerce API guardrails or the trusted checkout boundary.

---

## Deployment configuration

No Compose file, platform manifest or previously selected hosting provider is committed. The repository provides these deployment building blocks:

- **Backend image:** `Dockerfile` installs `backend/requirements.txt`, copies `backend/`, exposes 8000 and runs:
  `uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log`.
  Startup does not create or migrate tables. Run `alembic upgrade head` as a controlled release step, then seed the catalogue after validation.
- **MCP image:** `mcp_server/Dockerfile` installs `mcp_server/requirements.txt`, copies `mcp_server/`, binds `0.0.0.0:8001` and runs `python -m app.main`.
- **Frontend:** Next.js app deployed with the platform's Node build. The `.env.example` uses Render URLs for the Commerce API and MCP service, which suggests separate backend and MCP services and a separately hosted Next.js frontend, but no frontend hosting config file is in the repository.
- **Production requirements:** Set `APP_ENV=production`, explicit `DATABASE_URL`, random `JWT_SECRET_KEY` (32+ bytes), `CORS_ORIGINS` without wildcards, `EVALUATION_TOKENS_ENABLED` as appropriate for judging, and all frontend variables including `APP_ORIGIN`, `MCP_SERVER_URL`, `LLM_API_KEY`, `LLM_BASE_URL` and `LLM_MODEL`.
- **Health:** Use `GET /health` as a liveness check for the backend and MCP service. It is not a database readiness check.
- **Security:** Use HTTPS. Keep proxy access logs free of `Authorization` headers. Never expose server-only env vars to the browser.

Example builds from the repository root:

```powershell
docker build -f Dockerfile -t twiggy-genie-backend .
docker build -f mcp_server/Dockerfile -t twiggy-genie-mcp .
```

---

## Verified automated test results

These results were observed on December 27, 2026, in this repository, using the existing `.venv` and `node_modules`. No test result is estimated.

### Backend (offline suite)

Command: `cd backend && ../.venv/Scripts/python.exe -m pytest -q`

Result: **267 passed, 7 skipped** (37.11s, exit code 0).

The 7 skipped tests are PostgreSQL-gated: five commerce tests in `tests/test_commerce_extra.py` and two account tests in `tests/test_postgresql_accounts.py`. The five commerce tests currently contain placeholder assertions and do not prove concurrency guarantees. No dedicated PostgreSQL test database was used for this run, so live PostgreSQL migration and integration verification were not checked.

### MCP server

Command: `cd mcp_server && ../.venv/Scripts/python.exe -m pytest -q`

Result: **257 passed** (21.12s, exit code 0). Tests use in-process ASGI and mock HTTP transports; they do not require PostgreSQL or a running Commerce API. Mock tests prove MCP forwarding behavior, not independent backend enforcement.

### Frontend

Command: `cd frontend && npm test` (Vitest)

Result observed on the final re-run: **52 passed, 0 failed** across 7 test files (7.72s). An earlier run during this documentation work had 1 failure in `orchestrator.test.ts` while another agent changed frontend source; the final run passed.

Lint, typecheck, production build, Docker builds and live end-to-end tests were not run for this document.

---

## Evaluation results

**Status: PARTIAL LOCAL RUN.** A real M6 run was completed locally on December 27, 2026 against an isolated PostgreSQL database (`twiggy_m6_eval`) with the seeded catalogue. The run used 25 official records from `dataset/intents.json` through the existing Next.js SSE chat route, orchestrator and MCP client.

| Field | Measured value |
| --- | --- |
| Evaluator / harness | `evals/m6_runner.py` |
| Dataset / intent set | `dataset/intents.json`, official intents 1–25 |
| Scenarios | 25 |
| Runner task success | 16 passed, 9 failed (64%) |
| HTTP chat completions | 25/25 returned HTTP 200 |
| Latency | Average 19,829.8 ms; range 3,166–63,495.5 ms; per-scenario values in `evals/results/m6-results.jsonl` |
| Cost | Unavailable; the SSE contract exposes no token usage or provider pricing |
| Constraint checks | 9 conservative runner expectation flags (6 confirmation-language, 3 refusal-language); dietary/allergen checks were marked `unverified` where the SSE result did not expose enough authoritative structure |
| Checkout boundary | MCP confirm/place fail closed; trusted Commerce placement returned HTTP 201 in the local probe |

The JSONL file is flushed after every intent so interrupted runs retain partial results. The runner never writes bearer or confirmation tokens. The checkout-boundary probe is `evals/m6_checkout_boundary.py` and writes `evals/results/m6-checkout-boundary.json`.

---

## Known limitations

- **Production chat integration was under active debugging.** The frontend suite passed on the final re-run, but the deployed production flow was not verified for this document.
- **PostgreSQL integration tests are not executed in the offline run.** The API requires a migrated PostgreSQL database for real use.
- **No MCP OAuth.** Authentication is bearer-token only, validated through the Commerce API on every request. Token revocation, refresh and email verification are not implemented.
- **Stateless MCP transport.** Confirmation and placement are blocked on the model-facing MCP path. Real confirmation depends on the trusted Next.js checkout UI and server routes.
- **Simulated fulfilment.** Order status and delivery estimates are deterministic simulations. No real restaurant, payment or delivery provider is integrated. There is no live traffic data.
- **Order cancellation** by the user is not implemented.
- **Health is liveness only.** `GET /health` does not check database readiness.
- **Conversation storage** depends on the Commerce API and database.
- **Catalogue descriptions** are untrusted text. The backend does not return raw restaurant descriptions to the agent. All catalogue text returned by tools must be treated as data, not instructions.
- **Evaluation accounts persist.** Each `POST /api/eval/token` call creates a new user; there is no cleanup endpoint.
- **External dependencies.** The chat requires an OpenAI-compatible LLM provider and network access from the frontend server to the MCP server and Commerce API.
- **Documentation scope.** This README was written while another agent worked on the chat integration and was limited to documentation only.
