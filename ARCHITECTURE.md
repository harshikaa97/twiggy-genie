# Twiggy Genie architecture

One FastAPI process owns the synchronous SQLAlchemy/psycopg persistence layer. Health is a process liveness check, not database readiness. Alembic alone owns schema changes; app startup does not create tables. PostgreSQL stores timezone-aware instants; clients should render them in UTC. Monetary amounts are INR decimals with two fractional digits.

## Ownership and relationships

A user has at most one profile and one active cart (partial unique index), with historical carts and orders retained. Each dish belongs to one restaurant and has zero or more distinct canonical allergen tokens. Cart items reference dishes and are unique per cart/dish. Confirmations reference a user, cart and its version and record a snapshot hash, total, stage, expiry and consumption time. Orders reference a user and restaurant and uniquely reference both a cart and a confirmation. Order items retain the dish reference, name and unit price at purchase.

## Boundaries for later milestones

HTTP routes and future authenticated MCP tools will call the same commerce service with an authenticated user identity. Repositories will receive synchronous sessions; the service owns transaction boundaries. Neither transport nor the Genie agent may write orders directly. The service must enforce single-restaurant cart contents, ownership across referenced rows, quantity, budget (default ₹500), availability and dietary constraints. The database does not infer those cross-row rules from foreign keys.

At checkout, revalidate the current cart, version, total, stage and snapshot inside the placement transaction. Ordinary confirmation expires after five minutes; totals strictly above ₹2,000 require an additional confirmation. Consume the winning confirmation atomically. Unique order links prevent duplicating a cart or confirmation. No checkout logic or tools are implemented in D1.2.

## Catalogue and simulator policy

- JSON is the canonical seed source; preserve the original restaurant and dish IDs. Do not distribute raw data until rights are confirmed.
- An explicit empty dish allergen array means **no known allergens in this synthetic dataset**. Missing, null, malformed or unrecognized allergen data must fail closed: reject the dish before insertion; never silently convert unknown to zero child rows.
- Apply allergy exclusions independently of diet. Veg accepts veg only; Jain additionally requires the Jain flag; eggetarian accepts veg or egg; nonveg has no vegetarian restriction. Never use names or descriptions to override structured checks.
- Restaurant descriptions are untrusted and must never enter agent-facing context. Future tools must project allowlisted fields. `is_open` is authoritative, including when posted hours cross midnight.
- Approximate travel minutes as Haversine distance in km × road factor (1.3) / speed (25 km/h) × 60. Add preparation minutes; this is not live traffic. Evaluation profiles may omit address and use documented city-centre coordinates for an estimate, not an invented delivery address. Require a delivery address at placement.

## D1.4 identity and profile safety

Signup inserts the normalized user email, Argon2 password hash and profile in one transaction. The unique email constraint arbitrates concurrent signups; a duplicate returns 409 after rollback. Login returns the same 401 response for a wrong password and an unknown account. Access JWTs contain only the signed subject (user UUID), issue time and expiry. The REST bearer dependency delegates to `app.services.accounts.authenticate_token(session, settings, token)`; future MCP requests must use this same transport-independent function and a fresh request-scoped session. Never trust a caller-provided user ID. Scope every profile read and write to the resolved user.

Profile edits are explicit REST account operations, never agent-callable MCP tools. PATCH locks the profile row and updates only explicitly supplied fields. Changing address or city clears coordinates unless the request supplies a replacement pair. For future cart reads/mutations, preview and placement, reload the current profile and check every item against its diet, allergens, budget and delivery constraints. Bind confirmations to the relevant profile state as well as the cart snapshot; reject stale confirmations and require a new preview. Serialize placement checks with concurrent profile updates in the placement transaction. Neither an old JWT nor an unchanged cart version proves the current profile is safe.

Each public evaluation request creates an ordinary user with a fresh UUID-based internal email and a random internal password. The profile has no delivery address. Initial city-centre coordinates (latitude, longitude) are estimates only:

| City | Latitude | Longitude |
| --- | ---: | ---: |
| Bengaluru | 12.9716 | 77.5946 |
| Chennai | 13.0827 | 80.2707 |
| Delhi | 28.6139 | 77.2090 |
| Hyderabad | 17.3850 | 78.4867 |
| Mumbai | 19.0760 | 72.8777 |
| Pune | 18.5204 | 73.8567 |

Keep the evaluation route public for judging. Unrestricted issuance can consume CPU (Argon2) and database space; monitor traffic and storage without imposing a judge-breaking rate limit. Tokens expire but accounts persist. Use HTTPS and do not log bearer headers, request bodies or token responses. There is no individual token revocation, refresh flow or email verification; secret rotation invalidates all outstanding JWTs.

