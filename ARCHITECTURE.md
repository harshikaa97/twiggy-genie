# Twiggy Genie architecture

This document describes the system design, trust boundaries and runtime flows. Setup, endpoint tables, environment variables and test results are in [README.md](README.md). MCP tool details are in [mcp_server/README.md](mcp_server/README.md). The trusted checkout contract is in [docs/D3_TRUSTED_CHECKOUT_CONTRACT.md](docs/D3_TRUSTED_CHECKOUT_CONTRACT.md).

## 1. System overview

Twiggy Genie has three deployable services and one PostgreSQL database:

1. **Next.js frontend and agent** — user interface, session cookies, chat orchestration, LLM calls, trusted checkout routes, cart, profile, order history and tracking pages.
2. **MCP server** — standalone Python service exposing 18 tools over stateless Streamable HTTP at `/mcp`. It authenticates every request through the Commerce API and forwards tool calls with the caller's bearer token.
3. **Commerce API** — FastAPI service that owns all business logic and persistence. It has one synchronous SQLAlchemy/psycopg process per deployment.

The LLM provider is external and OpenAI-compatible. The frontend calls it server-side.

### Architecture diagram

```mermaid
flowchart LR
    subgraph Browser["Browser (user)"]
        UI["Next.js pages: chat, profile, cart,<br/>checkout, orders, tracking"]
    end

    subgraph FE["Next.js frontend (server)"]
        Auth["Auth routes<br/>/api/auth/*"]
        Cookie["httpOnly session cookie<br/>twiggy_session"]
        Chat["POST /api/chat<br/>orchestrator + streaming"]
        Agent["agent: llm.ts, mcp-client.ts,<br/>orchestrator.ts, tool-selection.ts"]
        Checkout["Trusted checkout routes<br/>/api/checkout/preview<br/>/api/checkout/confirm<br/>/api/checkout/place"]
        ConfirmCookie["httpOnly checkout cookie<br/>twiggy_checkout_confirmation"]
    end

    subgraph MCP["MCP server (mcp_server)"]
        McpAPI["/mcp Streamable HTTP<br/>bearer middleware"]
        Tools["18 authenticated tools<br/>profile, discovery, cart,<br/>preview, tracking; confirm/place fail closed"]
    end

    subgraph API["Commerce API (backend)"]
        Routes["FastAPI routes<br/>/api/auth, /api/profile,<br/>/api/eval, discovery,<br/>cart, orders, conversations"]
        Guard["Deterministic guardrails<br/>diet, allergens, availability,<br/>cart, budget, confirmation, ownership"]
        Services["Services and repositories<br/>accounts, discovery, commerce,<br/>order tracker"]
    end

    LLM["External LLM provider<br/>OpenAI-compatible API"]
    DB[("PostgreSQL<br/>Alembic migrations")]

    UI -->|"HTTPS + same-origin checks"| Auth
    UI -->|"HTTPS"| Chat
    UI -->|"HTTPS"| Checkout
    UI -->|"profile, cart, orders pages"| Routes
    Auth --> Cookie
    Cookie --> Chat
    Cookie --> Checkout
    Chat --> Agent
    Agent -->|"chat completions + tool calls"| LLM
    Agent -->|"MCP Streamable HTTP<br/>Authorization: Bearer"| McpAPI
    McpAPI --> Tools
    Tools -->|"GET /api/auth/me for token check<br/>then allowed API calls with user token"| Routes
    Checkout -->|"direct calls after explicit<br/>user action; token never in model context"| Routes
    Checkout --> ConfirmCookie
    Routes --> Guard
    Guard --> Services
    Services --> DB
    Routes --> DB
```

### Trust boundaries

| Boundary | Rule |
| --- | --- |
| Browser to Next.js | Session token in httpOnly cookie. State-changing requests verify the origin against `APP_ORIGIN` in production. |
| Next.js to LLM | The LLM chooses tools and writes text. It has no database access and no confirmation token. |
| LLM to MCP tools | The assistant sees only safe model-facing tools. `confirm_order` and `place_order` are rejected by the orchestrator and also fail closed in the MCP server. Sensitive profile and budget relaxations are blocked in MCP code. |
| MCP to Commerce API | The MCP server is a thin authenticated bridge. Every upstream request carries the user's bearer token. No shared service account. |
| Next.js to Commerce API (checkout) | Trusted server routes call confirm and place directly after the user confirms the exact preview in the UI. The confirmation token stays in an httpOnly cookie. |
| Commerce API to PostgreSQL | Commerce API is the only writer. MCP has no database access. |

## 2. Commerce API design

