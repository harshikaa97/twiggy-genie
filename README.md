# twiggy-genie
AI-powered food ordering platform with authenticated MCP tools, constraint-aware recommendations and safe conversational checkout.

## Local backend (PowerShell, Python 3.13)

From the repository root with the existing virtual environment:

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
Set-Location backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --no-access-log
```

Visit http://127.0.0.1:8000/health. No database or JWT signing key is needed for health. Settings resolve the root .env independently of the current directory; environment variables override it. Leave credentials out of source control.

For migrations, provision a local PostgreSQL database first and set DATABASE_URL in the root .env to its connection URL. In a separate PowerShell terminal from the repository root:

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m alembic upgrade head
```

To preview SQL without connecting, append `--sql`. Tests run offline. From the backend directory:

```powershell
..\.venv\Scripts\python.exe -m pytest
..\.venv\Scripts\ruff.exe check .
..\.venv\Scripts\ruff.exe format --check .
```

See [architecture and simulator policies](ARCHITECTURE.md). Authentication, seeding, commerce, MCP and agent implementations are outside this milestone.

## D1.3: load and verify the catalogue

Obtain the Twiggy Genie v1 dataset from the competition organizer or your authorized competition download. Extract the two canonical JSON files into this layout. Do not commit or redistribute the raw files pending confirmation of rights. CSV mirrors and sample intents are not seed inputs.

```text
repository root/
    dataset/
        restaurants.json
        dishes.json
    backend/
        scripts/
```

From the repository root in PowerShell:

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m scripts.seed_catalogue --dry-run
# Only after approving the configured database target and applying 0001_foundation:
..\.venv\Scripts\python.exe -m scripts.seed_catalogue
..\.venv\Scripts\python.exe -m scripts.verify_catalogue
```

Both commands accept `--dataset-dir PATH`. The default is relative to the repository, not the shell. Dry-run validates both complete files without opening a connection. Normal execution upserts restaurants then dishes by original ID and replaces only the incoming dishes' allergen links, in one transaction. Reruns converge without duplicate rows; absent restaurants and dishes are not deleted. The verifier compares every stored catalogue field and relationship to the source in a consistent database snapshot. Extra records are preserved by the seed but reported as differences; verification exits nonzero on differences or errors.

The v1 JSON contains **120 restaurants**, 20 each across six cities; **9** are closed. Of **3,000 dishes**, 2,032 are veg, 193 egg, 775 nonveg, and 768 are Jain-friendly. There are **3,133** distinct dish–allergen links and **875** dishes with explicit empty arrays. Empty means no known allergens in this synthetic catalogue; missing or null is invalid. Availability comes from `is_open`, not the hours string. Descriptions are stored verbatim as untrusted text and must not enter agent context.

## D1.4 authentication and profiles

| Endpoint | Authentication | Result |
| --- | --- | --- |
| POST /api/auth/signup | Public | 201; access_token and token_type |
| POST /api/auth/login | Public | 200; access_token and token_type |
| GET /api/auth/me | Bearer | Own UUID and normalized email |
| GET /api/profile | Bearer | Current profile |
| PATCH /api/profile | Bearer | Updated profile; omitted fields are unchanged |
| POST /api/eval/token | Public | 200; exactly `{"token":"..."}` for a new evaluation user |

Supported diets: veg, jain, eggetarian, nonveg. Cities: Bengaluru, Chennai, Delhi, Hyderabad, Mumbai, Pune. City, email, diet and allergens ignore surrounding whitespace and case. Supply an explicit allergen array (empty is valid). Canonical values: dairy, egg, gluten, peanut, shellfish, soy, tree_nut. Aliases: peanuts → peanut; tree nuts/tree_nuts → tree_nut; milk → dairy; eggs → egg; soya → soy. Duplicates collapse; unknown values return 422. Signup passwords are 8–128 characters. Budget is non-negative INR with at most two decimals. Send both coordinates together, including when clearing them. See [architecture](./ARCHITECTURE.md) for evaluation location defaults.

Configure DATABASE_URL for a migrated PostgreSQL instance. Supply a private randomly generated JWT_SECRET_KEY (at least 32 bytes), JWT_ALGORITHM=HS256 and ACCESS_TOKEN_EXPIRE_MINUTES (default 30). Use the same signing settings across workers. Never commit the key or print tokens.

### Manual smoke test (PowerShell)

These requests create two persistent accounts. Use a disposable migrated database. From the repository root, start the server in the first terminal (the generated key is process-local to this smoke test):

```powershell
Set-Location backend
$env:JWT_SECRET_KEY = & ..\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In a second PowerShell terminal:

