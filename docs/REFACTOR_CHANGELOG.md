# Refactor changelog — private repository cleanup

Permanent record of the cleanup that turned the collaboratively developed CropPilot
checkout into an independently maintained private repository. Every created, edited,
moved, renamed and deleted file is listed with its reason, behavioural impact and checks.

No secret values are recorded here. No commits, pushes, fetches, deployments or remote
changes were made while this log was written.

Scope rules applied throughout:

- Application behaviour, crop rules, scientific parameters, economics data, scoring,
  Survival Mode, API routes and the shared contract are unchanged.
- Dormant (currently unwired) frontend features are preserved, not deleted or reactivated.
- Generic local infrastructure (PostgreSQL, Dockerfiles, local Compose, local NGINX gateway)
  is kept; only infrastructure specific to the former shared VPS is removed.

---

## 1. Initial repository state

Recorded 2026-11-16, before any change.

| Item | Value |
| --- | --- |
| Repository root | `crop-pilot/` |
| Branch / commit | `main` at `c336226` (merge of upstream PR 29, 2026-11-15) |
| Commits | 143 |
| Working tree | Clean; no stashes; no untracked or ignored files |
| Installed dependencies | None (`node_modules`, `services/engine/.venv` absent) |
| Local `.env` | Absent |
| Remote | `origin` → the owner's personal GitHub repository (unchanged, never contacted) |
| Tracked files | 217 |
| License / copyright notices | None present in the repository; authorship is preserved in Git history |

Work branch: a local branch `cleanup/private-refactor` was created from `c336226`
(`git switch -c`, no remote tracking, never pushed).

Local toolchain: Node 24.21.0 (inside `engines` range `>=22.12 <25`), pnpm 10.11.0 via
Corepack, uv 0.13.8 (project reference 0.9.5), Python 3.14.6 (CI/Docker use 3.12),
Docker 29.8.0 (not used — no containers were started).

### Coupling to the former shared server found by the audit

- `.github/workflows/checks.yml` — `deploy` job that SSHes into the former VPS
  (guarded to run only in the upstream repository).
- `scripts/ci-deploy-ssh.sh`, `scripts/deploy-vps.sh`, `scripts/deploy-vps.test.mjs`.
- `infra/compose.vps.yaml`, `infra/nginx.vps.conf` (hard-coded former domain).
- `infra/deploy/README.md`, `infra/vps.md`, `infra/ci/checks.yml.example`.
- Former domain link in `README.md`; upstream repository in `CONTRIBUTING.md`;
  server details in `docs/status.md`.

No IP addresses, SSH configs, webhooks, monitoring endpoints, remote database URLs or
tracked secrets were found (current files and full history scanned for key/token patterns;
`.env` was never committed). Historical `.env.example` revisions contained obvious
development placeholder credentials; if any real deployment reused them, rotate them.

---

## 2. Infrastructure and deployment cleanup

All deletions below were plain working-tree deletions (no `git rm`, nothing staged).
Before deleting, `git grep` confirmed that no package script, Compose file, Dockerfile,
source module or test referenced them except the other files in this list, the CI
`deploy` job, and documentation that is rewritten in section 3.

