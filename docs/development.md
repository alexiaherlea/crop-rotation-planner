# Development

Everything runs locally. No hosted service of the project is required; the only network
dependencies are the public data providers listed in `docs/agriculture.md` (and OpenAI, if
you enable the optional summary).

## Requirements

| Tool | Version | Notes |
| --- | --- | --- |
| Node.js | `>=22.12 <25` (`.nvmrc`: 22) | Node 24 also works |
| pnpm | 10.11.0 (`packageManager`) | Via Corepack: `corepack enable`, or prefix commands with `corepack pnpm` |
| Python | 3.11+ (CI and Docker use 3.12) | |
| uv | reference 0.9.5 | Newer uv versions can sync the frozen lockfile |
| Docker | optional | Only for the local PostgreSQL cache or the full container stack |

On Windows PowerShell, use `pnpm.cmd` if script execution policy blocks `pnpm`.

## First-time setup

Run from the repository root:

```sh
pnpm install --frozen-lockfile
pnpm contracts:generate
pnpm db:generate
uv sync --project services/engine --frozen --extra dev
```

`pnpm install` only allows install scripts for `@prisma/engines`, `prisma`, `esbuild` and
`sharp` (`pnpm-workspace.yaml`). `uv sync` creates `services/engine/.venv`.

Then create the configuration file:

```sh
cp .env.example .env
```

Replace `POSTGRES_PASSWORD` and `INTERNAL_API_TOKEN` (at least 32 characters; URL-safe
letters, digits, `_` and `-`). For example: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
`.env` is ignored by Git and excluded from Docker build contexts; never commit it.

## Environment variables

All variables live in the single root `.env`. Inherited shell/container values override it.

| Variable | Default (`.env.example`) | Used by | Meaning |
| --- | --- | --- | --- |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | `croppilot` / placeholder / `croppilot` | Compose, web | Local database credentials. Native commands derive `DATABASE_URL=postgresql://…@127.0.0.1:5432/…` from them |
| `DATABASE_URL` | derived | web, Prisma | Override the derived URL. Prisma falls back to `postgresql://croppilot:croppilot@localhost:5432/croppilot` for CLI-only use |
| `INTERNAL_API_TOKEN` | placeholder | web, engine | Shared service secret, ≥ 32 characters. The engine answers 503 if it is shorter |
| `ENGINE_MODE` | `computed` | engine | `computed` (real data) or `demo` (fictional, labelled). Unset = `demo` |
| `ENABLE_NASA_POWER` | `true` | engine | Must be `true` for computed results; otherwise computed requests return 503 |
| `HISTORY_YEARS` | `20` | engine | Years of NASA POWER history requested |
| `SOILGRIDS_TIMEOUT_S` | `8` | engine | SoilGrids request timeout |
| `DATA_DEADLINE_S` | `60` | engine | Overall deadline for parallel data fetches; late soil/slope become data gaps, a late POWER answer fails the request |
| `ENABLE_ENGINE_DOCS` | `false` | engine | `true` exposes FastAPI `/docs` |
| `ENGINE_URL` | `http://127.0.0.1:8000` | web | Engine base URL (Compose uses `http://engine:8000`) |
| `ENGINE_TIMEOUT_MS` | `90000` | web | Integer 100–90000; invalid values make the route answer 503 |
| `CACHE_BACKEND_URL` | `http://127.0.0.1:3000` | engine | Web app base URL for the internal cache API |
| `CACHE_ENABLED` | `true` | web | `false` disables the PostgreSQL cache entirely |
| `CROPPILOT_CACHE_DIR` | `services/engine/cache` (native), `/tmp/croppilot-cache` (Docker) | engine | Local disk cache for public data (30-day TTL) |
| `CROPPILOT_CONTRACTS` | `packages/contracts` | engine | Location of the generated schemas (set in the engine image) |
| `NEXT_PUBLIC_USE_MOCK_API` | `false` | web (browser) | `true` = frontend fixture mode, no backend |
| `OPENAI_API_KEY` | empty | web | Optional English summary; server-side only |
| `OPENAI_SUMMARY_MODEL` | `gpt-6-luna` | web | Summary model name |
| `AI_SUMMARY_ENABLED` | `true` | web | `false` disables the summary even with a key |
| `DEPLOYMENT_SHA` | unset | web | Optional; reported as `revision` by `/api/health` (`null` when unset) |
| `DOMAIN`, `ACME_EMAIL` | `croppilot.example.com`, `you@example.com` | inactive template | Only for the optional self-hosting template below |

Restart native servers (or recreate containers) after editing `.env`.

## Run natively (recommended for development)

Terminal 1, the engine (loads the root `.env`, uvicorn with reload on port 8000):

```sh
pnpm dev:engine
```