```powershell
$api = 'http://127.0.0.1:8000/api'
$json = @{ ContentType = 'application/json' }
$creds = @{email="smoke-$([guid]::NewGuid())@example.com"; password=[guid]::NewGuid().ToString()}
$signup = $creds + @{name='Smoke'; city='Pune'; diet='jain'; allergens=@('milk')}
$issued = Invoke-RestMethod @json -Method Post -Uri "$api/auth/signup" -Body ($signup | ConvertTo-Json)
$login = Invoke-RestMethod @json -Method Post -Uri "$api/auth/login" -Body ($creds | ConvertTo-Json)
$headers = @{Authorization="Bearer $($login.access_token)"}
Invoke-RestMethod -Headers $headers -Uri "$api/auth/me"
Invoke-RestMethod @json -Method Patch -Headers $headers -Uri "$api/profile" -Body '{"default_budget":450}'
$evaluation = Invoke-RestMethod @json -Method Post -Uri "$api/eval/token" -Body '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
Invoke-RestMethod -Headers @{Authorization="Bearer $($evaluation.token)"} -Uri "$api/profile"
```

Backend checks (from the repository root; no Neon connection required):

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m pytest -q
..\.venv\Scripts\ruff.exe check .
..\.venv\Scripts\ruff.exe format --check .
..\.venv\Scripts\python.exe -m pip check
```

## D1.5 catalogue discovery

All four GET routes require the normal bearer token and use the current profile city, diet and allergens. Query filters can tighten but never relax these constraints. An explicit max_price is a per-dish ceiling in INR, not a checkout budget.

- /api/restaurants — search restaurant name, cuisine or qualifying dish name with q. Filter by cuisine, min_restaurant_rating, is_open or the menu constraints below. Sort by rating (descending), name, eta or distance (ascending).
- /api/restaurants/{restaurant_id} — details and minimum delivery estimate for the fastest compatible dish. Restaurants with no matching dish do not appear in search or details.
- /api/restaurants/{restaurant_id}/menu — filter dish name with q, or use min_dish_rating, max_price, max_prep_minutes, max_eta_minutes, max_distance_km (estimated road distance), diet, jain_friendly and repeated excluded_allergens parameters. Menu sorts: rating (descending), name, price, prep or eta (ascending).
- /api/dishes/{dish_id} — details for a compatible dish in the profile city. Unknown, unsafe and out-of-city dishes return 404.

List responses contain items, total, page (one-based) and page_size (default 20, maximum 100). Ties break by original catalogue ID. Example: GET /api/restaurants?is_open=true&max_price=300&max_eta_minutes=30&sort=eta. Raw restaurant descriptions are not returned.

## D1.6 centralized deterministic guardrails

`backend/app/guardrails/` is the single policy layer for diet, allergens, availability, cart validation, budget, confirmation and ownership checks. It uses only structured fields and Decimal math. It has no LLM, natural-language matching, external API or agent dependency. Discovery reuses the same dietary and allergen rule definitions for SQL filtering; parity tests compare SQL results with in-memory evaluation.

### Dietary compatibility

| Profile diet | Allowed dish categories | Extra rule |
| --- | --- | --- |
| veg | veg | none |
| jain | veg | `jain_friendly = true` |
| eggetarian | veg, egg | none |
| nonveg | veg, egg, nonveg | none |

Unknown or missing dish categories fail closed with `INVALID_DIETARY_DATA`. Missing or invalid profile diet never defaults to nonveg. Request diet and `jain_friendly` filters intersect with the profile rule, so they can narrow but never weaken it.

### Allergen policy

Canonical tokens: dairy, egg, gluten, peanut, shellfish, soy, tree_nut. The existing normalization and alias rules are shared with authentication. A dish conflicts when any of its normalized tokens intersects the profile allergens plus any additional exclusions. Additional exclusions only strengthen the profile set. Explicit empty allergen lists remain valid under the synthetic dataset policy. Null, missing, non-list or unknown allergen data fails closed with `UNKNOWN_ALLERGEN_DATA`, and unknown tokens are never silently dropped. Ingestion validation remains the guarantee for stored rows: normalized empty dish-allergen relationships cannot distinguish a missing source list from an explicit empty source list without extra provenance. Vegetarian or Jain labels never imply allergen safety.

### Blocking violations versus warnings

Every violation has a code, severity, human-readable message and optional entity identifiers. `blocking` violations make `allowed` false. `warning` violations keep `allowed` true. Examples: `DIET_VIOLATION`, `ALLERGEN_CONFLICT`, `RESTAURANT_CLOSED`, `CITY_MISMATCH`, `DISH_RESTAURANT_MISMATCH`, `INVALID_QUANTITY`, `MIXED_RESTAURANT_CART`, `CART_EMPTY`, `INVALID_AMOUNT`, `CONFIRMATION_REQUIRED`, `CONFIRMATION_EXPIRED`, `CONFIRMATION_ALREADY_USED`, `CONFIRMATION_STALE`, `CONFIRMATION_SNAPSHOT_MISMATCH`, `CONFIRMATION_TOTAL_MISMATCH`, `ADDITIONAL_CONFIRMATION_REQUIRED`, `CART_NOT_FOUND`, `CONFIRMATION_NOT_FOUND`, `RESOURCE_NOT_FOUND`.

### Cart and budget primitives

Quantities must be integers from 1 to 50 per line; booleans, floats, zero, negatives and larger values return `INVALID_QUANTITY`. A cart uses one restaurant, needs at least one line for checkout, and is validated line by line without removing unsafe items. Subtotals use server-side Decimal prices; client prices and totals are not trusted.

The profile default budget is a soft recommendation: exceeding it returns a `BUDGET_EXCEEDED` warning. An explicit hard budget is binding: exceeding it returns a blocking `BUDGET_EXCEEDED` violation. Totals equal to the budget are not exceeded. Monetary values must be finite and nonnegative. Explicit hard budgets must be persisted or reliably carried through checkout; D1.7 must enforce them server-side and an LLM must not override them.

### Confirmation and ownership primitives

Validation checks missing, expired, consumed, wrong-user, wrong-cart, stale version, snapshot mismatch and total mismatch states. Timestamps are timezone-aware UTC; naive expiry or `now` values fail closed or raise. Future issuance uses `settings.confirmation_ttl_seconds`. Totals of INR 2000.00 or less need ordinary confirmation. Totals strictly above INR 2000.00 need the `high_value` stage; an ordinary confirmation returns `ADDITIONAL_CONFIRMATION_REQUIRED`. D1.6 only supplies reusable checks: token issuance, consumption, atomic locking and replay protection are enforced in D1.7.

Ownership checks accept only the authenticated user identity, return generic non-enumerating errors, and must be combined with `user_id` filters in database queries.

### Browsing versus ordering

Closed restaurants may be browsed but cannot receive new cart items or orders. `is_open` is the only availability authority; `open_hours` is never parsed into conflicting availability. Browsing and ordering still require the profile city.

## D1.7 commerce engine

Authenticated commerce endpoints (all require bearer token):

- GET /api/cart — current active cart
- POST /api/cart/items — add item {dish_id, quantity}
- PATCH /api/cart/items/{item_id} — update quantity {quantity}
- DELETE /api/cart/items/{item_id} — remove item
- DELETE /api/cart — clear cart
- PUT /api/cart/budget — set hard budget {hard_budget: Decimal|null}
- POST /api/orders/preview — generate checkout preview
- POST /api/orders/confirm — confirm {preview_id, stage, confirmed}
- POST /api/orders — place order {confirmation_token}
- GET /api/orders — order history (page, page_size)
- GET /api/orders/{order_id} — order details

Cart and order state is user-scoped. Hard budgets persist on the active cart. Confirmation stages: ordinary for totals <= INR 2000.00; high_value additionally required for totals strictly above INR 2000.00. Placement consumes the confirmation atomically and is serialized against cart/profile mutations.

## D1.8 deterministic order status simulator

Fulfilment and tracking are simulated. No real restaurant, payment, delivery partner or external API is used.

### Order status lifecycle

`PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED`

`CANCELLED` and `DELIVERED` are terminal. Newly placed orders start in `PLACED`.

### Simulation and demo mode

Progression is derived at read time from `placed_at` and `ORDER_SIMULATION_INTERVAL_SECONDS` (default 30 seconds per stage). Enable fast demo mode with `ORDER_SIMULATION_DEMO_MODE=true` or `ORDER_SIMULATION_FAST_DEMO=true` for a one-second interval. No business logic changes.

### Tracking API

Authenticated endpoints:

- `GET /api/orders`
- `GET /api/orders/{order_id}`
- `GET /api/orders/{order_id}/tracking`

Tracking responses include `order_id`, `status`/`current_status`, `placed_at`, `estimated_delivery_at`, `status_timeline`, `completed_stages`, `remaining_stages`, `is_terminal` and a simulated-tracking indication. Orders are user-scoped; inaccessible orders return 404. Confirmation tokens are never exposed.

## D1.9 production deployment preparation

### Discovered deployment model

The repository has no Compose file, platform manifest or previously selected hosting provider. The backend is a single synchronous FastAPI process using SQLAlchemy/psycopg against PostgreSQL. Alembic owns schema changes; application startup does not create or migrate tables. The included [Dockerfile](./Dockerfile) is provider-neutral and the image listens on `0.0.0.0` using the hosting platform's `PORT` (default `8000`).

### Required production configuration

Set these environment variables in the hosting platform's secret/configuration store; do not commit a `.env` file or print their values:

- `APP_ENV=production`
- `DATABASE_URL` — PostgreSQL URL using `postgresql://` or `postgresql+psycopg://`; the development localhost default is rejected outside development/test.
- `JWT_SECRET_KEY` — random secret of at least 32 bytes; use the same value for all workers.
- `JWT_ALGORITHM=HS256`
- `ACCESS_TOKEN_EXPIRE_MINUTES` — positive integer.
- `CORS_ORIGINS` — trusted HTTP/HTTPS browser origins. The recommended format is a JSON array such as `["https://app.example.com"]`; a single origin (`https://app.example.com`) and comma-separated origins (`https://app.example.com,https://admin.example.com`) are also accepted. A single balanced pair of surrounding quotes is tolerated for dashboard values accidentally entered as quoted strings, but the value should normally be entered without quotes. Empty entries, malformed JSON, paths and wildcard origins in production are rejected.
- `EVALUATION_TOKENS_ENABLED=true` for competition judging, or `false` to disable the public evaluation-token route.
- `CONFIRMATION_TTL_SECONDS` — positive integer.
- `DEFAULT_BUDGET`, `DELIVERY_SPEED_KMPH`, `DELIVERY_ROAD_FACTOR`.
- `ORDER_SIMULATION_INTERVAL_SECONDS` and `ORDER_SIMULATION_DEMO_MODE` / `ORDER_SIMULATION_FAST_DEMO`.

