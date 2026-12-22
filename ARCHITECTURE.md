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
