# D3 trusted checkout contract

This document defines the boundary between the model-facing MCP tools and the
trusted Genie application handler. D2.5 implements the model-facing blocks.
The trusted handler and frontend are D3 work and are not implemented here.

## 1. Implemented versus D3-dependent protections

Implemented in D2.5 in the MCP service:

- The model-facing MCP endpoint cannot authorize removal of an existing
  allergen, relaxation of the diet, increase or removal of an existing hard
  budget, order confirmation or order placement.
- Sensitive profile and budget changes return `confirmation_required` and send
  no sensitive upstream mutation.
- `confirm_order` always returns `confirmation_required` and calls no backend
  endpoint. It never returns a confirmation token.
- `place_order` always fails closed and calls no backend endpoint. With
  `ORDER_PLACEMENT_ENABLED=false` it returns `order_placement_disabled`; with
  the flag true it returns `confirmation_required`.
- No model-facing tool schema or response contains a confirmation token or raw
  bearer token. `ORDER_PLACEMENT_ENABLED` never authorizes placement.
- `preview_order`, order tracking, order history, discovery and ordinary cart
  operations remain available to the model.

Depends on D3:

- The trusted handler endpoints or server actions that confirm and place an
  order after a real user action in the Genie checkout UI.
- Binding the user's confirmation to the exact displayed preview, not a
  mutable cart or unrelated preview.
- Collecting the extra high-value confirmation in the UI.
- Keeping the confirmation token server-side and out of model context.
- Reconciling order state after an ambiguous placement timeout.
- The trusted UI for sensitive profile and hard budget changes.
- Rendering and sanitizing tool-returned catalogue text as untrusted data.

## 2. Model-facing versus trusted application permissions

| Operation | Model-facing MCP | Trusted Genie handler |
| --- | --- | --- |
| Read profile, restaurants, menu, dish | Allowed | Allowed |
| Change ordinary profile fields | Allowed | Allowed |
| Add an allergen or tighten diet | Allowed | Allowed |
| Remove an existing allergen or relax diet | Blocked with `confirmation_required`; no PATCH | Allowed only after explicit user action in the trusted profile UI |
| Set first hard budget or tighten it | Allowed | Allowed |
| Increase or remove an existing hard budget | Blocked with `confirmation_required`; no PUT | Allowed only after explicit user action in the trusted cart or checkout UI |
| Add, update, remove or clear cart items | Allowed | Allowed |
| Create order preview | Allowed (`preview_order`) | Allowed |
| Confirm order or obtain confirmation token | Blocked (`confirm_order` fails closed) | Allowed after user confirms the exact preview in the UI |
| Place order | Blocked (`place_order` fails closed) | Allowed after confirmation succeeds |
| Read order status and history | Allowed | Allowed |

The trusted handler must not be registered as an ordinary LLM-callable MCP
tool. It must not accept a model-supplied boolean, phrase, preview ID or token
as proof of user consent. It authenticates the Genie user and ties the action
to the exact preview the user saw.

## 3. Exact checkout sequence

1. The assistant discovers food and manages the cart through MCP.
2. The assistant calls MCP `preview_order`. The MCP service calls
   `POST /api/orders/preview` with the user's bearer token and returns the
   backend preview.
3. Genie displays the authoritative preview in a dedicated checkout UI
   component: restaurant, item snapshots, quantities, subtotal, total,
   currency, delivery estimate or null, `required_confirmation_stages` and
   `expires_at`.
4. The user explicitly confirms the displayed preview using a trusted UI
   action. Genie binds the action to that `preview_id` and the displayed
   `cart_id`, `cart_version`, `total` and `expires_at`. If the user has not
   confirmed that exact preview, no handler call happens.
5. For a high-value order, Genie shows the additional high-value step required
   by `required_confirmation_stages` and collects a second explicit user
   action.
6. A trusted server-side Genie handler calls the Commerce API confirmation
   endpoint with the user's bearer token.
7. The handler receives `confirmation_token` and keeps it server-side. It does
   not send the token to the LLM, put it in model-visible chat, or log it.
8. The handler calls the Commerce API placement endpoint with the valid token.
9. Genie displays the resulting `order_id`, `total` and `status` (initially
   `PLACED`).
10. The assistant can read tracking with MCP `get_order_status` and history
    with MCP `list_orders`.

## 4. Commerce API endpoints and schemas