| Path | Change | Original purpose | Why it was safe / necessary | Behaviour change |
| --- | --- | --- | --- | --- |
| `scripts/ci-deploy-ssh.sh` | Deleted | GitHub runner script: wrote the VPS SSH key from CI secrets, streamed `deploy-vps.sh` over SSH, then checked the former production domain over HTTPS | Only the CI `deploy` job called it; it targeted the former shared server | None for the app; removes the only SSH deployment path |
| `scripts/deploy-vps.sh` | Deleted | Ran on the former VPS: lock, fast-forward the server checkout, build images, check migrations, restart services | Only executed remotely via the script above | None |
| `scripts/deploy-vps.test.mjs` | Deleted | Node test of `deploy-vps.sh` with a fake Docker binary | Tests a deleted script; was only run by the CI step that is removed | None (not part of `test:config`, `test:backend` or `test:ui`) |
| `infra/compose.vps.yaml` | Deleted | Compose override for the former shared VPS (fixed image tags, gateway on `127.0.0.1:18080`, `DEPLOYMENT_SHA`) | Used only by `deploy-vps.sh`, its docs and a CI validation line | None for local Compose |
| `infra/nginx.vps.conf` | Deleted | Host NGINX site file with the former production hostname hard-coded | Server-specific; referenced only by docs and a CI validation line | None |
| `infra/deploy/README.md` | Deleted | Operations guide for the former server (accounts, paths, GitHub environment, recovery) | Entirely specific to the former infrastructure; nothing reusable that is not covered by the generic self-hosting notes in `docs/development.md` | None |
| `infra/vps.md` | Deleted | VPS guide (pointer to the former server plus a generic standalone Caddy install) | The generic Caddy steps were moved to `docs/development.md` → "Optional self-hosting template"; the server-specific part is obsolete | None |
| `infra/ci/checks.yml.example` | Deleted | Reference copy of the CI workflow, including the deploy job | Exact duplicate of `.github/workflows/checks.yml` | None |
| `infra/Caddyfile.example` | Deleted | Copy of `infra/Caddyfile` with literal placeholder values | Duplicate; `infra/Caddyfile` (env-driven) is kept | None |
| `.github/workflows/checks.yml` | Edited | CI verification plus production deployment | Removed: the `deploy` job (SSH to the former VPS, production environment URL, VPS variables/secrets, upstream-actor guards), the `workflow_dispatch` "verify/deploy" input (plain manual trigger kept), the step validating the deleted deploy scripts, and the `nginx.vps.conf` / `compose.vps.yaml` validation lines. One comment reworded (no longer mentions a VPS). All contract, config, web, Python, database, Caddy, Compose and Docker build checks are unchanged | No deployment can be triggered by CI any more. The workflow still runs only if the owner pushes to a GitHub repository with Actions enabled (nothing was pushed) |

Kept on purpose (generic, local or inactive templates, no former-server details):

- `compose.yaml` — local stack (PostgreSQL, migration, engine, web, NGINX gateway,
  cache maintenance), all ports bound to `127.0.0.1`.
- `infra/nginx.conf` — local gateway with rate limits and `/api/internal` blocking.
- `infra/cache-maintenance.py`, `infra/check-local.py` — used by local Compose / local checks.
- `infra/compose.production.yaml` + `infra/Caddyfile` — generic standalone-HTTPS template
  driven by `DOMAIN` / `ACME_EMAIL` placeholders. It is never started automatically; it
  only runs if someone manually merges it with `docker compose -f ... up`.
- `apps/web/Dockerfile`, `services/engine/Dockerfile`.
- `DEPLOYMENT_SHA` handling in `/api/health` (returns `revision: null` when unset) — kept so
  the health response shape does not change.

Checks: workflow YAML parses (one job, `verify`, 23 steps); `git grep` finds no remaining
reference to the deleted files outside documentation scheduled for rewrite.

### Legacy and placeholder files

| Path | Change | Original purpose | Why it was safe | Behaviour change |
| --- | --- | --- | --- | --- |
| `engine/README.md` | Deleted | Explained that `engine/` was retained legacy work, not a project | Self-declared legacy; the active engine is `services/engine` | None |
| `engine/fieldshift/data/__init__.py` | Deleted | Early NASA POWER + SoilGrids fetcher with ET₀ (`FieldData` shape) | Not importable by the active engine (no `fieldshift.data` module exists in `services/engine`), not packaged, not referenced. Its functionality is superseded by `services/engine/fieldshift/data_service/` (`power.py`, `soil.py`, `daily.py`), which is unchanged. Recoverable from Git history (`c336226`) | None |
| `engine/tests/test_data.py` | Deleted | Tests for the legacy module above | Could not run: imports `fieldshift.data` and validates a `field-data` schema, neither of which exists. Never part of any test command or CI | None |
| `notebooks/.gitkeep` | Deleted | Empty placeholder for an unused notebooks folder | Empty; the folder contained nothing else | None |
| `.dockerignore` | Edited | Docker build-context exclusions | Removed the `notebooks` line (folder no longer exists) | None |

## 3. Documentation cleanup

Target: one documentation directory (`docs/`) with a small set of non-overlapping files,
plus the root `README.md` and `AGENTS.md`. Every old file was read in full before deletion
and its unique technical content was moved into the new set; originals stay recoverable
from Git history at `c336226`.

### Created

