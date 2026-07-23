# Phase 1 — Scaffolding & walking skeleton

First phase. Paste into `/plan-feature`:

---

/plan-feature Scaffold the Evertold monorepo as a walking skeleton: a FastAPI backend and a
SvelteKit static-SPA frontend that build, test, lint, and run together in one container via
docker-compose, proving the deploy shape end-to-end before any features. Read
`docs/ARCHITECTURE.md` (stack table, deployment), `CLAUDE.md` (standards), and
`docs/UX-PRINCIPLES.md` before planning.

Requirements:
- Repo layout `backend/` (uv-managed Python 3.13+, FastAPI, SQLAlchemy 2 + Alembic wired to
  SQLite in WAL mode under a git-ignored `data/` dir) and `frontend/` (SvelteKit
  `adapter-static` SPA, TypeScript strict, Tailwind configured with the type/touch-target
  tokens from UX-PRINCIPLES: 18–20px base scale, 48/56px hit areas).
- One trivial vertical slice: `GET /api/health` returns app version + DB connectivity; the
  SPA's placeholder page fetches and displays it. In production the FastAPI app serves the
  built SPA (static files + SPA fallback) so one container serves everything; in dev, Vite
  proxies `/api`.
- Alembic initialized with an empty baseline migration; a `just`/`make`-style task runner or
  scripts for: dev (both servers), test, lint, build, migrate.
- Tooling: ruff (backend), ESLint + Prettier (frontend), pytest, Vitest, Playwright with two
  projects (desktop Chromium + an iPhone-class mobile viewport) running against the built
  app; all green from day one.
- `docker-compose.yml` with the `app` service (multi-stage build: frontend build → backend
  image) and a commented-out `cloudflared` service stub for phase 12; `data/` volume mount;
  `.env.example` documenting every env var (dotenv style — comments on their own line).
- GitHub-Actions-free local CI equivalent: a single `check` task that runs lint + typecheck +
  all tests, intended as the pre-commit gate.

Tests: pytest asserts health endpoint + WAL mode active; Playwright asserts the SPA renders
the health data in both projects; a compose smoke test (build + up + curl health) documented
as a script. Out of scope: any domain models, auth, or real UI.