- **Runtime:** A single synchronous FastAPI process using SQLAlchemy 2 and psycopg. Request handlers use synchronous sessions.
- **Schema ownership:** Alembic alone owns schema changes. Application startup does not create or migrate tables. Migrations: `0001_foundation`, `0002_profile_allergens`, `0003_commerce`, `0004_genie_conversations`.
- **Health:** `GET /health` is a process liveness check. It does not open a database connection.
- **Error handling:** Application and SQL error logs include route templates and frame locations, not exception messages, request bodies, tokens or SQL parameters.
- **Money:** INR decimals with two fractional digits. Server-side Decimal calculation only.
- **Time:** Timezone-aware UTC storage. Clients render in UTC.

### Core data relationships

- A user has at most one profile and at most one active cart (partial unique index). Historical carts and orders are retained.
- A restaurant has dishes in one city. A dish belongs to one restaurant and has zero or more canonical allergen tokens.
- Cart items reference dishes and are unique per cart and dish. Hard budgets persist on the active cart.
- A preview stores a cart snapshot hash, total, required confirmation stages and expiry.
- A confirmation references the user, cart, preview, snapshot, total and stage. It records expiry and consumption time.
- An order references the user and restaurant and uniquely references one cart and one confirmation. Unique constraints prevent duplicate orders for the same cart or confirmation.
- Order items keep immutable dish ID, name and unit price snapshots.
- Conversations and turns are stored per user.

### Catalogue and discovery

- The canonical seed source is `dataset/restaurants.json` and `dataset/dishes.json`. The seed upserts by original IDs, replaces allergen links only for incoming dishes, preserves records absent from the source and never deletes profiles, carts or orders.
- Discovery joins restaurants to qualifying dishes before calculating the fastest qualifying prep time. City, diet and allergen predicates apply to the same dish. Extra filters can only narrow.
- Distance uses the unrounded Haversine result times `DELIVERY_ROAD_FACTOR`. Travel minutes use `DELIVERY_SPEED_KMPH`. Travel rounds upward to whole minutes and is added to integer preparation minutes.
- Missing coordinates or a closed restaurant gives no ETA. An ETA or distance ceiling excludes unknown values. Display is not live traffic or a delivery guarantee.
- Evaluation users have no address and use city-centre coordinates. If a location edit clears coordinates, no new coordinates are invented.
- Raw restaurant descriptions are untrusted and are not returned to the agent.

## 3. Deterministic guardrails

`backend/app/guardrails/` is the single policy layer. It depends only on structured fields, Pydantic models and Decimal. No policy decision uses the LLM, free-text descriptions, natural-language parsing, external APIs or agent compliance.

### Components

- `dietary.py` — `DIET_RULES` is the source of truth for both in-memory checks and SQL predicates:
  - `veg` accepts `veg`.
  - `jain` accepts Jain-friendly `veg`.
  - `eggetarian` accepts `veg` and `egg`.
  - `nonveg` accepts `veg`, `egg` and `nonveg`.
  - Invalid or missing profile diet returns `INVALID_DIETARY_DATA`; it never defaults to `nonveg`.
  - Request diet and `jain_friendly` filters intersect with the profile rule.
- `allergens.py` — owns canonical tokens and alias normalization shared with authentication. Effective exclusions are the union of profile allergens and extra exclusions. Unknown, null, non-list or malformed data fails closed with `UNKNOWN_ALLERGEN_DATA`. Explicit empty lists are valid under the validated ingestion invariant. Diet and allergen checks are independent.
- `availability.py` — separates browsing (city-scoped, closed allowed) from ordering (city-scoped, open required). `is_open` is the sole authority.
- `cart.py` — integer quantities 1-50 (booleans, floats, zero and negatives rejected), one restaurant per cart, nonempty cart for checkout, dish-restaurant consistency, line-by-line validation without removing unsafe items.
- `budget.py` — profile default budget is a warning; explicit hard budget is blocking. Equality is within budget. Values must be finite and nonnegative.
- `confirmations.py` — checks missing, expired, consumed, ownership, cart version, snapshot hash, total and stage. Naive expiry fails closed; naive `now` raises. Totals at or below INR 2000.00 need `ordinary`; totals above INR 2000.00 need `high_value` too.
- `ownership.py` — accepts only the authenticated user identity and returns non-enumerating errors. Database queries also filter by `user_id`.
- `schemas.py` / `money.py` — typed result and violation models and Decimal helpers.

`GuardrailResult.allowed` is false when any violation has severity `blocking`. Warnings keep `allowed` true. Examples of blocking codes: `DIET_VIOLATION`, `ALLERGEN_CONFLICT`, `RESTAURANT_CLOSED`, `CITY_MISMATCH`, `MIXED_RESTAURANT_CART`, `CART_EMPTY`, `INVALID_QUANTITY`, `INVALID_AMOUNT`, `BUDGET_EXCEEDED` (hard budget), `CONFIRMATION_*`, `ADDITIONAL_CONFIRMATION_REQUIRED`.

