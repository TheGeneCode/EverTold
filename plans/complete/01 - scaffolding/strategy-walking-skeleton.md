# Strategy: Evertold Walking Skeleton (Phase 1 of MVP)

## Overview

Scaffold the Evertold monorepo end-to-end: a uv-managed FastAPI backend (`backend/`) and a
SvelteKit adapter-static SPA (`frontend/`) that build, lint, test, and run together, proving
the single-container deploy shape before any domain features. One vertical slice —
`GET /api/health` reporting app version + SQLite WAL connectivity, rendered by the SPA —
threads through every layer: dev proxy, production static serving, pytest, Vitest,
Playwright (desktop + iPhone viewport), Docker multi-stage build, and docker-compose.
The work is split into 4 phases at natural seams (backend → frontend → integration/e2e →
containerization), each sized to complete in a single `/implement-plan` session so a
token/time-limit kill loses at most one phase. No domain models, auth, or real UI — those
start at MVP phase 2.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Task runner | `justfile` at repo root, installed via `uv tool install rust-just` | Not on PATH today; rust-just installs through uv (already present, 0.8.3). `set windows-shell := ["sh", "-c"]` uses Git Bash sh so recipes are written once, POSIX-style, and work on Windows dev + Linux NAS. User confirmed this choice. |
| Python packaging | `src/evertold/` layout, hatchling build backend | hatchling handles the `evertold-backend` project name → `evertold` module name mismatch without extra config; uv_build would need `module-name` overrides. |
| Python version | Pin 3.13 (`.python-version`) | Matches `ghcr.io/astral-sh/uv:python3.13-*` Docker base; uv auto-downloads it (system pythons are 3.10/3.14). |
| Tailwind | v4 CSS-first: `@tailwindcss/vite` plugin + `@theme` tokens in `app.css` | Current canonical setup (confirmed via docs); no `tailwind.config.js` in v4. UX tokens (18/20px type, 48/56px hit areas) live as `@theme` variables. |
| SPA mode | `adapter-static` with `fallback: 'index.html'`, `ssr = false` + `prerender = false` in root layout | With prerendering fully off there is no prerendered homepage to conflict with `index.html`, and FastAPI's fallback logic stays trivial (serve `index.html` for any non-`/api`, non-file GET). |
| SPA serving (prod) | FastAPI catch-all route + `FileResponse`, not `StaticFiles(html=True)` | `StaticFiles(html=True)` 404s unknown paths; SPA needs deep links to fall back to `index.html`. Catch-all with a path-traversal guard implements it once. |
| WAL activation | SQLAlchemy `event.listens_for(engine, "connect")` pragma listener | Guarantees WAL + `foreign_keys=ON` + `busy_timeout` on every connection, including Alembic's and test engines — no per-callsite discipline needed. |
| Frontend scaffold | `npx sv create` with eslint/prettier/vitest/tailwindcss add-ons | Official generator emits current ESLint 9 flat config + svelte-check wiring; hand-rolling those configs is drift-prone. adapter-static and Playwright configured manually after (Playwright needs the custom two-project/webServer setup anyway). |
| Migrations at container start | Entrypoint runs `alembic upgrade head` before uvicorn | Single-container, single-writer deployment makes boot-time migration safe; phase 12 adds the pre-migration SQLite backup required by the safety invariants. |
| E2E target | Playwright `webServer` boots **uvicorn serving the built SPA** (not `vite dev`) | The point of the skeleton is proving the production shape; e2e must exercise the same static-serving path the container uses. |

## Architecture Overview

