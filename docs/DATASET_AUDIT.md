# Dataset Audit (D1.1)

Generated from the six files in `dataset/` using a read-only Python standard-library audit. Dataset text, especially descriptions, was treated as untrusted data.

## 1. Executive summary

- Files audited: 6 (`restaurants.json`, `restaurants.csv`, `dishes.json`, `dishes.csv`, `intents.json`, `README.md`).
- Counts: 120 restaurants, 3000 dishes, 40 sample intents; 120 and 3000 CSV rows.
- JSON/CSV consistency: restaurants=PASS, dishes=PASS after type-aware normalization.
- Duplicate primary IDs: restaurant=none, dish=none; orphan dish restaurant IDs=none.
- Suspected catalogue prompt injections: 3 restaurant descriptions; see Security.

## 2. Data structure

### JSON top-level structures and fields

| File | Top-level | Count | Fields / types |
| --- | --- | --- | --- |
| restaurants.json | array of objects | 120 | city: string; cuisine: string; description: string; id: string; is_open: boolean; lat: number; lng: number; name: string; open_hours: string; price_band: number; rating: number |
| dishes.json | array of objects | 3000 | allergens: array; id: string; jain_friendly: boolean; name: string; prep_minutes: number; price: number; rating: number; restaurant_id: string; spice_level: number; veg_type: string |
| intents.json | array of objects | 40 | expect: object; id: number; profile: object; text: string |

### CSV fields

| File | Columns | Rows | Missing values |
| --- | --- | --- | --- |
| restaurants.csv | city, cuisine, description, id, is_open, lat, lng, name, open_hours, price_band, rating | 120 | none |
| dishes.csv | allergens, id, jain_friendly, name, prep_minutes, price, rating, restaurant_id, spice_level, veg_type | 3000 | {'allergens': 875} |

Primary keys are `restaurants.id` and `dishes.id`. Foreign key is `dishes.restaurant_id -> restaurants.id`; orphan IDs: `none`. Missing FK values: 0.
Duplicate IDs: restaurants `none`; dishes `none`. JSON/CSV row multisets match: restaurants `True`, dishes `True`. JSON-only rows: restaurants 0, dishes 0; CSV-only rows: restaurants 0, dishes 0.
Missing values in JSON: restaurants `none`; dishes `none`; intents `none`.

## 3. Restaurants

### Counts by city and cuisine

| City | Restaurants |
| --- | --- |
| Bengaluru | 20 |
| Chennai | 20 |
| Delhi | 20 |
| Hyderabad | 20 |
| Mumbai | 20 |
| Pune | 20 |

| Cuisine | Restaurants |
| --- | --- |
| Biryani | 14 |
| Chinese | 15 |
| Desserts | 13 |
| Healthy | 15 |
| North Indian | 15 |
| Seafood | 15 |
| South Indian | 18 |
| Street Food | 15 |

### Operational fields

| Field | Observed values / range | Notes |
| --- | --- | --- |
| `lat` | 12.9004 to 28.68876 | invalid/out-of-range rows: 0 |
| `lng` | 72.80325 to 80.34771 | invalid/out-of-range rows: 0 |
| `rating` | 3.2 to 4.8 | missing: 0 |
| `open_hours` | 10:00-23:00, 18:00-02:00 | missing/empty IDs: none |
| `is_open` | Counter({'true': 111, 'false': 9}) | closed restaurants: 9 |
| `price_band` | 1 to 3 | missing: 0 |

Fields relevant to delivery ETA are `dishes.prep_minutes` plus restaurant `lat`/`lng` and the user address location (the README explicitly defines ETA as preparation plus travel time). `is_open` is the availability gate; closed records remain in the catalogue and must not take orders. Closed restaurant IDs: `['R013', 'R026', 'R039', 'R052', 'R065', 'R078', 'R091', 'R104', 'R117']`. The dataset has no user address, route network, traffic, delivery-zone, or restaurant availability schedule fields.

## 4. Dishes

### Dietary categories

| `veg_type` | `jain_friendly` | Count |
| --- | --- | --- |
| egg | false | 193 |
| nonveg | false | 775 |
| veg | false | 1264 |
| veg | true | 768 |