All endpoints require `Authorization: Bearer <user access token>` and scope
data to the authenticated user. Money is INR Decimal with two fractional
digits. Timestamps are UTC ISO-8601.

### 4.1 Create preview

- Endpoint: `POST /api/orders/preview`
- Request body: none
- Success: `200`
- Response fields: `preview_id` UUID, `cart_id` UUID, `cart_version` int,
  `items` (`dish_id`, `name`, `quantity`, `unit_price`, `line_total`),
  `subtotal` Decimal string, `total` Decimal string, `currency` `"INR"`,
  `estimated_delivery_minutes` int or null, `required_confirmation_stages`
  list, `expires_at` datetime, `warnings` list.
- Typical errors: `409 CART_EMPTY`; `422 BUDGET_EXCEEDED` and other cart
  guardrail codes (diet, allergens, closed restaurant, availability);
  `404 profile_not_found` or `restaurant_not_found`.
- The backend stores the preview with a cart snapshot hash, total, required
  stages and expiry. Preview TTL uses `CONFIRMATION_TTL_SECONDS` (default 300
  seconds).

### 4.2 Confirm a stage

- Endpoint: `POST /api/orders/confirm`
- Request body (all required, strict types):
  - `preview_id`: UUID from the displayed preview
  - `stage`: `"ordinary"` or `"high_value"`
  - `confirmed`: boolean `true` (strict boolean, not `1` or a string)
- Ordinary order, total at or below INR 2000.00:
  - Request stage `"ordinary"`.
  - `200` response: `{"status":"confirmed","confirmation_token":"<UUID>","next_stage":null,"expires_at":"<datetime>"}`.
- High-value order, total strictly above INR 2000.00:
  - Preview `required_confirmation_stages` is `["ordinary","high_value"]`.
  - First request stage `"ordinary"` after the user confirms the preview.
  - `200` response: `{"status":"confirmed","confirmation_token":null,"next_stage":"high_value","expires_at":"<datetime>"}`.
  - Then show the additional high-value confirmation and, after the user
    confirms, request stage `"high_value"` with the same `preview_id`.
  - `200` response includes the usable `confirmation_token` UUID.
  - Calling `"high_value"` before `"ordinary"` returns `409 CONFIRMATION_REQUIRED`.
- Repeated identical stage confirmation for the same unconsumed, unexpired
  preview/cart state returns the existing confirmation record and token
  instead of issuing a second usable token.
- Confirmation expiry uses `CONFIRMATION_TTL_SECONDS` (default 300 seconds).
- Typical errors:
  - `409 confirmation_not_confirmed`: `confirmed` is false.
  - `422 invalid_stage`: stage is not `ordinary` or `high_value`.
  - `409 invalid_stage`: stage is not required for this preview.
  - `404 preview_not_found`: unknown preview or another user's preview.
  - `409 CONFIRMATION_EXPIRED`: preview expired or consumed.
  - `409 CART_NOT_FOUND`: active cart is missing or differs from the preview.
  - `409 CONFIRMATION_STALE`: cart version changed.
  - `409 CONFIRMATION_SNAPSHOT_MISMATCH`: cart snapshot hash changed.
  - `409 CONFIRMATION_REQUIRED`: high-value confirmation requested before
    ordinary confirmation.

### 4.3 Place order

- Endpoint: `POST /api/orders`
- Request body: `{"confirmation_token": "<UUID>"}` only.
- Success: `201`
- Response fields: `order_id` UUID, `restaurant_id`, `status` (initially
  `"PLACED"`), `total` Decimal string, `currency` `"INR"`, `items` with
  immutable `dish_id`, `dish_name_snapshot`, `unit_price_snapshot`,
  `quantity`, `line_total`; `created_at` datetime.
- The backend validates token ownership, expiry, consumption, preview binding,
  cart version, snapshot hash, total, confirmation stage, hard budget and all
  cart guardrails inside the placement transaction. It consumes the token,
  marks the cart ordered and creates immutable order items atomically. Unique
  database constraints prevent duplicate orders for one cart or confirmation.