Terminal 2, the web app (http://localhost:3000):

```sh
pnpm dev
```

No database is required: set `CACHE_ENABLED=false`, or leave it `true` and cache calls will
simply fail fast and behave as misses. Check connectivity without a calculation:
`http://localhost:3000/api/health` and `http://localhost:3000/api/engine/status`.

A real calculation needs internet access to NASA POWER (required) and, optionally,
SoilGrids, OpenTopoData and Planetary Computer. The first request for a field can take
10–20 s while data downloads; cached fields are faster.

**Frontend only:** set `NEXT_PUBLIC_USE_MOCK_API=true` and run `pnpm dev` without the
engine. Results are a fixed, labelled fixture.

**Demo engine:** `ENGINE_MODE=demo` returns labelled fictional plans without contacting
any data provider.

**Pre-warming a field:** download a point's public data into the disk cache ahead of time
(contacts NASA POWER, SoilGrids and OpenTopoData):

```sh
cd services/engine
CROPPILOT_CACHE_DIR=cache .venv/bin/python -m fieldshift.warm 44.45,26.5
```

(Windows: `.venv\Scripts\python`.)

## Optional local PostgreSQL cache

With Docker available, start only the database and apply the migration:

```sh
docker compose up -d postgres
pnpm db:deploy
```

`pnpm db:migrate` creates new migrations during schema work. The cache stores public data
only. `pnpm test:cache` (integration test) requires this database and refuses non-local
hosts.

## Full local container stack

```sh
docker compose config --quiet
docker compose up -d --build --wait --wait-timeout 180
```

Open http://localhost:8080 (NGINX gateway → web → engine). Services: `postgres`, one-off
`migrate`, `engine`, `web`, `gateway` (rate limits, blocks `/api/internal`), and
`cache-maintenance` (deletes expired cache rows at start and hourly). All host ports bind
to `127.0.0.1`. Stop any native server on port 3000 first. Check connectivity with
`python infra/check-local.py` (read-only; health and engine reachability only) and
`docker compose ps`. Use `config --quiet` so secrets are not printed. `docker compose down`
keeps the database volume; `down -v` deletes it. After changing a password in `.env` for an
already-initialised database, also change the PostgreSQL role's password.

### Optional self-hosting template (inactive)

`infra/compose.production.yaml` + `infra/Caddyfile` are a generic, never-automated template
for running the stack on a server you control: it removes all direct host ports and adds a
Caddy HTTPS front (`80/443`) using `DOMAIN` and `ACME_EMAIL`. It requires Docker Compose
≥ 2.24.4 and a DNS record pointing to the server:

```sh
docker compose -f compose.yaml -f infra/compose.production.yaml config --quiet
docker compose -f compose.yaml -f infra/compose.production.yaml up -d --build --wait --wait-timeout 180
```

Before publishing anything: use unique credentials, `chmod 600 .env`, keep the
PostgreSQL and Caddy volumes when replacing containers, and review the OpenTopoData public
limits and the imagery providers' terms (attribution is shown on the map). There is no
deployment automation in this repository.

## Tests

| Command | What it covers | External needs |
| --- | --- | --- |
| `pnpm contracts:generate` | Regenerates JSON Schemas; content must not change unless the Zod source changed | none |
| `pnpm typecheck` | Contracts + web TypeScript | none |
| `pnpm test:config` | Root `.env` loader (`scripts/env.test.mjs`) | none |
| `pnpm test:backend` | Web Route Handlers, engine client, timeouts (temporary localhost server), cache logic, summary, Survival Mode logic, analysis | none |
| `pnpm --filter @croppilot/web test:ui` | Server-rendered components and dashboard logic, including dormant components | none |
| `pnpm build` | Contracts + Prisma client + Next.js production build | none |
| `services/engine/.venv/bin/python -m pytest services/engine/tests` | Full engine suite (Windows: `.venv\Scripts\python.exe`) | none — providers are replaced by fixtures/mocks |
| `pnpm test:cache` | PostgreSQL cache integration | local PostgreSQL |

`apps/web/tests/cache-outage.integration.ts` checks behaviour with the database stopped; it
has no package script and is run manually with the same command shape as `test:cache`.

CI (`.github/workflows/checks.yml`, job `verify`) runs all of the above plus a PostgreSQL
service, `git diff --exit-code` on generated schemas, NGINX/Caddy/Compose validation and
both Docker image builds. It only runs if the repository is pushed to GitHub with Actions
enabled. It contains no deployment step.

Automated checks do not verify browser gestures, layout, tile services, screen readers or
live provider behaviour; check those manually at narrow and wide widths.

## Refreshing the economics data

Once a season: run `services/engine/tools/build_economics_ro.py` (downloads INS TEMPO,
Eurostat and ECB data), check the `PAYMENTS` rates against the new ministerial order, review
the diff of `services/engine/fieldshift/evaluator/rules/economics/*.json`, and run the
engine tests. Method: `docs/agriculture.md` → Financial estimate.

## Refreshing the agroclimatic baseline and fixtures

Rarely, and only on purpose: from `services/engine`, run
`.venv/Scripts/python tools/build_agroclimate_ro.py baseline --raw-dir <scratch dir>`,
`... calendars --raw-dir <scratch dir>` and `... fixtures --raw-dir <scratch dir>`. They
download NASA POWER daily data (2005–2025) for the 24 grid cells inside the southern rule boxes
and for 17 fixed Romanian test locations, plus SRTM point elevations from OpenTopoData, and
rewrite `fieldshift/evaluator/rules/agroclimate_baseline_ro.json`,
`fieldshift/evaluator/rules/regional_calendar_baseline_ro.json` and
`tests/fixtures/agroclimate_points.json.gz`. The raw directory lets an interrupted run resume.
Rerun `calendars` whenever the southern calendars or the implemented crop groups change. New
outputs change the recorded expectations in `tests/test_agroclimate_regions.py` and
`tests/test_regional_calendars*.py`: review every changed value before updating them.
Method: `docs/agriculture.md` → Agroclimatic profile, Regional calendars.

## Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| `/api/engine/status` → `503 engine_not_configured` | `ENGINE_URL` or `INTERNAL_API_TOKEN` missing/short in the web process; check `.env`, restart `pnpm dev` |
| `502 engine_unavailable` | Engine not running on `ENGINE_URL`; start `pnpm dev:engine` |
| Calculation → `503 engine_not_ready` | Computed mode without `ENABLE_NASA_POWER=true`, or NASA POWER unreachable |
| `422 unsupported_location` | Point outside Romania or invalid boundary |
| Soil shown as missing / "SoilGrids unavailable" | SoilGrids often times out; reported as a data gap, plans still compute. Increase `SOILGRIDS_TIMEOUT_S` or pre-warm the field |
| `pnpm dev:engine` → "Could not start Python" | Run `uv sync --project services/engine --frozen --extra dev` |
| Engine reloader crashes on Windows after file changes | Known uvicorn `--reload` issue on Windows; restart `pnpm dev:engine` |
| Generated schemas show as modified on Windows | With `core.autocrlf=true` the generator writes LF while the checkout uses CRLF; `git diff` is empty when content is unchanged |
| Port 3000 already in use | Stop the other web server (native and Docker web both use 3000) |
| AI summary says "not set up" | `OPENAI_API_KEY` empty or `AI_SUMMARY_ENABLED=false`; plans are unaffected |

## Historical verification record

Condensed from the former implementation-status log. These were software checks, never
agronomic validation.

- **Live computed runs (2026-11-14/15)** through the real Next.js route with real NASA
  POWER, SoilGrids and SRTM: Fundulea (Călărași) complete with baseline, 17 replayed seasons
  and 20 climate years in ~8 s; the same field with +2 °C / −20 % rain ~7 s; Suceava ~10 s on
  provisional rules with low confidence; Budapest correctly rejected (422).
- **NASA POWER**: 2025 data had 365 daily records and 12 monthly summaries with no missing
  temperature/precipitation days at three southern test locations.
- **SoilGrids**: 0–30 cm weighted profiles returned texture, pH, organic carbon and AWC at
  two of three test locations; several later local runs timed out and were reported as gaps.
- **OpenTopoData SRTM**: elevations returned at eight locations across Romania.
- **Open-Meteo geocoding** checked live; English labels and language-specific cache keys.
- **Land cover**: synthetic polygons returned zero plans for tree cover and three plans for
  cropland.
- **Survival Mode live check (2026-11-15)**: Fundulea, maize → winter wheat, loamy, rainfed:
  16 shared seasons; drought year 2022 (ET₀ 1117 − rain 425 = 692 mm deficit), heat year 2012
  (60 days > 32 °C; the 2024 record disclosed as not replayable for every rotation), erratic
  rain 2016 (19-day dry spell, 6 heavy-rain days); values matched the raw API response; mouse,
  keyboard and 375 px layout checked; a +2 °C scenario kept the observed years and changed
  only the scores.
- **Money estimate (2026-11-15)**: demo field in Călărași; current rotation maize → winter
  wheat ≈ +330 lei/ha/year typical after the second version; all 15 crops priced or explained.
- **Local Docker / PostgreSQL (2026-11-14)**: migration applied; writes, reads, upserts,
  expiry and batch cleanup checked; database stopped → geocoding and calculation continued;
  NGINX returned 413 for oversized bodies, 429 with `Retry-After`, and blocked `/api/internal`.
- **Packaging**: a built wheel contains the economics JSON files and the Romania boundary
  (`tests/test_packaging.py` guards this).
- Never verified: screen-reader software, physical touch devices, a live OpenAI summary,
  agronomic correctness.
