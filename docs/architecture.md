# Architecture

CropPilot is a pnpm monorepo with one Next.js application (interface and public API in
one app), one internal Python service (environmental data, agronomic evaluation and
recommendations), and one shared contract package.

```text
Browser (React in Next.js)
  POST /api/recommendations
        │ validates the request and generates request_id
        ▼
Next.js backend ── HTTP + internal token ──► FastAPI engine (fieldshift)
        │                                    pipeline
        │                         data_service → evaluator → recommender → economics
        ◄──────── validated JSON result ─────────┘
        │
        ▼
Three plans + calendars + scores + trade-offs + sources + data gaps

PostgreSQL / Prisma: optional public-data cache, reached only through Next.js.
```

The browser only talks to Next.js: there is no separate frontend server, no cross-origin
(CORS) setup and no public engine URL or browser-side key.

Out of scope for this version: accounts, email/login, persistent sessions, farmer profiles,
saved analyses, SMS/WhatsApp, precise yield or profit predictions, trained ML models and
CMIP6 projections.

There are no accounts, persistent sessions, saved farms or stored analyses. Calculation is
plain request/response with an explicit timeout and reusable cached public data; there is no
job queue. Add one only if real execution times require it, and do not persist farmer data
in anticipation of an unrequested use case.

## Repository layout

```text
apps/web/                 Next.js App Router app: UI + Route Handlers
  src/app/                page, layout, global styles, Route Handlers under api/
  src/components/         map page, planner form, results, charts, Survival Mode
  src/lib/                client helpers (api.ts is the single calculation entry point)
  src/lib/server/         engine client, HTTP validation, cache, Prisma client, summary
  prisma/                 schema and migration (DataCache table only)
  tests/                  node:test suites (backend, UI, survival, cache integration)
services/engine/          Python 3.11+ FastAPI service, package `fieldshift`
  fieldshift/api.py       internal HTTP API (token-protected /recommendations, /health)
  fieldshift/pipeline.py  orchestration: demo vs computed, contract checks, status
  fieldshift/data_service/  NASA POWER, SoilGrids, SRTM terrain, land cover, cache
  fieldshift/evaluator/   regional rules, calendars, water balance, scores, economics
  fieldshift/recommender/ candidate generation, ranking, Pareto, selection, explanations
  fieldshift/geography.py Romania boundary check
  fieldshift/demo.py      fictional, clearly labelled demo results only (never reuse its
                          calendar logic in the real engine)
  fieldshift/warm.py      CLI: pre-download public data for given points into the disk cache
  tools/build_economics_ro.py  offline builder of the economics data file
  tests/                  pytest suite (offline; fixtures replace live providers)
packages/contracts/       Zod source of truth + generated JSON Schemas + examples
scripts/                  root .env loader, engine dev launcher, config test
infra/                    local NGINX gateway, cache maintenance, connectivity check,
                          inactive self-hosting template (Caddy)
compose.yaml              local Docker stack (all ports bound to 127.0.0.1)
docs/                     all project documentation
```