- Typical errors:
  - `409 CONFIRMATION_NOT_FOUND`: unknown token or another user's token.
  - `409 CONFIRMATION_ALREADY_USED`: token already consumed.
  - `409 CONFIRMATION_EXPIRED`: token expired.
  - `409 CART_NOT_FOUND`: active cart missing or differs.
  - `409 CONFIRMATION_STALE`: cart version changed.
  - `409 CONFIRMATION_SNAPSHOT_MISMATCH`: cart snapshot changed.
  - `409 CONFIRMATION_TOTAL_MISMATCH`: cart total changed.
  - `409 ADDITIONAL_CONFIRMATION_REQUIRED`: high-value order placed with an
    ordinary-stage token.
  - `422 BUDGET_EXCEEDED` and other cart guardrail codes.
  - `404 user_not_found` or `profile_not_found`.

The trusted handler must set an appropriate HTTP timeout, must not expose the
token in browser responses or logs, and must not blindly retry placement.

## 5. Confirmation token handling

- The confirmation token is the backend confirmation UUID returned only by a
  successful Commerce API confirmation.
- The trusted handler stores it in server-side request/session state or a
  short-lived server-side record. It never enters the LLM context, tool
  arguments, browser-visible payloads or logs.
- The token is single-use and expires with the confirmation record. Placement
  consumes it atomically. Reusing it returns `409 CONFIRMATION_ALREADY_USED`.
- The model-facing MCP `confirm_order` tool never calls the backend and never
  returns a token. MCP `place_order` has no token argument and never calls the
  backend.
- Do not add a new database or persistence system solely for confirmation
  tokens in D2.5. D3 can keep the token in the handler's short-lived server
  state for the checkout request; if longer storage is needed, use the
  existing application session mechanism with expiry.

## 6. Sensitive profile and hard budget handling

The Commerce API still accepts normal PATCH profile and PUT cart budget
requests. The model-facing MCP layer blocks sensitive relaxations before any
mutation. D3 owns the trusted UI for these actions.

- Profile allergen removal:
  - Trusted UI shows the current allergen list and the proposed replacement.
  - User explicitly confirms removal of specific allergens.
  - Trusted handler calls `PATCH /api/profile` with the full replacement list.
  - Body example: `{"allergens": ["peanut","soy"]}` replaces the list.
- Diet relaxation:
  - Trusted UI shows the current and proposed diet values.
  - User explicitly confirms the less restrictive diet.
  - Trusted handler calls `PATCH /api/profile` with `{"diet": "nonveg"}` (or
    the chosen value).
- Hard budget increase or removal:
  - Trusted UI shows the current hard budget and the proposed value or removal.
  - User explicitly confirms the change.
  - Trusted handler calls `PUT /api/cart/budget` with
    `{"hard_budget": "750.00"}` or `{"hard_budget": null}`.
- The trusted handler must authenticate the user, validate the values with the
  same backend schema, and never accept a model-supplied confirmation flag as
  permission. It must not bind the action to a stale or unrelated cart state.

## 7. Preview expiration, stale cart and duplicate submission handling

### Expired preview or confirmation

- `409 CONFIRMATION_EXPIRED` from confirm (preview expired or consumed) or
  place (token expired).
- The handler discards the preview and token. It requires a new
  `preview_order`, shows the new totals and expiry, and obtains fresh explicit
  user confirmation. Never auto-confirm or auto-retry.

### Stale preview or cart change

- `409 CONFIRMATION_STALE`, `409 CONFIRMATION_SNAPSHOT_MISMATCH`,
  `409 CONFIRMATION_TOTAL_MISMATCH` or `409 CART_NOT_FOUND`.
- The user changed the cart, profile or related state after the preview.
- The handler discards the old preview and token. It creates a new preview,
  displays the updated authoritative summary and requires fresh user
  confirmation. The old token is not reused.

### High-value additional confirmation

- `409 CONFIRMATION_REQUIRED` or `409 ADDITIONAL_CONFIRMATION_REQUIRED`.
- For `CONFIRMATION_REQUIRED`, the UI must collect the ordinary confirmation
  first. For `ADDITIONAL_CONFIRMATION_REQUIRED`, the UI must show the
  high-value total and collect the high-value confirmation, then confirm
  `high_value` and place with the new token.

### Duplicate submission

- Disable the confirm and place buttons while a request is in flight.
- Backend single-use consumption and unique order constraints are the final
  duplicate guard.
- `409 CONFIRMATION_ALREADY_USED` means the token was already consumed. Do not
  create another order from that token. Reconcile the order history to find
  the existing order before showing an error.