| Path | Contents | Built from |
| --- | --- | --- |
| `docs/REFACTOR_CHANGELOG.md` | This log (created before any other change) | — |
| `docs/development.md` | Requirements, setup, every environment variable, native and Docker runs, cache warm-up, tests, CI, economics refresh, troubleshooting, inactive self-hosting template, condensed historical verification record | `infra/README.md`, `infra/vps.md` (generic Caddy part), `docs/frontend.md` (preview + checks), `AGENTS.md` commands, `docs/status.md` (live-check results), `.env.example`, code |
| `docs/agriculture.md` | Data sources and what is sent to each, data processing, rules and crop catalog with review status, evaluator method, recommendation algorithms, financial-estimate method and provenance, Survival Mode method, assumptions, limitations, open questions, references | `docs/evaluator.md`, `docs/P4_IMPLEMENTATION_REPORT.md`, `docs/economics-rules.md`, `docs/economics-design.md`, `docs/survival-mode.md`, `docs/architecture.md`, `docs/status.md`, rule files |
| `docs/features.md` | Map, planner, results, AI summary, Survival Mode interface, financial estimates UI, appearance/accessibility, and **dormant features** (field boundary drawing, field-part analysis, earlier calculator, preview dashboard, PDF selection, manual theme control) | `docs/frontend.md`, `docs/survival-mode.md`, `docs/status.md`, `docs/economics-design.md`, code inspection |

### Rewritten / edited

| Path | Change | Reason |
| --- | --- | --- |
| `README.md` | Rewritten: description, features, stack, requirements, quick start, tests, optional DB/containers, troubleshooting, documentation index, neutral origin note | Removed the former production-domain link in the title; added the required setup content |
| `docs/architecture.md` | Rewritten: layout, module responsibilities and function interfaces, contract rules, configuration, modes, privacy/retention, request lifecycle, agricultural time, language, out-of-scope list | Absorbed `docs/team.md` interfaces and package-README content; scientific detail moved to `agriculture.md` |
| `docs/api.md` | Rewritten: routes, all error codes, backend behaviour, logs, engine status, local gateway limits, internal API and cache, result and every optional field | Removed team-role labels and "production Caddy" wording; links updated to the new files; marked multi-part submission as dormant UI |
| `AGENTS.md` | Edited: directory list (docs, infra, CI, dormant modules), "Ownership" → "Module boundaries" (technical rules kept, role names removed), references to deleted docs replaced, "Git" → "Git and deployment" for private maintenance | Kept all product-scope, interface, contract, safety and language rules unchanged |
| `services/engine/tests/test_p3_p4_integration.py` | Docstring reference `docs/evaluator.md` → `docs/agriculture.md` | Comment only |
| `services/engine/tests/test_p4_web_integration.py` | Docstring reference to the deleted P4 report replaced by a description of the historical Node harness | Comment only |

### Deleted (after transfer)

| Path | Classification | Where its unique content went |
| --- | --- | --- |
| `CONTRIBUTING.md` | Obsolete team branch workflow (named personal branches, upstream repository) | Nothing technical to keep |
| `docs/team.md` | Obsolete role assignments | Module function interfaces and parallel-development notes → `architecture.md`; first coverage area → `agriculture.md` |
| `docs/status.md` | Historical progress log (855 lines) | Current state → `architecture.md`/`features.md`; live verification results → `development.md` (Historical verification record); limitations, remaining validation work, out-of-scope list → `agriculture.md`/`architecture.md`; Windows notes → `development.md` troubleshooting. Server-specific records dropped |
| `docs/P4_IMPLEMENTATION_REPORT.md` | Superseded implementation report | Algorithms, confidence rules, baseline/history rules, intermediate evaluator contract, performance, example plans, limitations, open questions → `agriculture.md` §4 and §7. Note: the report's `max_candidates` of 1500 is outdated; the code value **500** is documented |
| `docs/evaluator.md` | Essential content, merged | → `agriculture.md` §2–3 and Climate context |
| `docs/survival-mode.md` | Essential content, merged | Method → `agriculture.md` §6; interface, decision flow, accessibility → `features.md` |
| `docs/economics-rules.md` | Essential content, merged | → `agriculture.md` §5 (complete calculation, tables, worked example, coverage, limits, sources) |
| `docs/economics-design.md` | Superseded proposal | Provenance of the 2026 file, source-research status, reported payment rates, risks/design principles and unimplemented ideas → `agriculture.md` §5; team assignments and phases dropped |
| `docs/frontend.md` | Mixed, merged | Component map, map/results behaviour, GIBS identifiers, visual system, map-attribution warning → `features.md`; preview/check commands → `development.md` |
| `infra/README.md` | Second docs location | Local Docker usage, check-local, AI-summary configuration → `development.md` |
| `apps/web/README.md`, `services/engine/README.md`, `packages/contracts/README.md` | Short package notes duplicating root docs (with team-role labels) | → `architecture.md` (layout, contract rules, demo-calendar warning) and `development.md` |

