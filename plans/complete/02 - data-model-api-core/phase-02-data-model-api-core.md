# Phase 2 — Data model & API core

Builds on Phase 1. Paste into `/plan-feature`:

---

/plan-feature Implement the full v1 database schema and the core journal/entry API exactly as
specified in `docs/ARCHITECTURE.md` (§Data model, §Visibility resolution, and the sync
conventions), so every later phase builds on final-shape data. No UI in this phase beyond
wiring the health page to prove the API.

Requirements:
- Alembic migration creating all v1 tables from the architecture doc: person,
  device_session, link_token, journal, grant, audience, audience_member, entry, entry_share,
  prompt, reservoir_prompt, life_fact, notification, email_job, sync_op, plus the entry FTS5
  virtual table with sync triggers (search queries themselves come in phase 9).
- Sync-ready conventions baked in now: UUIDv7 string ids generated client-side-compatible,
  server-incremented per-row `rev` (a monotonic per-instance sequence), `deleted_at`
  soft-delete tombstones, `updated_at`. A tiny shared helper applies these on every write —
  no table hand-rolls its own.
- Session-cookie auth core: request → device_session lookup (hashed token) → current person;
  FastAPI dependency providing (person, roles). Creating sessions/links is phase 3 — seed a
  dev fixture Steward + session for now.
- The **visibility predicate** implemented once as a reusable query filter (standing /
  private / custom + grant check, Steward excluded from private) and used by every read path.
- REST endpoints (JSON, typed with Pydantic): journals (list mine), entries CRUD
  (draft/publish, edit, trash/restore, list with filters: status, visibility, date), with
  per-entry visibility set/override. Writes go through one service layer shared later by the
  sync push path.
- Soft-delete only: trash + restore endpoints; a purge job stub (30-day) that is disabled by
  default in v1.

Tests: this phase is mostly logic — test it hard. Unit-test the visibility predicate as a
truth table (roles × visibility modes × membership permutations, including "Steward cannot
read private"), rev/tombstone helpers, and trash/restore transitions. API tests for the CRUD
flows including 403s. Property-style test: random grant/audience graphs never leak an entry
to a non-member. Out of scope: claim links, sync endpoints, any styling.
