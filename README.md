# CropPilot

**Crop rotation planning using historical climate data, soil information, and agronomic rules.**

CropPilot is a web application for exploring crop rotations on agricultural land in Romania. Select a location, describe the field and its cropping history, and compare three-year rotation plans based on environmental conditions, agricultural constraints, and practical priorities.

The project combines public geospatial datasets with a Python-based evaluation and recommendation engine. It also includes historical climate stress testing and basic financial estimates to help compare the trade-offs between different rotations.

![CropPilot's field planner over a satellite map of farmland near Timișoara, Romania](docs/images/croppilot.jpg)

## What it does

- **Field-based planning** — Select a location on an interactive map and adjust soil conditions, irrigation, crop history, and planning priorities.
- **Crop rotation recommendations** — Compare up to three rotation plans, each containing three successive crops, with planting windows, scores, and explanations.
- **Climate analysis** — Use historical weather data to assess temperature, rainfall, and environmental suitability.
- **Survival Mode** — Replay challenging historical seasons to see how different rotations perform under drought, heat, and irregular rainfall.
- **Financial comparison** — Estimate income, production costs, CAP payments, and margins, with support for custom prices and costs.
- **Geospatial context** — Explore NASA satellite imagery layers alongside field location data.

CropPilot currently supports 15 crops and includes comparison against an existing rotation.

## Tech stack

**Frontend:** Next.js, React, TypeScript, Leaflet

**Backend:** Python, FastAPI

**Data and storage:** NASA POWER, SoilGrids, SRTM, ESA WorldCover, PostgreSQL, Prisma

## Recommendation engine

The recommendation engine evaluates possible three-crop rotations using a rule-based scoring system.

Environmental conditions are combined with crop requirements and rotation constraints, including water demand, soil impact, climate risk, and productivity potential. Candidate sequences are evaluated across three growing seasons, and the engine selects up to three distinct plans according to their scores and the user's priorities.

Each recommendation includes planting and harvesting windows, an evaluation breakdown, and explanations of the factors influencing its suitability. The proposed rotations can also be tested against difficult historical weather conditions through Survival Mode.

## Getting started

CropPilot runs locally as two services: the Python engine and the Next.js web app. You will need Node.js, pnpm, Python and [uv](https://docs.astral.sh/uv/).

Once the dependencies are installed and `.env` is configured, start each service in its own terminal:

```bash
pnpm dev:engine   # recommendation engine
pnpm dev          # web app, http://localhost:3000
```

The [development guide](docs/development.md) covers installation, configuration and testing.

## Repository structure

- `apps/web` — Next.js frontend and API routes.
- `services/engine` — Environmental data processing, crop evaluation, recommendation generation, and historical climate analysis.
- `packages/contracts` — Shared API schemas and validation.
- `docs` — [Development guide](docs/development.md) and [how recommendations are made](docs/agriculture.md).

---

Developed collaboratively for the **NASA Space Apps Challenge 2026**. This repository contains subsequent independent development. Original contributions remain recorded in the Git history.