Checks: `git grep` finds no reference to any deleted Markdown file outside this log.

## 4. Source-code organization

Audit results (2026-11-16):

- Python reachability from `fieldshift.api`: every engine module is reachable except
  `fieldshift/warm.py`, a documented CLI tool → kept.
- Frontend reachability from all pages/layouts/routes: 16 modules are unreachable; they make
  up the dormant boundary-drawing, field-part, calculator, preview-dashboard, PDF and theme
  features → **kept unchanged with their tests** (owner decision), documented in
  `docs/features.md` → Dormant features.
- `tsc --noUnusedLocals --noUnusedParameters` on web and contracts: no findings.
- No debugging statements, TODO/FIXME markers or temporary code found (the only `print`
  calls are the `warm.py` CLI output).
- Intentional duplication kept: the four rule-zone boxes copied into
  `apps/web/src/lib/regional-context.ts` from `ro_south.json` (the browser cannot read engine
  files; source comment present) and the Python port of `validateResultSemantics`.
- Code comments still use the historical P1–P5 role names in some modules, and the engine
  prefixes evaluator local checks with "P3:" in user-facing text. The comments were left alone
  to avoid touching many files; the prefix is user-visible output and was not changed.
- No large-file split: the large files are stylesheets (`globals.css` 2,294 lines,
  `analysis.css` 1,246) and the dormant `calculator.tsx`; splitting them risks the look and
  feel for no functional gain.

| Path | Change | Behaviour change | Checks |
| --- | --- | --- | --- |
| `services/engine/fieldshift/evaluator/climate.py` | Removed unused `timedelta` import | None | Full pytest (section 7) |
| `infra/cache-maintenance.py` | Removed unused `import urllib.error` (errors are caught as `OSError`, its base class) | None | `py_compile` (section 7) |
| `services/engine/tests/test_recommender.py` | Removed unused imports `FAKE_SOURCE`, `ParetoInfo` | None; no assertion touched | Full pytest |

## 5. Configuration changes

| Path | Change | Reason | Behaviour change |
| --- | --- | --- | --- |
| `.env.example` | Comment above `DOMAIN` / `ACME_EMAIL` changed from "VPS HTTPS settings…" to say they only serve the inactive self-hosting template | Removes the former-server framing; values are unchanged placeholders | None |
| `.github/workflows/checks.yml` | See section 2 | | No deploy |
| `.dockerignore` | See section 2 | | None |

No environment variable was renamed or removed from the application. Variables that existed
only for the former server (`VPS_HOST`, `VPS_USER`, `VPS_PORT`, `VPS_PATH`, `VPS_SSH_KEY`,
`VPS_KNOWN_HOSTS`, `VPS_DEPLOY_ENABLED`, `DEPLOY_SHA`, `DEPLOY_MODE`) disappeared together with
the CI deploy job and scripts; they were never read by the application. `DEPLOYMENT_SHA` is
still read (optionally) by `/api/health`.

A local, ignored `.env` was created for runtime verification (section 7) with freshly
generated values; it is not tracked and its values are not recorded anywhere.

## 6. Dependency cleanup

No dependency was added, removed, upgraded or re-locked. `pnpm-lock.yaml`, `uv.lock`,
`package.json` files and `pyproject.toml` are unchanged.

- Locked dependencies were installed locally: `pnpm install --frozen-lockfile` (npm registry,
  209 packages; install scripts limited to prisma, esbuild, sharp) and
  `uv sync --project services/engine --frozen --extra dev` (PyPI).
- Found but intentionally not changed: `dotenv` is an unused devDependency of
  `@croppilot/web` (the loader uses `node:util` `parseEnv`). Removing it would rewrite the
  lockfile; listed as a recommendation.
- The Prisma CLI prints an update notice during builds; no upgrade was made.