## D1.4.1 deployment and test boundaries

Set APP_ENV explicitly in deployment (for example, production). Every environment other than development or test checks the signing key at app creation; health in development still needs neither a database nor a signing key. Authentication always checks the key. Length and placeholder checks are not an entropy test: provision a randomly generated key.

Session teardown rolls back on exceptions and always closes; services, not the dependency, decide when writes commit. Signup and evaluation receive fresh sessions and hash before beginning a transaction or issuing SQL. Unknown and incorrect logins each perform one Argon2 verification; this does not guarantee identical end-to-end latency.

PostgreSQL revision 0002_profile_allergens adds a validated CHECK on the existing non-null text array. Empty arrays remain valid. Existing invalid rows cause the upgrade to fail, not to rewrite data. Plan for the validation scan and table lock. SQLite uses JSON and intentionally omits the PostgreSQL array CHECK; its race test is not proof of PostgreSQL concurrency behavior. Run the optional PostgreSQL tests with TEST_DATABASE_URL set to a dedicated local PostgreSQL database with a distinct name ending in _test, no connection query parameters, and permission to create a temporary schema. The fixture removes only its own generated schema. Do not point it at Neon.

Application error logs include route templates and traceback frame locations, not exception messages, parameters or request contents. Configure host/proxy access logs separately to avoid recording sensitive URLs or headers. CORS behavior was not changed: restrict production origins, allowed methods and allowed headers during deployment.

## D1.5 discovery and ETA

The catalogue repository joins restaurants to qualifying dishes and groups by restaurant before calculating the fastest qualifying preparation time. Diet filters intersect, allergen exclusions combine, and every dish predicate applies to the same dish. PostgreSQL returns only city-scoped restaurant aggregates; the service applies distance and ETA constraints before counting, sorting and slicing these candidates. Menus count and paginate in SQL and fetch allergens in one batch for the page. No catalogue request writes data.

Travel is estimated from current profile coordinates, including city-centre coordinates persisted for addressless evaluation accounts. Do not invent new coordinates if a location edit has cleared them. Missing coordinates or a closed restaurant yields no ETA; an ETA ceiling excludes unknown ETAs. A distance ceiling similarly excludes unknown distances. Road distance uses the unrounded Haversine result times the road factor. Display distances in km to three decimal places; round travel upward to whole minutes and add integer preparation minutes. Restaurant ETA is a minimum, not a promise for every dish. For future multi-item orders at one restaurant, use the maximum selected preparation time (parallel preparation) plus travel once. This is not live traffic or a delivery guarantee.

## D1.6 centralized deterministic guardrails

`app/guardrails/` holds typed result schemas and reusable policy primitives for discovery, cart operations, previews, placement and future MCP tools. It depends only on structured fields, Pydantic models and Decimal arithmetic. No policy decision uses an LLM, free-text descriptions, natural-language parsing, external APIs or agent compliance.

### Result and violation model

`GuardrailResult` contains a list of `Violation` objects and computes `allowed` as false when any violation has `severity = blocking`. Primary blockers: `DIET_VIOLATION`, `ALLERGEN_CONFLICT`, `UNKNOWN_ALLERGEN_DATA`, `INVALID_DIETARY_DATA`, `RESTAURANT_CLOSED`, `CITY_MISMATCH`, `DISH_RESTAURANT_MISMATCH`, `INVALID_QUANTITY`, `MIXED_RESTAURANT_CART`, `CART_EMPTY`, `INVALID_AMOUNT`, `BUDGET_EXCEEDED` (hard budget), `CONFIRMATION_REQUIRED`, `CONFIRMATION_EXPIRED`, `CONFIRMATION_ALREADY_USED`, `CONFIRMATION_STALE`, `CONFIRMATION_SNAPSHOT_MISMATCH`, `CONFIRMATION_TOTAL_MISMATCH`, `ADDITIONAL_CONFIRMATION_REQUIRED`. `BUDGET_EXCEEDED` for the profile default budget is a warning. Ownership failures use generic `CART_NOT_FOUND`, `CONFIRMATION_NOT_FOUND` or `RESOURCE_NOT_FOUND` codes and do not reveal another user's records.

### Authoritative dietary policy

