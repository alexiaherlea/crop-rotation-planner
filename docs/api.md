# API v1

Contract source: `packages/contracts/src/index.ts` (Zod). Python validates against the
generated schemas in `packages/contracts/schemas/`. Examples: `packages/contracts/examples/`
(`*.full.json` exercise every optional field). Contract version: `1.0`.

## Public web routes

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/api/locations?q=Calarasi` | Locality options with coordinates from Open-Meteo/GeoNames |
| POST | `/api/recommendations` | Complete form → result in the same request |
| GET | `/api/engine/status` | Engine connectivity, mode and contract compatibility; no agronomic calculation |
| GET | `/api/health` | Service identity, contract version, `cache_enabled`, optional `revision`; does not check external services |
| POST | `/api/summary` | Optional English-only OpenAI summary of a computed result, body `{result}`; `503 summary_not_configured` without `OPENAI_API_KEY`. Body ≤ 256 KB |

`/calculator` and `/chart-previews` are kept as redirects to `/`.

There are no endpoints for users, authentication, farms or saved results. Calculation does
not require login. Next.js validates the schema and requires at least one positive priority.

Errors: `{code, error, request_id}`.

| Status | Code / meaning |
| --- | --- |
| 400 | Invalid form |
| 413 | Request too large |
| 415 | `unsupported_media_type` |
| 422 | `unsupported_location` — point outside Romania or invalid field outline (rejected by the engine) |
| 499 | `request_cancelled` — the browser cancelled; the engine call is aborted too |
| 502 | Unreachable engine or invalid engine response; `invalid_geocoding_result` |
| 503 | Unconfigured/unimplemented engine; `engine_not_ready` when the engine answers 503 (no fallback) |
| 504 | `engine_timeout`, `geocoding_timeout` |

An availability date before today is not rejected: the engine plans from today and says so
as the first assumption, so no plan starts in the past. Inputs without effect (an
irrigation limit with irrigation off, a crop shortlist with `selected_crops_only` false,
shortlisted crops without rules or also excluded) are reported in `assumptions`. Responses
contain no stack traces or connection details. Display text is English; location search
requests English provider labels and includes the language in its cache key.

### Backend behaviour

All Route Handlers return `Cache-Control: no-store` and `X-Request-ID`. For calculation the
ID is forwarded to Python and checked in its result; errors include it in the body.
Unsupported methods are handled by Next.js.

`POST /api/recommendations` accepts `application/json` up to 32 KiB. `ENGINE_TIMEOUT_MS`
must be an integer between 100 and 90000; invalid configuration returns 503. The timeout
includes reading the response body. Engine redirects are not followed. Result JSON is
limited to 2 MB and checked against the contract and semantic rules. Mismatched IDs or
locations, overlapping calendars, sowing before `available_from` and excluded crops are
rejected. The browser's abort signal is combined with the timeout. The synchronous engine
handler keeps computing after a client disconnect (no cooperative cancellation in Python).

`GET /api/locations` validates both provider and cached data; invalid cached entries are
ignored. Timeout 10 s; external body limited to 128 KB. No matches is a valid empty list.

Application logs contain `event` (static operation name), `request_id`, status, an error
code when applicable and `duration_ms` — never request bodies, URLs, tokens or raw
exception messages. Unexpected engine failures are logged by error type only, because
provider URLs can contain field coordinates. Logs go to standard output.

### Engine connection status

`GET /api/engine/status` checks server configuration and calls Python `/health` with a
3-second deadline (including the body). It does not use the cache, calculate, or call NASA.
Redirects are not followed.

```json
{"status":"reachable","service":"croppilot-engine","contract_version":"1.0","mode":"computed","request_id":"<uuid>"}
```

`reachable` confirms connectivity and response shape/version only. Python `/health` does
not authenticate the token; this endpoint checks only the presence and length of the web
token, not whether both services hold the same secret. Errors: `503 engine_not_configured`,
`502 engine_unavailable`, `502 invalid_engine_status` (invalid JSON or different
service/contract/mode), `504 engine_timeout`. The internal URL and token are never returned.

### Local gateway limits

The NGINX gateway of the local Compose stack (`infra/nginx.conf`, port 8080) applies per-IP
limits: 5 calculations/min (burst 3; every what-if recalculation counts), 60 searches/min
(burst 10), 30 status checks/min (burst 5), 6 summaries/min (burst 2, body ≤ 256 KB; other
bodies ≤ 32 KB). Exceeding a limit returns 429 JSON with `Retry-After: 60`; oversized bodies
get 413 JSON. `/api/internal` and its subroutes are blocked at the gateway even with a
valid token. These limits do not apply to the development port 3000; never expose it
publicly. The gateway trusts `X-Real-IP` only from private networks, i.e. from a reverse
proxy placed in front of it.

## Internal engine API

`POST /recommendations`: the same request JSON with `Authorization: Bearer
<INTERNAL_API_TOKEN>` and `X-Request-ID`. 401 for a wrong token, 503 when the engine's token
is shorter than 32 characters, 422 for schema errors or unsupported locations.
`GET /health`: service name, contract version and configured mode; it does not prove the
engine is validated. `/docs` exists only with `ENABLE_ENGINE_DOCS=true`.

### Internal public-data cache

`GET/PUT /api/internal/cache/environment:<sha256>` requires exactly `Authorization: Bearer
<token>`. PUT accepts a JSON object up to 2 MB and returns 204 only after a successful
write; a disabled/unavailable cache returns 503. GET with no unexpired data returns 404
(cache miss). Responses are not HTTP-cached.

`DELETE /api/internal/cache` (same token) deletes at most 1000 expired entries and returns
`{deleted, batch_size: 1000}`. A disabled cache deletes nothing; an unavailable one returns
503. The Compose `cache-maintenance` service calls it at start and hourly, with at most 100
batches per run. Database connection/query deadlines are 1 s; failed reads behave as misses.

## Result

`mode`: `demo` or `computed`. `status`: `complete` (3 plans), `limited` (1–2),
`insufficient_data` (0). Each plan contains three steps with ISO windows, benefits,
trade-offs, an explanation, a confidence level and source references. Confidence levels are
not calibrated probabilities. The frontend labels `mode: demo` visibly. `monthly_climate`
is required in results; `climate_context` carries observed yearly indicators.

## Optional fields

All fields below are optional: older requests/results remain valid.

| Field | Location | Meaning |
| --- | --- | --- |
| `current_rotation: crop_id[1–5]` | request | The farmer's rotation; the engine continues the cycle for three crops and evaluates it |
| `history[].source: typed\|apia\|spray_records\|satellite\|unknown` | request | Provenance of each history entry; inferred history lowers confidence |
| `priorities.productivity: 0–5` | request | Fourth priority; absent = weight 0 |
| `field_boundary` | request | Optional GeoJSON polygon (≤ 100 points) validated against Romania |
| `selected_crops`, `selected_crops_only` | request | Crop shortlist |
| `assessment_crops: crop_id[0–15]` | request | Individual crops to screen; an empty list requests alternative crop screening without choosing a crop |
| `preferred_crop: crop_id` | request | Crop to include in a rotation where an eligible sampled sequence exists; the top-ranked plan stays unchanged |
| `money_inputs: {prices_lei_per_t, costs_lei_per_ha}` | request | Farmer's own price and cost per crop for the money estimate; not stored |
| `baseline: plan` | result | Present only with `current_rotation`; excluded from `status` counts |
| `plan.scores: {water, soil, climate, productivity}` | result | 0–1 or `null` (unknown) |
| `plan.local_checks: string[]` | result | What to verify locally |
| `plan.violations: string[]` | result | Baseline only: agronomic rules broken by the current rotation |
| `plan.replay[]` | result | Per past season: scores and per-crop values |
| `plan.replay[].field_free_from: date` | result | Historical date each replay started from (`available_from` moved back whole years); Survival Mode compares rotations only on equal dates |
| `plan.economics` | result | Money per hectare and year (income, costs, CAP payments, margin; low/typical/high; `null` = unknown); never used for ranking |
| `land_cover: {status, message}` | computed result | Satellite screening: `cropland`, `incompatible` or `uncertain`; display prominently |
| `crop_assessment: {selected, alternatives, disclaimer}` | computed result | Individual crop assessments and up to three alternatives; separate from rotation plans |

`productivity` is relative potential (EcoCrop, FAO GAEZ concepts), not a yield or profit
forecast. `economics` is a rough estimate from county statistics, past regional prices,
published cost budgets and reported CAP rates; it is not a forecast. See
`docs/agriculture.md` for both methods.

The web form sends a selected crop in both `preferred_crop` and `assessment_crops`. Among
the three alternatives the recommender keeps the best-ranked plan and, if necessary,
replaces another option with the highest-ranked eligible sampled sequence containing the
crop, at any step. If none is eligible or the crop is excluded, the result says none was
found; sampling may leave sequences unexplored. The individual assessment treats the crop
as the next crop, so a later rotation step can face different succession constraints.
Demo fixtures do not assess the selected crop.

Each individual crop assessment runs the evaluator on one crop with history, exclusions,
irrigation and the requested scenario. Alternatives are ranked by the evaluator's
provisional relative growing-potential score, not by rotation weights, and include the next
sowing and harvest windows when available (possibly in different years). Missing pH or
texture prevents confirming crop fit: unknown pH is omitted from the score and unknown
texture uses the evaluator's loam assumption. Incompatible land cover returns no
assessments; unsupported selected crops are reported as uncertain.

Requests with a boundary send its geometry to Microsoft Planetary Computer for ESA
WorldCover 2021 statistics. Available pixels that uniformly show tree cover, built-up land,
water, wetland, snow/ice, mangrove or moss/lichen yield `insufficient_data` and no plans.
Mixed classes, missing data, tile crossings, very small fields and fields too large to
screen at full resolution are `uncertain`: plans may still be shown with the uncertainty.
Cropland also requires field checks. The current main page sends points only; multi-part
boundary submission exists in dormant UI code (see `docs/features.md`): up to five
non-overlapping parts sent as separate requests sharing the other form details.

## Future integration

SMS/WhatsApp are not implemented. Future adapters must collect the same inputs and use this
contract. Do not assume accounts or Twilio APIs, and do not send messages while testing.