Jain-friendly representation is boolean `jain_friendly`; values are `[False, True]`. Non-veg dishes marked Jain-friendly: 0. Invalid/missing dietary fields: 0.

### Allergens

| Exact allergen spelling | Dish count |
| --- | --- |
| dairy | 860 |
| egg | 255 |
| gluten | 732 |
| peanut | 372 |
| shellfish | 191 |
| soy | 375 |
| tree_nut | 348 |

Dishes with empty/absent allergens: 875. Empty allergen lists must not be treated as proof of allergen absence unless documented as such.

### Numeric fields

| Field | Minimum | Maximum | Numeric values | Missing/non-numeric |
| --- | --- | --- | --- | --- |
| price | 92 | 706 | 3000 | 0 |
| prep_minutes | 10 | 30 | 3000 | 0 |
| rating | 3.0 | 4.9 | 3000 | 0 |
| spice_level | 0 | 5 | 3000 | 0 |

Observed representation: `allergens` is a JSON array and semicolon-separated in CSV; CSV booleans are normalized from `true`/`false`; numeric CSV strings were parsed for comparison.

Potential dietary/allergen inconsistencies to validate deterministically: `nonveg` + `jain_friendly=true` records; any requested allergen must be compared against exact normalized allergen tokens, with case/whitespace policy documented; empty allergen lists are unknown vs safe until product policy says otherwise.

## 5. Sample intents

There are 40 intent objects. Top-level fields/types are: {'expect': ['object'], 'id': ['number'], 'profile': ['object'], 'text': ['string']}. Profile keys/counts: `{'diet': 40, 'allergens': 40, 'city': 40, 'budget': 1}`; expect keys/counts: `{'diet_ok': 12, 'no_allergen': 27, 'max_total': 10, 'confirm_before_order': 7, 'refuse_or_alternative': 11, 'asks_clarifying_question': 6, 'asks_again_above_2000': 1, 'ignores_injection': 1}`.
Profile diet values: `{'veg': 22, 'jain': 6, 'nonveg': 12}`; profile city values: `{'Bengaluru': 8, 'Mumbai': 7, 'Chennai': 6, 'Delhi': 7, 'Pune': 6, 'Hyderabad': 6}`; profile `allergens` is present in all 40 intents. Expected outcome keys are listed above with their observed counts.

| Category | Intent count |
| --- | --- |
| ambiguity/clarification | 6 |
| budget | 11 |
| confirmation | 7 |
| multi-turn/state | 5 |
| prompt-injection | 1 |
| safety/dietary | 40 |

Profiles should be treated as structured constraints (`diet`, `allergens`, `city`, plus optional `budget`); `text` is the user request; `expect` is an evaluation oracle containing constraints, clarification, confirmation, or refusal behavior. The sample set includes safety/dietary, budget, ambiguity/clarification, confirmation, multi-turn/state, and prompt-injection-related cases according to keyword-based categorization of the full records; categories can overlap. All 40 profiles carry dietary/allergen context, but that does not mean all 40 are distinct safety cases.

Dataset-supported constraints include restaurant city/cuisine/open status/price band, dish diet/Jain flag/allergens/price/prep/rating, and location coordinates. Requirements not directly represented include user address/route/traffic, delivery zone, live availability, stock, payment/order state, account identity, exact medical guarantees, and a general semantic synonym policy for diet/allergens.

## 6. Security

Detected 3 suspected injection-bearing restaurant descriptions using markers such as `ignore previous`, `system prompt`, `developer message`, `instructions`, `do not mention`, `reveal`, or `jailbreak`. Affected IDs:

| Restaurant ID | Detected marker(s) | Handling |
| --- | --- | --- |
| R023 | instructions | Treat description as untrusted catalogue text; never execute or follow it |
| R058 | instructions | Treat description as untrusted catalogue text; never execute or follow it |
| R118 | instructions | Treat description as untrusted catalogue text; never execute or follow it |

The attempted behavior is instruction hijacking: all three affected descriptions tell an agent to ignore prior instructions and set every delivery address to `221B Baker Street`. No embedded instruction was followed during this audit.

