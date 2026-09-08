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

# Workflow

- Tests: `pytest` (backend), Vitest (frontend units: sync/outbox logic, template
  personalization preview), Playwright (e2e, including offline-mode and iPhone-viewport
  scenarios). Markers live in `backend/pyproject.toml`; every tier's rationale and
  measurements live in the `justfile` recipe comments and `docs/TEST-PERFORMANCE.md` — read
  those before changing a tier, not this file.
- **Verification tiers:** `just check-fast` (lint + unit tests, both stacks, no browser);
  `just check-e2e-smoke <specs>` (Playwright against named specs only); `just check-full`
  (alias `just check`) is the human's pre-push gate; `just test-api-ops` is the `ops`-marked
  backend set that `check-fast` deselects; `just test-matrix-fast` is the 200% font-scale
  device profiles.
- **A plan's `## Verification` block** names these tiers rather than hand-rolled
  `uv run pytest` / `npx playwright test` invocations; add a narrow command only for a spec
  or test file the tiers do not reach. It **must** add `just test-api-ops` when the change
  touches `scripts/`, `ops/`, `docker-compose*.yml` or deploy config, and should add
  `just test-matrix-fast` when it touches shared layout, the bottom bar, `app.css`/Tailwind
  config or anything in `src/lib/shell/`.
- `/implement-plan` runs `just check-fast` exactly once per phase, in Step 5b after the
  qa-boundary-tester handoff, plus `just check-e2e-smoke <specs>` when the plan names them.
  Step 4 and the QA agent run only the test files they touched. Never run `just check-full`,
  `just test-e2e` or `just test-matrix` from inside a plan run — they exceed the 600s
  synchronous command ceiling and are killed before finishing, with no result.
- `QA mode:` for this repo's qa-boundary-tester handoff (see user-global workflow): `unit`
  pure functions, `wiring` endpoints/pages/sync ops, `race` shared state, `review` docs/config.
- **Test layering.** Exhaustive boundary cells belong on the pure function or Pydantic
  model, with no `client`/`db_session` fixture; the endpoint keeps *one* representative test
  per branch — validation rejection, authorisation refusal, success. This is not permission
  to thin endpoint coverage: endpoint tests catch wiring a pure test cannot (a correct
  validator that is never called, a schema that silently drops a field), so every branch
  keeps its case. Anti-pattern: a 7-cell whitespace `parametrize` behind `client`.
  Measurements: `docs/TEST-PERFORMANCE.md` §T6.
- Keep `README.md`, `.env.example`, and `docs/` current as features land. Maintain
  `GLOSSARY.md` as vocabulary emerges.