```
evertold/
├── justfile                        # dev/test/lint/build/migrate/check recipes
├── docker-compose.yml              # app service + commented cloudflared stub
├── Dockerfile                      # stage 1: node builds SPA; stage 2: uv backend + SPA copy
├── .dockerignore
├── .env.example                    # every env var, comments on their own line
├── scripts/
│   └── compose-smoke.sh            # build + up + curl /api/health + down
├── data/                           # git-ignored; SQLite lives here (volume in prod)
├── backend/
│   ├── pyproject.toml              # deps + ruff + pytest config
│   ├── .python-version             # 3.13
│   ├── uv.lock
│   ├── alembic.ini
│   ├── alembic/
│   │   ├── env.py                  # url from evertold.config settings
│   │   ├── script.py.mako
│   │   └── versions/<rev>_baseline.py   # empty reversible baseline
│   ├── src/evertold/
│   │   ├── __init__.py             # __version__
│   │   ├── config.py               # pydantic-settings: EVERTOLD_* env
│   │   ├── db.py                   # engine factory + WAL pragma listener + session dep
│   │   ├── main.py                 # create_app(): api router + SPA static serving
│   │   └── api/
│   │       ├── __init__.py         # api_router aggregating feature routers
│   │       └── health.py           # GET /api/health
│   └── tests/
│       ├── conftest.py             # tmp data dir + TestClient fixtures
│       ├── test_health.py
│       └── test_spa_serving.py     # (phase 3)
└── frontend/
    ├── package.json
    ├── svelte.config.js            # adapter-static, fallback index.html
    ├── vite.config.ts              # tailwindcss() + sveltekit() + /api dev proxy
    ├── eslint.config.js  tsconfig.json  .prettierrc  (sv create output)
    ├── playwright.config.ts        # chromium desktop + iPhone 13 projects (phase 3)
    ├── e2e/health.spec.ts          # (phase 3)
    └── src/
        ├── app.css                 # @import tailwindcss + @theme UX tokens
        ├── routes/+layout.ts       # ssr=false, prerender=false
        ├── routes/+layout.svelte   # imports app.css
        ├── routes/+page.svelte     # placeholder page rendering health data
        └── lib/
            ├── strings.ts          # central user-facing copy module
            ├── health.ts           # HealthReport type + fetch + describe (pure)
            └── health.test.ts      # Vitest unit tests
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| Greenfield — nothing in-repo yet | `npx sv create` generator output (ESLint flat config, Prettier, Vitest wiring, svelte-check) is the only "existing" scaffolding leveraged |
| `docs/ARCHITECTURE.md` | Stack table + deployment shape are the contract; do not deviate |
| `docs/UX-PRINCIPLES.md` §1, §4 | Exact token values: 18–20px base type, ≥1.5 line-height, 48px targets / 56px primary |
| User-global CLAUDE.md | `.env.example` comment style (own line, never inline), no bare `ruff`, qa-boundary-tester handoff |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | walking-skeleton-phase-01.md | Backend skeleton | uv/FastAPI project with WAL SQLite, `/api/health`, Alembic baseline, pytest green, justfile started | — |
| 2 | walking-skeleton-phase-02.md | Frontend skeleton | SvelteKit static SPA, Tailwind v4 UX tokens, health page via dev proxy, Vitest green | Phase 1 |
| 3 | walking-skeleton-phase-03.md | Production serving + e2e | FastAPI serves built SPA with fallback; Playwright 2-project suite against built app; full `just check` gate | Phases 1–2 |
| 4 | walking-skeleton-phase-04.md | Containerization | Multi-stage Dockerfile, docker-compose + cloudflared stub, `.env.example`, smoke script, docs | Phases 1–3 |

Each phase is sized to finish in one `/implement-plan` session (≤8 steps, ≤400 new lines).

## Deferred / Out of Scope for v1 (this feature)

- Any domain models, auth, sync, or real UI — MVP phases 2+.
- PWA/service worker (`vite-plugin-pwa`, Workbox, Dexie) — MVP phase 5.
- axe-core accessibility pass in Playwright — starts when real elder-facing screens exist
  (MVP phase 4+, audited phase 13); nothing meaningful to scan on a placeholder page.
- Litestream/restic backup sidecar and pre-migration SQLite backup — MVP phase 12
  (baseline migration is empty, so the reversibility invariant holds trivially here).
- Running the compose smoke test on this dev machine — Docker is not installed locally;
  the script is the deliverable and runs on the NAS (or any Docker host).
- APScheduler, FTS5, SMTP — later phases; nothing scaffolded for them yet.

## End-to-End Verification

After all 4 phases (commands assume repo root; `just --list` shows everything):

1. `just check` — ruff (lint + format), pytest, ESLint/Prettier, svelte-check, Vitest,
   and Playwright (both projects, against the built app) all green with 0 warnings.
2. `just dev-api` + `just dev-web` in two terminals → http://localhost:5173 shows the
   placeholder page with app version and `journal_mode: wal` fetched through the Vite proxy.
3. `just build && just serve-prod` → http://localhost:8000 serves the same page from
   FastAPI directly (production shape, no Vite).
4. On a Docker host: `bash scripts/compose-smoke.sh` → builds the image, starts compose,
   curls `/api/health` until healthy, asserts `"journal_mode":"wal"`, tears down.
5. `backend/data`-equivalent check: `data/evertold.db-wal` exists next to the DB after any
   API hit, confirming WAL on disk.