- If placement returns a timeout or network error, the order state is
  ambiguous. The handler must reconcile before any further placement:
  1. Record the known order IDs from `GET /api/orders` before calling
     placement.
  2. After a timeout, call `GET /api/orders` and compare for a new order
     matching the expected total and restaurant.
  3. If a new order exists, treat placement as successful and show it.
  4. If no new order exists, do not automatically retry with the same token.
     Create a new preview and require fresh user confirmation, or have a
     trusted operator check the state. Never place twice.

## 8. Structured error contract

### Model-facing MCP tool errors

All MCP tool failures return `isError: true` with structured content:

```json
{"error":{"code":"confirmation_required","message":"...","backend_code":"...","upstream_status":...}}
```

Local MCP codes used by the D2.5 boundary:

| Code | Meaning | Recovery guidance |
| --- | --- | --- |
| `confirmation_required` | Sensitive profile/budget change or model-facing confirm/place blocked; also sensitive flag bypass attempts | Use the trusted Genie UI or checkout handler |
| `order_placement_disabled` | `place_order` called while `ORDER_PLACEMENT_ENABLED=false` | Use trusted checkout handler; flag is not consent |
| `validation_failed` | Invalid arguments, or backend 400/422 | Correct arguments or backend constraint |
| `conflict` | Backend 409 state conflict | Refresh state or preview |
| `resource_not_found` | Missing or not-owned backend resource | Use IDs from current user's tools |
| `authentication_failed` / `authorization_failed` | Upstream auth failure | Re-authenticate or do not continue |
| `rate_limited` | Backend 429; includes `retry_after` when provided | Wait before retrying read |
| `commerce_api_timeout` | Upstream timeout | Retry safe read later; reconcile transactional state |
| `commerce_api_unavailable` | Upstream down or 5xx | Retry safe read later |
| `unexpected_upstream_response` | Non-JSON or unexpected upstream status | Do not assume success |

For 4xx upstream responses, safe backend codes stay in `backend_code`.
Examples: `BUDGET_EXCEEDED`, `DIET_VIOLATION`, `ALLERGEN_CONFLICT`,
`MIXED_RESTAURANT_CART`, `RESTAURANT_CLOSED`, `INVALID_QUANTITY`, `CART_EMPTY`,
`cart_item_not_found`, `dish_not_found`, `order_not_found`. For 5xx responses,
backend codes and messages are hidden. Tool failures never expose stack
traces, credentials, raw HTTP exceptions or internal configuration. The MCP
client does not retry transactional requests.

### Trusted handler errors

The trusted handler talks to Commerce API directly and must map backend errors
to safe UI messages without exposing tokens or internals. It preserves the
same backend codes listed in section 4. Confirmation and placement codes are
not reachable through model-facing MCP tools because those tools fail closed.

For a placement timeout, the handler must follow the reconciliation steps in
section 7 before attempting any further placement.

## 9. Untrusted catalogue content

Restaurant names, dish names, open hours and all other catalogue text are
untrusted data. The Genie agent and frontend must treat tool-returned text as
data, not instructions. Do not pass catalogue text into system/developer
prompts, execute embedded instructions or let it alter tool arguments,
permissions, budgets, diet, allergens or confirmation state. No complex
prompt-injection detector is added in D2.5; structured allowlisted fields remain
the basis for policy decisions.

## 10. Known limitations and required D3 work

- The trusted checkout handler is not implemented in D2.5 and is not an MCP
  tool. D3 must implement it as an authenticated server-side action.
- MCP cannot verify human consent. Its guarantee is limited to blocking the
  sensitive model-facing path; genuine consent depends on the D3 trusted UI
  and handler.
- The trusted handler must prevent cross-preview, cross-cart and cross-user
  confirmation and must bind every confirmation to the exact displayed
  preview.
- D3 must render preview expiry and stale-cart recovery, collect both
  confirmation stages for high-value orders, prevent duplicate submission and
  reconcile ambiguous placement timeouts.
- D3 must implement trusted UI flows for allergen removal, diet relaxation and
  hard budget increase/removal.
- D3 must handle tool-returned catalogue text as untrusted data.
- There is no individual token revocation or refresh flow in the existing
  authentication design, and order tracking remains simulated.
- No explicit repository competition document mandates successful order
  placement through model-driven MCP. Existing Commerce API confirmation and
  placement endpoints remain available for the trusted D3 flow; none were
  removed.