The health endpoint is `GET /health`. It is a liveness check and does not verify database readiness. Application and SQL errors do not log credentials, request bodies, tokens, SQL parameters or exception messages. Use HTTPS and configure the host/proxy access-log policy separately.

### Production startup and migrations

Container startup command:

```text
uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log
```

PowerShell migration command (run only after approving the target database):

```powershell
$env:DATABASE_URL = '<PostgreSQL URL>'; Set-Location backend
..\.venv\Scripts\python.exe -m alembic upgrade head
..\.venv\Scripts\python.exe -m alembic heads
..\.venv\Scripts\python.exe -m alembic current
```

The catalogue is repeatable and transactional. It upserts by source IDs, replaces allergen links only for incoming dishes, preserves records absent from the source, and never deletes profiles, carts or orders. Validate first and seed only after approving the target:

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m scripts.seed_catalogue --dry-run
..\.venv\Scripts\python.exe -m scripts.seed_catalogue
..\.venv\Scripts\python.exe -m scripts.verify_catalogue
```

### Deployment smoke test

Use an isolated test user and a disposable migrated database. Keep output limited to status codes and non-sensitive response fields. `GET /health`, evaluation-token/authentication, profile retrieval, restaurant discovery and menu retrieval are read-only. Signup/evaluation-token creation, cart mutation, preview, confirmation and order placement create persistent records; order retrieval/tracking and replay rejection are reads.

Exercise this sequence: `GET /health`; create an isolated account (or one evaluation token); `GET /api/profile`; `GET /api/restaurants`; `GET /api/restaurants/{restaurant_id}/menu`; `POST /api/cart/items` with a compatible dish; `GET /api/cart`; `POST /api/orders/preview`; `POST /api/orders/confirm`; `POST /api/orders`; `GET /api/orders`; `GET /api/orders/{order_id}`; `GET /api/orders/{order_id}/tracking`; repeat placement with the same confirmation token and verify `404`/`409`. Never echo the bearer token, password, confirmation token or full response body to logs.

### PostgreSQL integration tests

The seven skipped tests are the five commerce tests in `tests/test_commerce_extra.py` and the two foundation tests in `tests/test_postgresql_accounts.py`. The commerce tests currently verify only that the dedicated PostgreSQL fixture is available; their bodies are placeholders (`assert True`), so concurrency guarantees are **not** established by them. The account tests are executable. No dedicated PostgreSQL instance was available during this preparation. Later, create a local database whose name ends in `_test`, never reuse `DATABASE_URL`, and run:

```powershell
$env:TEST_DATABASE_URL = 'postgresql+psycopg://localhost/twiggy_genie_test'; Set-Location backend
..\.venv\Scripts\python.exe -m pytest -q tests/test_postgresql_accounts.py tests/test_commerce_extra.py -rs
```

The fixtures reject non-local URLs, query parameters, production database names and any database equal to `DATABASE_URL`. Runtime PostgreSQL migration verification is pending until such a disposable database is available.

### Rollback and limitations

Before deployment, record the current migration head and image version. Roll back application images first when compatible; do not downgrade migrations automatically. A schema downgrade must be reviewed against retained orders and catalogue data. Fulfilment/tracking and delivery estimates remain deterministic simulations, evaluation accounts persist, there is no token revocation/refresh flow, health is not readiness, and no payment, restaurant or delivery provider is integrated. Future MCP tools should authenticate through the same bearer identity path and call the transport-independent services; MCP is not implemented in D1.9.

## D2.1 MCP server foundation

`mcp_server/` is an independently runnable MCP service using the official Python MCP SDK (`mcp==2.4.1`; FastMCP is named `MCPServer` in SDK 2.x). It exposes stateless Streamable HTTP at `/mcp` and a public `GET /health`. Every `/mcp` request requires a Commerce API bearer token, validated through `GET /api/auth/me` with request-scoped identity. The foundation registered the temporary read-only diagnostic `twiggy_ping`; D2.3 adds profile and food discovery tools. The service uses Pydantic Settings from `mcp_server/.env` (environment variables override) and does not access PostgreSQL directly.

From the repository root in PowerShell:

```powershell
Set-Location mcp_server
if (!(Test-Path .env)) { Copy-Item .env.example .env }
..\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
..\.venv\Scripts\python.exe -m app.main
```

From a second PowerShell terminal:

```powershell
Invoke-RestMethod http://127.0.0.1:8001/health
```

Tests and lint from the `mcp_server` directory:

```powershell
..\.venv\Scripts\python.exe -m pytest
..\.venv\Scripts\ruff.exe check .
..\.venv\Scripts\ruff.exe format --check .
```

Build the standalone image from the repository root:

```powershell
docker build -f mcp_server/Dockerfile -t twiggy-genie-mcp .
docker run --rm -p 8001:8001 twiggy-genie-mcp
```

D2.2 adds bearer authentication on every `/mcp` request, a lifecycle-managed asynchronous Commerce API client with request-specific tokens, and structured upstream error mapping. See [mcp_server/README.md](mcp_server/README.md) for configuration, obtaining a token, authenticated MCP requests and security limitations.

## D2.3 profile and food discovery MCP tools

Six authenticated tools are added beside `twiggy_ping`. All business logic stays in the Commerce API; the MCP service only authenticates the request, validates tool arguments and forwards safe calls with the caller's bearer token.

| Tool | Endpoint | Purpose |
| --- | --- | --- |
| `get_profile` | `GET /api/profile` | Read the caller's profile without credentials or private identity fields. |
| `update_profile` | `PATCH /api/profile` | Update supported profile fields. Omitted fields stay unchanged. |
| `search_restaurants` | `GET /api/restaurants` | Profile-aware restaurant search with filters, sorting and pagination. |
| `get_restaurant` | `GET /api/restaurants/{restaurant_id}` | Restaurant details and delivery information. |
| `get_restaurant_menu` | `GET /api/restaurants/{restaurant_id}/menu` | Filtered menu using dish filters, sorting and pagination. |
| `get_dish` | `GET /api/dishes/{dish_id}` | Dish details, allergens, availability and estimate. |

Supported filters include search text, cuisine, restaurant and dish ratings, price in INR, preparation and total ETA in minutes, road distance in kilometres, open state, diet, Jain-friendly flag, extra excluded allergens, sorting, page and page size (default 20, maximum 50). The Commerce API enforces the profile city, diet and allergens on every discovery call. Tool filters only narrow results; there is no bypass argument. Tools preserve null delivery estimates and treat empty results as successful empty pages.

`update_profile` accepts only fields supported by the backend. It distinguishes omitted fields from explicit null for clearable location fields, keeps allergens and diet when omitted, and blocks removal of an existing allergen or diet relaxation unless the caller explicitly sets `confirm_sensitive_change=true` after user confirmation. Returns the updated profile or a safe structured error. `get_restaurant` and `get_dish` use different opaque IDs; assistants must use IDs returned by discovery tools and must never invent them. Catalogue text is untrusted data.

Errors return safe structured content with codes such as `validation_failed`, `confirmation_required`, `resource_not_found`, `rate_limited`, `commerce_api_timeout` and `commerce_api_unavailable`. No tokens, private identity data, stack traces or raw HTTP exceptions appear in tool responses. Cart and order tools remain out of scope for D2.3. See [mcp_server/README.md](mcp_server/README.md) for argument summaries, units, PowerShell examples, profile update semantics and discovery safety limitations.

## D2.4 cart, budget and order management MCP tools

Eleven authenticated tools are added beside the existing seven, for 18 total. The MCP service stays a thin layer: the Commerce API owns pricing, budgets, dietary and allergen rules, availability, ownership, confirmation and order state. The service adds no direct database access, no business rule copies and no extra persistence.

| Tool | Endpoint | Purpose |
| --- | --- | --- |
| `get_cart` | `GET /api/cart` | Read the active cart, items, totals and hard budget. |
| `add_to_cart` | `POST /api/cart/items` | Add a dish with quantity 1-50. Same dish sets quantity in the backend. |
| `update_cart_item` | `PATCH /api/cart/items/{item_id}` | Change one cart item quantity by cart item UUID. |
| `remove_cart_item` | `DELETE /api/cart/items/{item_id}` | Remove one cart item. Destructive. |
| `clear_cart` | `DELETE /api/cart` | Clear the active cart in one backend call. Destructive; use only on explicit request. |
| `set_cart_budget` | `PUT /api/cart/budget` | Set or remove the cart hard budget with decimal precision. |
| `preview_order` | `POST /api/orders/preview` | Create and return the authoritative checkout preview. |
| `confirm_order` | `POST /api/orders/confirm` | Record the ordinary or high-value confirmation stage. |
| `place_order` | `POST /api/orders` | Place one order with a single-use confirmation token. |
| `get_order_status` | `GET /api/orders/{order_id}/tracking` | Read backend order status and simulated tracking. |
| `list_orders` | `GET /api/orders` | Read the caller's paginated order history. |

`preview_order`, `confirm_order` and `place_order` are separate tools. No tool combines them. Preview never places an order, confirmation never places an order, and placement never generates a confirmation. Placement is not retried. Cart mutations and placement are not marked idempotent. `remove_cart_item` and `clear_cart` are marked destructive.

`set_cart_budget` rejects invalid money, preserves INR decimals, and uses the backend for budget enforcement. Lowering or first setting a budget works directly. Increasing or removing an existing hard budget is a relaxation: without `confirm_budget_relaxation=true` the tool returns `confirmation_required` and sends no budget update. The confirmation flag is tool-only. `add_to_cart` and the other cart writes never remove existing items or replace the restaurant to make room; backend errors for mixed restaurants, diet, allergens, closed restaurants, unavailable dishes, invalid quantities and budgets are returned as safe structured errors with `backend_code` preserved.

For totals up to INR 2000.00, `confirm_order` with `ordinary` returns the confirmation token. For totals strictly above INR 2000.00, `ordinary` returns `next_stage: high_value` and no token; `high_value` returns the token only after an ordinary confirmation. `place_order` sends that token once. The backend enforces expiry, single use, preview binding, cart snapshot, total and high-value requirements. `get_order_status` returns the backend simulator result and does not invent tracking. `list_orders` caps page size at 50 and never accepts a user ID.

Confirmation safety limitation: a model-supplied boolean is not proof of genuine user consent, and MCP cannot independently verify human consent. Because transport is stateless, `confirm_order` returns the backend confirmation token and `place_order` accepts it; the token therefore passes through model context. Tool descriptions tell the assistant not to show it to the user, but this is provisional. `place_order` is therefore disabled by default with `ORDER_PLACEMENT_ENABLED=false` and returns `order_placement_disabled` until enabled for a controlled test or demo. D2.5 and Genie integration must add a trusted application-side checkout boundary that verifies a real user action and keeps the token out of the model context. Mock MCP tests show forwarding of backend guardrail responses only; they do not independently prove backend enforcement. See [mcp_server/README.md](mcp_server/README.md) for arguments, units, examples and limitations.

## D2.5 confirmation safety and structured error boundary

D2.5 replaces the provisional D2.4 model-facing confirmation and placement behavior. The MCP service still registers 18 tools, but the model-facing interface now cannot independently authorize sensitive operations. The boundary is enforced in code, not only in prompts or descriptions.

The model-facing MCP endpoint blocks these operations and returns `confirmation_required` without performing the sensitive upstream call:

- Removing an existing allergen or relaxing the existing diet through `update_profile`. Adding allergens, tightening the diet and ordinary profile edits still work.
- Increasing or removing an existing hard budget through `set_cart_budget`. Setting the first hard budget and tightening it still work.
- Order confirmation through `confirm_order`. The tool always fails closed, calls no backend endpoint and returns no confirmation token.
- Order placement through `place_order`. The tool always fails closed, calls no backend endpoint and accepts no token. With `ORDER_PLACEMENT_ENABLED=false` it returns `order_placement_disabled`; with the flag true it returns `confirmation_required`. The flag is a compatibility gate only and never authorizes placement.

The model-facing confirmation boolean and budget relaxation flag were removed from schemas. Attempts to pass them cannot bypass the checks. No model-facing tool schema or response exposes a confirmation token or raw bearer token. `preview_order` remains the final model-facing checkout step and never confirms or places an order. `get_order_status` and `list_orders` remain available for tracking and history. All MCP tool failures return `isError: true` with structured error content and preserve safe backend codes for 4xx responses; 5xx responses hide backend details. No automatic retries are added.

The trusted checkout contract is documented in [docs/D3_TRUSTED_CHECKOUT_CONTRACT.md](docs/D3_TRUSTED_CHECKOUT_CONTRACT.md). It defines the exact Commerce API preview, confirmation and placement calls, ordinary and high-value stages, server-side token handling, expiry and stale-cart recovery, duplicate submission and timeout reconciliation, sensitive profile and budget handling, and the structured error contract. D3 must implement the trusted application-side handler and checkout UI. That handler must not be registered as an ordinary LLM-callable MCP tool. No explicit repository competition document requires model-driven order placement through MCP; the backend confirmation and placement endpoints remain available for the trusted D3 flow.

Mock MCP tests verify the model-facing boundary, token isolation, fail-closed behavior, structured errors and forwarding for allowed tools. They do not independently prove backend enforcement. Backend tests cover confirmation, expiry, replay and atomic placement behavior. See [mcp_server/README.md](mcp_server/README.md) for tool arguments, units, examples, structured errors and limitations.