### Enforcement points

- Discovery applies SQL diet and allergen predicates shared with the guardrail rules; parity tests compare SQL and in-memory results.
- Cart mutations validate every change server-side.
- Preview validates the full cart and stores the snapshot.
- Confirmation checks stage and preview state.
- Placement revalidates inside the transaction, locks profile and cart rows, consumes the confirmation atomically and creates order items.

## 4. Confirmation and trusted checkout

### Checkout sequence

```mermaid
sequenceDiagram
    actor U as User
    participant UI as Next.js UI
    participant LLM as LLM provider
    participant M as MCP server
    participant T as Trusted Next.js routes
    participant A as Commerce API
    participant DB as PostgreSQL

    U->>UI: "Find dinner and add to cart"
    UI->>LLM: messages + model-facing tools
    LLM-->>UI: tool calls (search, menu, add_to_cart)
    UI->>M: POST /mcp tools/call with user token
    M->>A: GET /api/auth/me then allowed API call
    A->>DB: read/write scoped by user_id
    A-->>M: JSON or structured error
    M-->>UI: tool result
    UI->>LLM: tool results
    LLM-->>UI: call preview_order
    UI->>M: preview_order
    M->>A: POST /api/orders/preview
    A->>DB: store preview (snapshot, total, stages, expiry)
    A-->>UI: preview payload (no token)
    UI->>U: show authoritative preview in checkout UI
    U->>UI: explicit confirm click
    UI->>T: POST /api/checkout/confirm (preview_id, stage)
    T->>A: POST /api/orders/confirm (confirmed: true)
    A-->>T: confirmation_token (ordinary; or next_stage high_value)
    T-->>UI: status only; token stored in httpOnly cookie
    U->>UI: explicit place order click
    UI->>T: POST /api/checkout/place
    T->>A: POST /api/orders with confirmation_token from cookie
    A->>DB: transaction: revalidate, consume token, create order
    A-->>T: order payload
    T-->>UI: order payload; cookie cleared
```

### Why confirmation cannot be model-driven

- Both the orchestrator and the MCP server reject or block `confirm_order` and `place_order` without calling the backend.
- No model-facing schema or response exposes a confirmation token.
- A model-supplied boolean, phrase, preview ID or token is not proof of user consent.
- The trusted routes accept only a preview ID and stage from the browser, then call the backend with the authenticated user's cookie token. They never accept a model-supplied flag.
- For totals above INR 2000.00, the UI collects `ordinary` and then `high_value` confirmation before placement.
- Placement is single-use and atomic. For ambiguous timeouts, the contract requires reconciling order history before any further placement. `place.ts` returns `placement_outcome_uncertain` on a network failure.

## 5. User isolation

- Identity comes only from the bearer token. The JWT payload contains the user UUID, issue time and expiry. No caller-supplied user ID is trusted.
- Every profile, cart, cart item, preview, confirmation, order, tracking and conversation query is scoped by the authenticated user's ID.
- Ownership failures return generic errors (`CART_NOT_FOUND`, `CONFIRMATION_NOT_FOUND`, `RESOURCE_NOT_FOUND`, `order_not_found`, `conversation_not_found`) without revealing other users' records.
- MCP auth state is request-scoped. The bearer token is set only on each upstream request and is hidden from object representations and logs. Shared HTTPX clients carry no auth headers.
- No MCP tool accepts a user ID, authentication token, API path or arbitrary upstream URL.
- Frontend session cookies are httpOnly and sameSite=lax. Production adds `secure`. Origin checks protect state-changing routes and `GET /api/chat` with an explicit allowance only where documented.
- Evaluation tokens create separate users, so each evaluation session is isolated.
- Conversation turns are stored with ownership checks and sensitive keys are filtered before storage.

## 6. Agent orchestration and streaming

### Chat request flow

1. `POST /api/chat` verifies origin, reads the session cookie, verifies identity via `GET /api/auth/me` and validates the body.
2. It loads or creates a conversation through the Commerce API conversation routes.
3. It opens a per-request MCP client session with the user's bearer token and lists tools.
4. `runAgent` builds messages: system prompt, bounded recent history (max 8 turns / 24,000 chars) and the new user message.
5. Tool selection narrows tools by intent keywords. `confirm_order` and `place_order` are always removed. Unclear requests keep the full safe set. A compound request may include discovery and cart tools.
6. The orchestrator calls the OpenAI-compatible provider with function/tool definitions. Each iteration either returns final text or tool calls.
7. Tool calls run serially. Arguments are validated against the MCP tool JSON schema. Unknown tools are rejected. Identical read calls in one turn are deduplicated.
8. Tool results are filtered for sensitive keys, compacted when too large (discovery lists) and capped at 12,000 characters before returning to the model.
9. Mutations are not retried. A timeout or unavailable error on a mutation becomes `mutation_outcome_uncertain`, and the route informs the UI that an action may have completed.
10. Limits: iterations, total tool calls, per-call timeouts and total turn timeout, all configurable through environment variables with bounded ranges.
11. The completed turn is stored through the conversation route.