The Python package directory is still called `fieldshift` (the project's earlier name);
it is internal and renaming it would touch every import.

## Module responsibilities

| Module | Responsibility |
| --- | --- |
| Web UI (`apps/web/src/components`, `src/app/page.tsx`) | Full-screen map, location search, point selection, planner form, results panel, charts, Survival Mode, money inputs, AI summary button, print sheet. No agronomic formulas live in UI components. |
| Web API (`apps/web/src/app/api`, `src/lib/server`) | Request validation against the shared contract, engine HTTP call with timeout and cancellation, result validation (schema + semantic rules), geocoding proxy, optional public-data cache, optional OpenAI summary, structured logs. |
| `data_service` | `build_environment(request) -> dict`: daily weather with sources and gaps, soil and terrain samples, climate context, quality counters, land-cover screening. |
| `evaluator` | `load_rules(location) -> dict` and `evaluate(rotation, request, environment, rules) -> dict`: calendars, succession rules, historical replay, criterion scores independent of farmer weights; also the per-plan money estimate, an agroclimatic profile of the point (`agroclimate_profile`) and location-aware calendars for implemented crop groups (`apply_regional_calendars`). |
| `recommender` | `recommend_rotations(request, environment, rules, evaluate) -> list[plan]`: applies priorities, searches and selects up to three distinct plans, compares scenarios, writes explanations. |
| `pipeline` | Wires the modules, enforces "computed never falls back to demo", validates the result. |
| `packages/contracts` | Zod schema (`src/index.ts`), `validateResultSemantics`, generated JSON Schemas consumed by Python, fictional examples. |

The evaluator calculates criteria independently of the farmer's weights; the recommender
applies priorities and selects plans. The Python modules are in one service and exchange
plain functions, not separate HTTP APIs. The intermediate evaluator → recommender shape is
documented in `docs/agriculture.md` (Recommendation engine).

## Shared contract

- `packages/contracts/src/index.ts` is the single source of truth (Zod + TypeScript types).
- `pnpm contracts:generate` exports `packages/contracts/schemas/*.schema.json`, which the
  Python engine validates against. Commit generated schemas; never edit them by hand.
- `validateResultSemantics` checks relationships the schema cannot express (ordering,
  source references, plan count vs status, no rule-breaking recommended plans). The engine
  has a Python port (`recommender/validation.py`).
- Requests contain no `user_id`, `farm_id`, email or phone number. Results contain up to
  three plans, each with three main crops and calendar windows.
- `examples/` holds fictional requests/results (`*.full.json` exercise every optional field).
- A structural change must update the Zod source, regenerated schemas, examples and
  consumers together, in the same commit (`pnpm contracts:generate` after editing the Zod
  source). Treat any contract change as affecting every producer and consumer.
- Frontend and backend import types from `@croppilot/contracts`; never redeclare contract
  interfaces by hand.
- Coordinates are named `latitude` and `longitude` (WGS84) everywhere; Leaflet receives
  `[lat, lon]` arrays. Dates are ISO `YYYY-MM-DD`; quantities carry explicit units in field
  names or descriptions, and unknown values are `null`, never zero.

## Configuration

One ignored root `.env` (copied from `.env.example`) configures everything. Native web,
engine and Prisma commands load it through `scripts/load-env.mjs`; Docker Compose reads it
for interpolation and injects container-to-container URLs itself. Inherited environment
variables always win over `.env` values. Do not create per-app environment files. See
`docs/development.md` for every variable.

## Modes

| Setting | Behaviour |
| --- | --- |
| `NEXT_PUBLIC_USE_MOCK_API=true` | Frontend only: fixed, visibly labelled fixture; no backend calls. |
| `ENGINE_MODE=demo` | Real backend and engine, but explicitly labelled fictional plans. This is the engine's built-in default when the variable is unset. |
| `ENGINE_MODE=computed` | Real data and models (the `.env.example` default). Returns 503 when required data or modules are unavailable; never falls back to demo results. |

## Data retention and privacy

- Prisma contains only `DataCache`: key, namespace, public payload and expiry. Geocoding
  results and public environmental series may be reused.
- Requests, results, crop histories, soil inputs, phone numbers, emails and user
  identifiers are never stored. Payloads and tokens are never logged.
- Python never writes to PostgreSQL; it reaches the cache only through the web app's
  token-protected internal API (`/api/internal/cache`). The engine can also use a local
  disk cache (`CROPPILOT_CACHE_DIR`). A failing cache behaves like a miss and never blocks
  a calculation or a location search.
- `INTERNAL_API_TOKEN` is a service-to-service secret, not farmer authentication; it is
  never sent to the browser.
- Some inputs are necessarily sent to public providers: the point (and, for boundary
  requests, the boundary) to NASA POWER, SoilGrids, OpenTopoData and Microsoft Planetary
  Computer; the search text to Open-Meteo; a trimmed result (no coordinates or source IDs)
  to OpenAI only when a summary is requested and configured. See `docs/agriculture.md`.

## Request lifecycle (computed mode)

1. The browser posts the form to `/api/recommendations` (JSON, ≤ 32 KiB).
2. Next.js validates the contract and at least one positive priority, assigns
   `request_id`, and calls the engine with `Authorization: Bearer <INTERNAL_API_TOKEN>`,
   `X-Request-ID`, the browser's abort signal and `ENGINE_TIMEOUT_MS`.
3. The engine validates against the JSON Schema, checks the point against Romania
   (422 outside), builds the environment (POWER, SoilGrids and SRTM in parallel under
   `DATA_DEADLINE_S`), attaches the agroclimatic profile to the environment (internal; a
   failure degrades to "unclassified"), loads rules, adapts the calendars of implemented crop
   groups to the location, runs the recommender, adds the money
   estimate and
   validates the result.
4. Next.js re-validates the result (schema, semantics, matching `request_id` and location,
   no overlapping calendars, no sowing before `available_from`, no excluded crops) and
   returns it with `Cache-Control: no-store`.

## Agricultural time

`crop_count = 3` means three successive main crops, not three years or three harvests of
one crop. An autumn crop crosses calendar years. The end of each harvest must precede the
next sowing. No repeating C → A transition is assumed after the last step. Cover crops and
perennial crops are future extensions.

## Language

Documentation, interface text, identifiers, logs and generated explanations use English.
Localized provider responses are requested in English and cached with language-specific
keys. Geographic proper names, original source titles and intentional non-English
language-detection test samples keep their original spelling.