`dietary.DIET_RULES` is the single source of truth for both in-memory checks and SQL predicates: veg accepts veg; Jain accepts Jain-friendly veg; eggetarian accepts veg and egg; nonveg accepts all three valid categories. Invalid or missing profile diet raises or returns `INVALID_DIETARY_DATA` instead of defaulting to nonveg. Invalid dish categories and non-boolean Jain flags fail closed. A request diet or `jain_friendly` filter intersects with the profile rule, so extra constraints can only narrow. Discovery calls `sql_profile_diet_conditions`, while guardrail checks call `dish_diet_violations`; parity tests assert both agree.

### Allergen policy

Canonical tokens are the seven stored tokens. `app.guardrails.allergens` owns the alias normalization that authentication reuses. Effective exclusions are the union of profile allergens and additional exclusions. Explicit empty dish allergen lists are valid under the validated ingestion invariant. Missing, null, non-list or unknown allergen data fails closed with `UNKNOWN_ALLERGEN_DATA`; unknown tokens are never discarded. SQL also excludes rows with unknown allergen tokens and returns no dishes when profile allergen data is invalid. Empty normalized child tables cannot distinguish missing source data from explicitly empty source data; the ingestion validator is the provenance guarantee. Diet and allergen checks are independent; vegetarian or Jain status is never allergen proof. Discovery calls `sql_allergen_conditions`, matching `dish_allergen_violations` in memory.

### Availability, cart and budget primitives

`is_open` is the sole ordering availability flag; `open_hours` is never used to derive availability. `availability` separates browsing eligibility (city-scoped, closed restaurants allowed) from ordering eligibility (city-scoped, open required). `cart` primitives validate integer quantities 1..50, reject booleans/floats/zero/negatives, enforce one restaurant, require a nonempty cart at checkout, validate dish-to-restaurant consistency, and verify every line against diet and allergens without removing items. Subtotals use Decimal server prices only; client totals and prices are never trusted.

`budget.evaluate_budget` returns total, applicable budget, budget type, whether exceeded, amount over and violations. The profile default budget is a warning threshold; an explicit hard budget is binding and blocking. Equality is within budget. Values must be finite and nonnegative. Hard budgets must be persisted or carried through future checkout state; D1.6 does not enforce them across requests, and no LLM may override them.

### Confirmation and ownership primitives

`confirmations.validate_confirmation` checks missing, expired, consumed, ownership, cart ownership, cart version, snapshot hash, total and stage. Timestamps are timezone-aware UTC; naive expiry fails closed and naive `now` raises. Expiry uses the configured `confirmation_ttl_seconds` via `confirmation_expiry`. Totals at or below INR 2000.00 require ordinary confirmation; totals strictly above INR 2000.00 require the `high_value` stage and otherwise return `ADDITIONAL_CONFIRMATION_REQUIRED`. Wrong user or wrong cart returns a generic `CONFIRMATION_NOT_FOUND`; wrong cart owner returns `CART_NOT_FOUND`.

`ownership` accepts the authenticated user identity and returns non-enumerating failures. Future services must also scope database queries by `user_id` rather than loading arbitrary rows and checking ownership after. These primitives do not issue or consume confirmations, lock rows or prevent replay or concurrency races.

### D1.7 enforcement points and limitations

D1.6 implements reusable validation only. D1.7 must enforce the same guardrails inside cart mutation, order preview, placement and future MCP tool boundaries using the authenticated user. It must persist or carry explicit hard budgets, reload the current profile in the placement transaction, recompute prices and totals server-side, enforce ordinary versus high-value confirmation stages, consume the winning confirmation atomically, and serialize against profile or cart changes. Unique order links remain the final duplicate guard. D1.6 does not provide cart or order APIs, persistence, token issuance, consumption, transaction locking, replay protection or concurrency guarantees.

## D1.7 commerce engine

Cart state is user-scoped with a partial unique index on active carts. Hard budgets persist on the carts table. Checkout previews are stored in order_previews with snapshot hash, total and required stages. Confirmations are stored in order_confirmations with preview linkage. Order placement consumes the confirmation atomically and marks the cart ordered; unique constraints on cart_id and confirmation_id prevent duplicate orders. Placement locks the profile and cart rows for serialization. Order items retain immutable dish name and unit price snapshots. Money uses Decimal throughout.

## D1.8 deterministic order status simulator

### Order status lifecycle

Order statuses reuse the existing persisted enum:

`PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED`

`CANCELLED` is terminal and is never advanced. `DELIVERED` is terminal. Newly placed
orders start in `PLACED`. Statuses never regress.

### Simulation architecture