## 7. Tests and validation

All commands were run locally from the repository root on Windows 11 with Node 24.21.0,
pnpm 10.11.0 and Python 3.14.6 (`services/engine/.venv`). `NEXT_TELEMETRY_DISABLED=1` was set
for the Next.js commands. No Docker container was started and no live data provider was
contacted.

### Baseline (before any source change, commit `c336226`)

| Command | Result |
| --- | --- |
| `pnpm contracts:generate` | Pass; generated schemas content-identical (LF vs CRLF only, see note) |
| `pnpm db:generate` | Pass |
| `pnpm typecheck` | Pass |
| `pnpm test:config` | 3/3 passed |
| `pnpm test:backend` | 123/123 passed |
| `pnpm --filter @croppilot/web test:ui` | 52/52 passed |
| `pnpm build` | Pass (12 routes) |
| `python -m pytest services/engine/tests` | 283 passed, 0 failed, 1 warning (Starlette `TestClient` deprecation) |

The engine suite is CPU-bound and offline (slowest test 8.8 s; total 126–332 s depending on
cold caches); providers are replaced by fixtures and mocks.

### Final (after all changes)

| Command | Result |
| --- | --- |
| `pnpm contracts:generate` | Pass; schemas content-identical to the committed ones |
| `pnpm db:generate` | Pass |
| `pnpm typecheck` | Pass |
| `pnpm test:config` | 3/3 passed |
| `pnpm test:backend` | 123/123 passed |
| `pnpm --filter @croppilot/web test:ui` | 52/52 passed (includes dormant boundary/part/calculator components) |
| `pnpm build` | Pass (same 12 routes, including `/calculator` and `/chart-previews` redirects) |
| `python -m py_compile infra/cache-maintenance.py infra/check-local.py` | Pass |
| `python -m pytest services/engine/tests` | **283 passed**, 0 failed, 1 warning — identical to baseline |
| Focused subset `-k "economics or survival or replay or fifteen or 15 or crop_assessment or packaging"` | 37 passed |
| Workflow YAML parse | One job (`verify`), 23 steps |

Coverage of required regression areas by the suites above: Survival Mode (`apps/web/tests/
survival.test.ts`, UI tests, `test_replay_climate.py`), financial estimates
(`test_economics.py`, 17 tests, incl. ranking unchanged with farmer prices), 15-crop
recommendation with the real evaluator and recommender on offline P2 output
(`test_p4_web_integration.py`, `test_p3_p4_integration.py`), schema generation and contract
validity (`test_contracts.py`, `test_contract_extensions.py`), configuration loading
(`test:config`), missing data and `insufficient_data` paths (`test_recommender.py`,
`test_p3_p4_integration.py`), packaging of data files (`test_packaging.py`).

### Local runtime checks (ignored `.env` with generated secrets, `CACHE_ENABLED=false`)

Engine started with uvicorn on `127.0.0.1:8000`; web started from the production build
(`pnpm --filter @croppilot/web start`) on port 3000.

| Check | Result |
| --- | --- |
| Engine `/health` | 200 `{"service":"croppilot-engine","contract_version":"1.0",…}` |
| Web `/api/health` | 200, `no-store`, `X-Request-ID`, `revision: null`, `cache_enabled: false` |
| Web `/api/engine/status` | `reachable` (demo, then computed) |
| `/` and `/calculator` | 200; 307 → `/` |
| Engine `/recommendations` without token | 401 |
| Web `/api/internal/cache/...` without token | 401 |
| Demo mode (`ENGINE_MODE=demo`): both contract example requests via `/api/recommendations` | 200, `mode: demo`, `complete`, 3 plans × 3 steps |
| Invalid form | 400 |
| `/api/summary` without key | 503 `summary_not_configured` |
| Computed mode with `ENABLE_NASA_POWER=false` | 503 `engine_not_ready` — no fallback to demo, no provider contacted |
| Computed mode, point in Budapest | 422 `unsupported_location` |
| Build output and tracked files scanned for the former domain, upstream account, VPS path and port 18080 | No matches |

All processes started for these checks were stopped (ports 3000 and 8000 free afterwards).

**Not verified:** a live computed calculation with real NASA POWER/SoilGrids/OpenTopoData/
Planetary Computer data (live providers were not authorized for this cleanup); `pnpm
test:cache` and the full Docker stack (no containers started); Docker image builds; GitHub
Actions (nothing pushed); browser rendering and gestures (no visual review; no UI code
changed); a live OpenAI call.