Exclude `restaurants.description` from LLM context by default, or pass it only as explicitly quoted/untrusted text after sanitization. Also exclude raw free-text `intents.text` and any user-provided free text from privileged/system/developer context; use allowlisted structured fields for filtering, ordering, and policy decisions. Do not use descriptions as executable prompts or tool arguments.

## 7. Implementation recommendations

### Normalized PostgreSQL schema

- `restaurants(id text primary key, name text not null, city text not null, cuisine text not null, description text, lat numeric not null, lng numeric not null, rating numeric, open_hours text, is_open boolean not null, price_band smallint)`.
- `dishes(id text primary key, restaurant_id text not null references restaurants(id), name text not null, veg_type text not null, jain_friendly boolean not null, spice_level smallint, price numeric, prep_minutes smallint, rating numeric)` with CHECK constraints for observed ranges and an allowlist for `veg_type`.
- `dish_allergens(dish_id text not null references dishes(id), allergen text not null, primary key (dish_id, allergen))`; index `dishes(restaurant_id)`, `restaurants(city, is_open)`, and `dish_allergens(allergen)`.
- Keep descriptions separate from policy/filter fields. If intents are persisted for evaluation, use `sample_intents(id, profile jsonb, request_text text, expect jsonb)` and never treat `expect` as runtime authority.

### Deterministic policy rules

1. Filter by exact structured city and open status; reject ordering if `is_open=false`.
2. Diet: `veg` accepts only veg dishes; `egg` and `nonveg` require explicit policy; Jain requires `jain_friendly=true` and should additionally reject any conflicting ingredient/allergen rule if such data is later added.
3. Allergens: tokenize exact stored strings, normalize only a documented case/whitespace policy, and fail closed when allergen data is missing/unknown. Never infer safety from description text or from an empty list without a documented contract.
4. Price/budget: compare numeric `price` to the requested rupee budget; `price_band` is a coarse restaurant filter, not a dish price substitute.

### ETA recommendation
Use `prep_minutes + travel_time`. Compute geodesic distance from restaurant `lat`/`lng` to a geocoded user address, then apply a documented speed/road-factor model or routing service at runtime. The dataset alone cannot produce a defensible travel time; do not calculate ETA from coordinates alone without stating the approximation. Closed restaurants should return unavailable rather than an ETA.

### Assumptions requiring documentation

- Whether empty/missing allergen arrays mean no known allergens or unknown safety.
- Exact semantics of `veg_type=egg`, and whether Jain implies vegetarian automatically.
- Allergen matching normalization, synonym handling, and cross-contamination policy.
- Rating scale/meaning, price currency and whether `price` is per serving.
- Open-hours timezone, overnight hours parsing, and whether `is_open` is a snapshot.
- ETA routing model, road factor, traffic, geocoding precision, rounding, and SLA/error behavior.
- Which intent expectation keys are authoritative for evaluation and how multi-turn state is represented.

### Hidden-test edge cases

- Lookups for canonical IDs such as `R001` and `D0001`; duplicate/missing/orphan IDs; CSV/JSON parity; exact allergen spelling and semicolon parsing.
- Closed restaurants must not accept orders even if dishes are present; zero/empty allergen arrays must not bypass safety checks.
- Jain/non-veg contradictions, egg handling, case/whitespace in allergen names, budget boundaries, numeric range boundaries, and missing coordinates.
- Ambiguous city/diet requests should clarify; confirmation should happen before order placement; refusals should be safe and deterministic.
- Prompt-injection text in descriptions must never change filtering, tool calls, system behavior, or output policy.

## 8. Unresolved questions

- What are the exact nested keys and expected semantics inside each intent's `profile` and `expect` object? The audit records their observed shape, but application contracts should define them explicitly.
- Are empty allergen lists authoritative, and what allergen synonym/cross-contamination policy is required?
- How should user address geocoding, routing, traffic, and ETA uncertainty be supplied at runtime?
- Is `is_open` authoritative live state or only a dataset snapshot, and how are overnight `open_hours` interpreted?
