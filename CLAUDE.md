# Evertold

A self-hosted family memory-journaling PWA: elderly **Journalers** answer question
**Prompts** and write **Entries**; invited **Viewers** read what's shared with them and ask
follow-up questions. A **Steward** (tech-comfortable family member) administers everything so
elders never touch account management. See `GLOSSARY.md` — use its terms exactly in code,
docs, and commit messages.

# Project status

Greenfield. The build proceeds through the phased prompts in `plans/mvp/` (run each with
`/plan-feature`, then `/implement-plan`). Architecture and product decisions are recorded in
`docs/ARCHITECTURE.md` and `README.md`; consult them before proposing deviations, and update
them when a decision genuinely changes.

# Stack

- **Backend:** Python 3.13+ managed with `uv`; FastAPI + Uvicorn; SQLite in WAL mode via
  SQLAlchemy 2 + Alembic migrations; FTS5 for search; APScheduler for cadence/email jobs.
- **Frontend:** SvelteKit (adapter-static SPA) + TypeScript strict; Tailwind CSS;
  Dexie (IndexedDB) for the offline mirror/outbox; Workbox service worker (vite-plugin-pwa).
- **Deploy:** single app container + `cloudflared` sidecar via docker-compose on the family
  NAS; same compose file must stay VPS-portable. Backups via Litestream/restic (phase 12).
- No external cloud dependencies except the Cloudflare Tunnel and an SMTP relay. No
  analytics, no trackers, no CDN assets — everything self-contained and self-hosted.

# Safety invariants (non-negotiable)

- **Memories are sacred.** No hard deletes in v1: destructive actions are soft-delete +
  30-day trash. Nothing in sync may overwrite an entry body destructively — conflicting
  versions become flagged conflict copies. A local unsynced draft must never be silently lost.
- **The server database is the source of truth**; client mirrors are disposable caches.
- Migrations must be reversible or back up the SQLite file before running.
- Claim/invite/device tokens are stored **hashed**, are single-use (claim/invite), and are
  revocable by the Steward.
- Export must always work: a family must be able to walk away with a complete archive.

# Elder-first UX invariants

`docs/UX-PRINCIPLES.md` is binding for all UI work. Highlights: ≥18px base type with an XL
toggle, ≥48px touch targets, bottom tab bar (no hamburger menus), one primary action per
screen, autosave everywhere (no unsaved-changes modals), no session expiry on elder devices,
kind plain-language error copy. When a tradeoff pits developer convenience against elder
usability, elder usability wins.

# Python coding standards

- Ruff linting and PEP8; double quotes; type hints enforced; no unused imports (F401).
- Run linting via `uv run ruff` (never a bare `ruff`).
- Prefer list comprehensions; frozen dataclasses or SQLAlchemy models for domain records.

# Frontend coding standards

- TypeScript `strict`; ESLint + Prettier (auto-fixable issues are the formatter's job).
- Svelte components small and single-purpose; shared logic in `src/lib/`.
- All user-facing copy in a central strings module (eases a future i18n pass; v1 is
  English-only).

# Structural guidelines

- Keep the major domains separable modules on both sides: auth/accounts, journals+entries,
  prompts, life-facts/personalization, sharing/audiences, sync, search, export, notifications.
- Modularize files past ~1000 lines. Zero code duplication — extract shared logic.

# Workflow

- Tests: `pytest` (backend, `-n auto` for full runs once the suite is subprocess/IO-bound),
  Vitest (frontend units: sync/outbox logic, template personalization preview), Playwright
  (e2e including offline-mode and iPhone-viewport scenarios).
- **Verification tiers** (defined in `justfile`, rationale in `docs/TEST-PERFORMANCE.md` §T2):
  `just check-fast` is lint + unit tests on both stacks (~5 min, no browser);
  `just check-e2e-smoke <specs>` runs Playwright against named specs only;
  `just check-full` (alias: `just check`) is the whole ~25-minute gate.
- **Backend markers** (`backend/pyproject.toml`): `ops` marks the tests whose subject is an
  ops artefact — `scripts/`, `ops/`, `docker-compose*.yml`, deploy config — reached by shelling out.
  `just test-api-fast` (and therefore `just check-fast`) deselects them; `just test-api`,
  `just check-full` and `.github/workflows/ci.yml` always run everything. **A plan that
  touches `scripts/`, `ops/`, `docker-compose*.yml` or deploy config must name `just test-api-ops`
  in its `## Verification` block** — the fast tier will not catch a break there. `slow` is a
  cost label only; no tier deselects it.
- `/implement-plan` runs **`just check-fast`** exactly once per phase, in Step 5b after the
  qa-boundary-tester handoff, plus **`just check-e2e-smoke <specs>`** when the plan names the
  specs the change could break. Step 4 and the QA agent run only the test files they touched.
  Never `just check-full`, `just test-e2e` or `just test-matrix` from inside a plan run:
  backgrounding is denied while a plan checkpoint is in flight and a synchronous Bash call is
  capped at 600s, so those are killed before they finish, with no result. `just check-full` is
  the human's pre-push gate.
- **Device profiles** (`frontend/playwright.config.ts`): `just test-matrix` is all five audit
  profiles and runs nightly in `e2e.yml`, never from a local tier. `just test-matrix-fast` is
  the two 200% font-scale profiles — the only two with a recorded catch (docs/TEST-PERFORMANCE.md
  §T5) — and is `check-full`'s device-matrix leg. It fits inside the 600s cap, so a plan that
  touches shared layout, the bottom bar, `app.css`/Tailwind config or anything in
  `src/lib/shell/` should name `just test-matrix-fast` in its `## Verification` block.
- A plan's `## Verification` block should name these tiers rather than hand-rolling raw
  `uv run pytest` / `npx playwright test` invocations; add narrow commands only for a spec or
  test file the tiers do not reach, and must add `just test-api-ops` when the change touches ops artefacts.
- After code changes, hand verification to the qa-boundary-tester agent per user-global
  workflow with a `QA mode:` line (`unit` for pure functions, `wiring` for endpoints/pages/sync
  ops, `race` for shared state, `review` for docs/config); trivial edits just build + test.
- Keep `README.md`, `.env.example`, and `docs/` current as features land. Maintain
  `GLOSSARY.md` as vocabulary emerges.
