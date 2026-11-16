# CropPilot

CropPilot helps farmers in Romania compare crop rotations based on field location, crop
history, soil conditions, irrigation and planning priorities. It generates up to three
alternative plans, each with three successive main crops, sowing and harvest windows, and
clear benefits and trade-offs.

Plans are evaluated against historical weather and regional crop rules for water demand,
soil impact, climate risk and productivity potential. Farmers can compare their current
rotation, explore temperature and rainfall scenarios, test plans against difficult
historical seasons, and see a rough money estimate per plan.

CropPilot supports agricultural decisions; its rules and scores require local agronomic
review. Scenarios are not forecasts, and financial figures are rough estimates.

## Features

- Full-screen map with location search, point selection and optional NASA GIBS context layers.
- Planner inputs: availability date, crop history, current rotation, soil, irrigation,
  excluded crops, priorities, a selected crop and a hypothetical climate scenario.
- Three distinct three-crop plans with calendars, 0–100 scores, explanations, confidence,
  sources and missing-data reporting; comparison with the current rotation.
- Historical replay and observed climate charts; what-if recalculation.
- **Survival Mode**: every rotation challenged on the same worst drought, heat and erratic-rain season.
- **Money estimate** per plan (income, costs, CAP payments, margin) with the farmer's own prices.
- Optional English AI summary (OpenAI) and a printable sheet for an agronomist.
- Light/dark appearance that follows the system.

## Technology

- **Next.js 16, React 19, TypeScript** — interface and public API in `apps/web`, Leaflet maps.
- **Python 3.11+, FastAPI** — data processing, rule-based evaluation and recommendations in
  `services/engine`.
- **Zod + JSON Schema** — shared contract in `packages/contracts`.
- **PostgreSQL + Prisma** — optional cache of public data.
- **Docker Compose** — optional local stack.

Data: NASA POWER (daily weather), ISRIC SoilGrids (soil estimates), SRTM via OpenTopoData
(slope), ESA WorldCover (land-cover screening), NASA GIBS (visual overlays), Open-Meteo
(geocoding), and official Romanian/EU statistics for the money estimate.

## Requirements

Node.js 22–24 with Corepack (pnpm 10.11.0), Python 3.11+ with [uv](https://docs.astral.sh/uv/),
and internet access to the public data providers. Docker is optional.

## Quick start

```sh
pnpm install --frozen-lockfile
pnpm contracts:generate
pnpm db:generate
uv sync --project services/engine --frozen --extra dev
cp .env.example .env
```

Edit `.env`: replace `POSTGRES_PASSWORD` and set `INTERNAL_API_TOKEN` to a random string of
at least 32 characters. Set `CACHE_ENABLED=false` if you are not running PostgreSQL.

Start the engine and the web app in two terminals:

```sh
pnpm dev:engine
```

```sh
pnpm dev
```

Open http://localhost:3000, pick a field in Romania and press Calculate.

## Tests

```sh
pnpm typecheck
pnpm test:config
pnpm test:backend
pnpm --filter @croppilot/web test:ui
pnpm build
services/engine/.venv/bin/python -m pytest services/engine/tests
```

On Windows use `services\engine\.venv\Scripts\python.exe`. All of these run offline.

## Optional database and containers

```sh
docker compose up -d postgres
pnpm db:deploy
```

or the full local stack on http://localhost:8080 with
`docker compose up -d --build --wait`. See `docs/development.md`.

## Troubleshooting

- `engine_not_configured`: `INTERNAL_API_TOKEN` missing or shorter than 32 characters; restart both servers after editing `.env`.
- `engine_unavailable`: the engine is not running on `ENGINE_URL` (default `http://127.0.0.1:8000`).
- Soil reported as missing: SoilGrids timed out; plans still compute.

More in `docs/development.md`.

## Documentation

| Document | Contents |
| --- | --- |
| [docs/architecture.md](docs/architecture.md) | Architecture, modules, configuration, privacy |
| [docs/development.md](docs/development.md) | Setup, environment variables, running, tests, troubleshooting |
| [docs/api.md](docs/api.md) | Endpoints, errors and contract fields |
| [docs/agriculture.md](docs/agriculture.md) | Data sources, evaluation, recommendation, economics, assumptions, limitations |
| [docs/features.md](docs/features.md) | Implemented and dormant features |
| [docs/REFACTOR_CHANGELOG.md](docs/REFACTOR_CHANGELOG.md) | Record of the private-repository cleanup |
| [docs/UI_REDESIGN_CHANGELOG.md](docs/UI_REDESIGN_CHANGELOG.md) | Design system, tokens and record of the UI redesign |
| [AGENTS.md](AGENTS.md) | Rules for contributors and coding agents |

CropPilot was originally developed collaboratively for the NASA Space Apps Challenge 2026;
authorship is preserved in the Git history.