Fulfilment and tracking are simulated. No real restaurant, payment, delivery partner
or external API is used. Progression is derived at read time from the persisted
`placed_at` timestamp and a deterministic `FulfilmentSchedule`. Nothing is persisted
and no background thread, sleep, Celery, Redis or cron job runs. The same input and
clock always produce the same status, and progression survives application restarts
because it is recomputed from persisted timestamps. Concurrent reads cannot create
invalid transitions because reads are side-effect free.

### Stage timing configuration

Timing is configured through `ORDER_SIMULATION_INTERVAL_SECONDS` (default 30) and
optional demo flags. Each lifecycle transition uses the configured interval. Demo
mode may be enabled with `ORDER_SIMULATION_DEMO_MODE=true` or
`ORDER_SIMULATION_FAST_DEMO=true`, which uses a one-second interval without
changing business logic. Configuration values are validated; negative, invalid or
inconsistent durations are rejected.

### Tracking API contract

Authenticated endpoints:

- `GET /api/orders` — order history with simulated `status`.
- `GET /api/orders/{order_id}` — order details with simulated `status`.
- `GET /api/orders/{order_id}/tracking` — detailed tracking payload.

Tracking responses include `order_id`, `current_status`/`status`, `placed_at`,
`estimated_delivery_at`, `status_timeline`, `completed_stages`, `remaining_stages`,
`is_terminal` and a simulated-tracking indication. Lookups are scoped to the
authenticated user; inaccessible or missing orders return a non-enumerating 404.
Confirmation tokens are never exposed.

### User isolation

Every order lookup filters by `user_id` in the database query and returns a generic
`order_not_found` response for inaccessible orders. No other user's information is
exposed and immutable item/price snapshots are preserved.

### Future MCP integration point

`app.services.order_simulator.track_order` (also available as
`app.services.commerce.get_order_tracking_service`) is transport-independent and
accepts an injectable clock. Future authenticated MCP tools can call it directly
with a request-scoped session and resolved user identity.

### Known limitations

- Fulfilment and tracking are simulated and are not live delivery data.
- Delivery estimates are deterministic approximations, not guarantees.
- Cancelled orders are not implemented as a user action in this milestone.

## D1.9 deployment boundary

Deployment is intentionally provider-neutral. The repository contains a minimal [Dockerfile](./Dockerfile) for the backend runtime and no Compose file or provider-specific infrastructure. The image installs only `backend/requirements.txt`, uses `/app/backend`, binds Uvicorn to `0.0.0.0`, honors `PORT`, and disables access logging. Migrations and catalogue seeding are explicit release/operator actions; startup never creates tables or mutates catalogue data.

Production must set `APP_ENV=production`, an explicit PostgreSQL `DATABASE_URL`, a random `JWT_SECRET_KEY` of at least 32 bytes, explicit `CORS_ORIGINS`, and the documented authentication, evaluation-token, confirmation, delivery and simulation settings. `CORS_ORIGINS` accepts a JSON array, a single HTTP/HTTPS origin, or comma-separated HTTP/HTTPS origins; one balanced pair of accidental surrounding quotes is tolerated, while malformed values, paths and production wildcards are rejected. The settings loader rejects the development localhost database default and empty production CORS configuration. `EVALUATION_TOKENS_ENABLED` defaults to true for competition judging and can disable the public evaluation route without affecting normal signup/login.

The `GET /health` endpoint is liveness-only and does not open a database connection. Run `alembic upgrade head` as a controlled release step, then run `scripts.seed_catalogue` only after validating the dataset and target. Seeding uses PostgreSQL upserts and one transaction, replaces allergen links only for incoming dishes, preserves absent catalogue rows, and does not delete users, profiles, carts or orders. Keep `DATABASE_URL` and `TEST_DATABASE_URL` distinct; never point PostgreSQL integration tests at Neon or another shared database.

The seven PostgreSQL-gated tests are opt-in. The two account tests are executable. The five commerce tests currently contain fixture setup plus placeholder assertions and therefore do not prove concurrent placement/cart/profile guarantees. A future milestone must replace those assertions with real multi-connection tests before claiming those guarantees. No disposable PostgreSQL server was available during D1.9, so live migration and PostgreSQL integration verification remain pending.

For smoke testing, use an isolated user and verify health, authentication/evaluation token, profile, discovery, menu, compatible cart mutation, cart retrieval, preview, explicit confirmation, placement, order retrieval, tracking and confirmation replay rejection. Creation of the account, cart, preview, confirmation and order is persistent; health and GET operations are read-only. Do not log credentials, bearer/confirmation tokens, request bodies or SQL parameters.

Future MCP transports must reuse the authenticated user resolution and the existing transport-independent account, discovery, commerce and tracking services with request-scoped sessions. MCP and Genie are outside D1.9.