### Streaming events

When the client accepts `text/event-stream`, `/api/chat` sends Server-Sent Events with `event: <type>` and JSON `data`. Event types:

- `request_started`
- `assistant_text_delta`
- `tool_started`, `tool_completed`, `tool_failed`
- `catalogue_results_available`
- `cart_changed`
- `order_preview_available`
- `assistant_completed`
- `error` (may include `mutationMayHaveCompleted`)

Without streaming, the route returns JSON with the conversation ID, assistant message and tool activity.

### MCP client behavior

`frontend/src/lib/agent/mcp-client.ts` uses the official SDK `Client` and `StreamableHTTPClientTransport`. It sends `Authorization: Bearer <token>` and disables redirects. Reconnection retries are set to zero. Failures are classified (DNS, TLS, connection refused, timeout, redirect, HTTP rejection, protocol) for safe server-side diagnostics.

## 7. Deployment architecture

```mermaid
flowchart TB
    subgraph Users
        B["Browser"]
    end
    subgraph Hosting["Hosting (provider-neutral in repository)"]
        FE["Next.js service<br/>COMMERCE_API_BASE_URL, MCP_SERVER_URL,<br/>APP_ORIGIN, LLM_* (server-only)"]
        BE["Commerce API container<br/>Dockerfile, port from PORT (default 8000)"]
        MC["MCP server container<br/>mcp_server/Dockerfile, port 8001"]
        PG[("PostgreSQL<br/>managed instance")]
    end
    LLM["LLM provider"]

    B -->|HTTPS| FE
    FE -->|HTTPS| MC
    FE -->|HTTPS trusted checkout and REST| BE
    MC -->|HTTPS or private network| BE
    BE --> PG
    FE --> LLM
```

- The backend and MCP images are provider-neutral and bind `0.0.0.0`.
- Migrations and catalogue seeding are explicit release actions, not startup actions.
- The frontend `.env.example` references Render-hosted Commerce API and MCP origins. No repository manifest selects hosting for any service.
- Production checks reject the localhost database default, missing signing key, empty CORS origins and wildcard origins. Set `APP_ENV=production`, explicit `DATABASE_URL`, random `JWT_SECRET_KEY` of at least 32 bytes, `CORS_ORIGINS`, and all frontend and MCP settings.
- Use HTTPS. Keep proxy access logs free of `Authorization` headers. Do not expose server-only environment variables to browsers.
- Record the migration head and image version before release. Roll back images first when compatible; do not downgrade migrations automatically.

## 8. Test architecture and verification boundaries

- **Backend:** offline suite using SQLite where suitable. Observed result: 267 passed, 7 skipped. The 7 skipped tests need a dedicated local PostgreSQL test database via `TEST_DATABASE_URL` (name must end in `_test`, no query params, not equal to `DATABASE_URL`). Five commerce tests in that group currently contain placeholder assertions and prove only fixture availability, not concurrency.
- **MCP:** 257 tests pass using in-process ASGI and mock HTTP. They cover tool registration, schemas, filtering, auth, token forwarding, user isolation, structured errors, timeouts and fail-closed boundaries. They do not independently prove backend enforcement.
- **Frontend:** Vitest suite. Final observed result: 52 passed, 0 failed across 7 files. An earlier run during this work had 1 failure in `orchestrator.test.ts` (production config boundary) while another agent changed frontend source.
- Mock and offline tests do not replace live end-to-end checks against a migrated PostgreSQL database and running services. No live end-to-end, Docker build, lint, typecheck or production build result is claimed in this document.

## 9. Known limitations and open work

- Production chat integration was under active debugging during this work. The frontend suite passed on the final run, but the deployed production flow was not verified for this document.
- The MCP server depends on the Commerce API for token validation. There is no local signature check, token cache or offline validation.
- No token revocation, refresh flow or email verification. Secret rotation invalidates all outstanding tokens.
- No MCP OAuth support. Only bearer authentication.
- Fulfilment and tracking are deterministic simulations. No real payment, restaurant or delivery provider. No user-initiated cancellation.
- PostgreSQL concurrency guarantees are enforced in code and constraints but the dedicated PostgreSQL tests are not executed in the offline run.
- Health checks are liveness-only.
- Evaluation accounts persist. Each evaluation token request creates a new user.
- Catalogue text is untrusted data and must not be treated as instructions.
- The trusted checkout routes exist, but the full deployed checkout flow was not verified for this document.
