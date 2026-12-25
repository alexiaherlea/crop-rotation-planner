# Development

## Setup

You need Node.js 22.12–24, pnpm 10 (`corepack enable`), Python 3.11+ and
[uv](https://docs.astral.sh/uv/). Docker is optional.

```sh
pnpm install --frozen-lockfile
pnpm contracts:generate
pnpm db:generate
uv sync --project services/engine --frozen --extra dev
cp .env.example .env
```

In `.env`, replace `POSTGRES_PASSWORD` and `INTERNAL_API_TOKEN` (at least 32 characters). This
one file configures both the web app and the engine; restart them after changing it.

## Running

Start the engine and the web app in separate terminals, then open http://localhost:3000:

```sh
pnpm dev:engine
pnpm dev
```

On Windows, use `pnpm.cmd` if PowerShell blocks `pnpm`.

Calculations need internet access to NASA POWER. The first one for a field takes longer while
its data downloads. No database is required: without one, the cache is skipped.

- `ENGINE_MODE=demo` returns labelled fictional plans without contacting any data provider.
- `NEXT_PUBLIC_USE_MOCK_API=true` runs the frontend alone with a fixed example.

To use the PostgreSQL cache, run `docker compose up -d postgres` and `pnpm db:deploy`. To run
everything in Docker, use `docker compose up -d --build --wait` and open http://localhost:8080.

## How it fits together

```text
Browser → Next.js (apps/web) → FastAPI engine (services/engine)
                                 data_service → evaluator → recommender
```

- The browser only talks to Next.js, which validates requests and calls the engine with
  `INTERNAL_API_TOKEN`.
- `data_service` fetches weather, soil and terrain; `evaluator` scores a rotation; `recommender`
  applies the farmer's priorities and picks the plans.
- Request and result types live in `packages/contracts/src/index.ts`. After changing them, run
  `pnpm contracts:generate` and commit the generated schemas.
- Computed mode never falls back to demo results. If required data is missing, it returns an error.
- Only public data is cached. Requests, results and farm details are not stored.
- Some components, such as field boundary drawing, are kept and tested but not used by any page.

## Tests

```sh
pnpm typecheck
pnpm test:backend
pnpm --filter @croppilot/web test:ui
pnpm build
services/engine/.venv/bin/python -m pytest services/engine/tests
```

On Windows the last command starts with `services/engine/.venv/Scripts/python.exe`. The tests
run offline. `pnpm test:cache` also needs the local database.

## Updating data

- **Prices, yields and subsidies**, once a season: run
  `services/engine/tools/build_economics_ro.py`, check the payment rates against the new
  ministerial order, and review the changed JSON files.
- **Climate baseline**, rarely: `services/engine/tools/build_agroclimate_ro.py`. It changes
  expected test values, so review each one.
- **Calendar comparison**, after changing crop calendars:
  `services/engine/tools/validate_reference.py --write`.

## Common problems

| Problem | Fix |
| --- | --- |
| `engine_not_configured` | Check `ENGINE_URL` and `INTERNAL_API_TOKEN` in `.env`, then restart |
| `engine_unavailable` | Start `pnpm dev:engine` |
| `engine_not_ready` | Set `ENABLE_NASA_POWER=true`; NASA POWER may also be down |
| Soil data missing | SoilGrids is often slow; raise `SOILGRIDS_TIMEOUT_S` |