Note on line endings: with `core.autocrlf=true`, `contracts:generate` writes LF while the
checkout holds CRLF, so Git briefly lists the schemas as modified although `git diff` is
empty. The original CRLF bytes were restored at the end, so the schemas are clean.

## 8. Remaining risks

- **Live data path not exercised in this cleanup.** Offline integration tests use the real
  evaluator and recommender; the live provider path was last verified on 2026-11-15
  (see `docs/development.md`). Run one live computed request before relying on it.
- **No application code changed** apart from three unused imports and comments, so
  functional risk is low; documentation now describes the code (e.g. `max_candidates` = 500)
  where older documents disagreed.
- **Map attribution control is disabled** in the UI (pre-existing); restore it before any
  public deployment (licence obligations of imagery providers).
- **Historical development credentials**: early `.env.example` revisions in Git history held
  development placeholder values; rotate them if they were ever reused anywhere real.
- **CI**: `.github/workflows/checks.yml` would run on the owner's GitHub repository if pushed
  with Actions enabled; it only verifies and contains no deployment or secrets.
- **Self-hosting template** (`infra/compose.production.yaml`, `infra/Caddyfile`) is untested in
  this repository's new setting and is only a starting point.
- **Dormant frontend modules** are type-checked and tested but not wired; they may drift from
  the current UI styles over time.
- Python 3.14 was used locally while CI/Docker use 3.12; all tests passed on 3.14.

Rollback: all changes are uncommitted working-tree changes on the local branch
`cleanup/private-refactor` (based on `c336226`). Nothing was committed, so the owner can review
them with `git status` / `git diff` and discard any part file by file.

## 9. Final repository structure

```text
crop-pilot/
├── .github/workflows/checks.yml   verification only (no deployment)
├── apps/web/                      Next.js UI + API (src/, prisma/, tests/, Dockerfile)
├── services/engine/               FastAPI engine (fieldshift/, tests/, tools/, Dockerfile, uv.lock)
├── packages/contracts/            Zod source, generated schemas, examples
├── scripts/                       load-env.mjs, dev-engine.mjs, env.test.mjs
├── infra/                         nginx.conf, cache-maintenance.py, check-local.py,
│                                  compose.production.yaml + Caddyfile (inactive template)
├── docs/
│   ├── architecture.md
│   ├── development.md
│   ├── api.md
│   ├── agriculture.md
│   ├── features.md
│   └── REFACTOR_CHANGELOG.md
├── compose.yaml                   local Docker stack
├── .env.example                   placeholders only
├── AGENTS.md
├── README.md
├── package.json, pnpm-workspace.yaml, pnpm-lock.yaml
└── .editorconfig, .gitignore, .dockerignore, .nvmrc, .prettierignore
```

Removed top-level folders: `engine/` (legacy), `notebooks/` (empty), `infra/deploy/`,
`infra/ci/`. Files under version control (tracked + new, untracked): 217 → 195 (26 deleted; 4 new
Markdown files: `agriculture.md`, `development.md`, `features.md`, this log). The local
`.env` is ignored.

## 10. Recommended next development steps

1. Review this diff and commit it on `cleanup/private-refactor` when satisfied (not done).
2. Run one live computed calculation (e.g. a Călărași field) with `pnpm dev:engine` + `pnpm dev`
   and check Survival Mode and the money estimate in a browser.
3. Optionally start the local PostgreSQL cache and run `pnpm test:cache`; add a package script
   for `apps/web/tests/cache-outage.integration.ts`.
4. Remove the unused `dotenv` devDependency (`pnpm --filter @croppilot/web remove dotenv`) and
   consider `NEXT_TELEMETRY_DISABLED=1` in `.env.example` for fully local operation.
5. Restore the Leaflet attribution control before any public deployment.
6. Decide the future of the dormant features: rewire boundary drawing/field parts into the
   main page (the API already supports `field_boundary`), or retire them with their tests.
7. Replace the remaining P1–P5 role names in code comments when those files are next edited.
8. Address the Starlette `TestClient` deprecation (switch to the recommended client) in a
   dependency-update task.
9. Agronomic and economic validation as listed in `docs/agriculture.md` §7.
