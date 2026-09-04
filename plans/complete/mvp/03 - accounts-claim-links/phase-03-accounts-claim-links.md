# Phase 3 — Accounts, claim links & Steward admin

## Notes for future plans

Landed in MVP phase 2 (`plans/complete/data-model-api-core/`); build on these rather than
re-creating them. Full constraint list is in `docs/plan-notes.md`.

- **Auth core already exists** in `backend/src/evertold/auth/`: `hash_token()` (sha256 —
  correct for high-entropy tokens; argon2 is for the Steward *password* only),
  `get_current_person()`, and the `CurrentPersonDep` alias routers use. The dependency is
  lookup-only — **this phase owns sliding renewal and `last_seen_at`**, which a test
  currently pins as not happening.
- **`link_token` and `device_session` tables, plus `Grant`/`Audience`/`AudienceMember`,
  are already migrated** with factories in `backend/tests/factories.py`. Claim/invite link
  *creation* is what is missing, not the schema.
- **The dev seed is a placeholder for this phase.** `EVERTOLD_DEV_SEED` mints a Steward +
  device session at boot so the API was testable before real sessions existed. Keep it for
  tests, but real session creation supersedes it; do not build features on it.
- **`login_as()` in `tests/factories.py` is the test entry point for sessions** — extend it
  rather than hand-rolling cookie setup.
- **401s are uniform** ("Not signed in" for missing/unknown/revoked). Keep it that way: no
  response may reveal whether a token existed. Claim-link pages need kind, specific copy in
  the *page*, not in the API status.

Builds on Phase 2. Paste into `/plan-feature`:

---

/plan-feature Implement the account system from `docs/ARCHITECTURE.md` §Auth flows — the
make-or-break elder experience: a Steward creates every account, and people join by opening a
one-time claim link (or scanning its QR) exactly once, gaining a durable device session with
no password ever. This phase includes the first real UI: the Steward admin area and the two
claim landing pages.

Requirements:
- First-run bootstrap: fresh instance → setup wizard creates the Steward (display name +
  argon2 password + optional email); subsequent logins via a plain login page (Steward only).
- Claim/invite links: single-use tokens (hashed at rest, 14-day expiry, re-issuable, carrying
  a grant payload for viewers), rendered as copyable URL + QR code. Opening a valid link sets
  a long-lived sliding HttpOnly device-session cookie (~13 months, renewed on use) and marks
  the token used; expired/used links get a kind explanation page with "ask ⟨Steward⟩ for a
  new link".
- Claim landing pages per UX-PRINCIPLES: Journaler — "Hi ⟨name⟩, this is your journal now"
  → straight to the app; Viewer — "You're in — you're viewing ⟨Journaler⟩'s journal",
  optional email capture (skippable, never required).
- Steward admin screens: people list (create Journaler → auto-creates their journal; create
  Viewer with journal grant + audience membership); per-person link management (issue,
  re-issue, see used/expired); device-session list with labels, last-seen, and revoke;
  audiences CRUD + membership; set the journal's standing default audience.
- Security hardening on these paths: rate-limit claim attempts and Steward login, constant
  workflow for invalid tokens, no token values in logs, CSRF-safe cookie settings
  (SameSite), all per CLAUDE.md invariants.

Tests: token lifecycle unit tests (single-use, expiry, re-issue invalidates prior, revoke
kills session, hashing — a DB leak must not yield usable links); auth-flow API tests for
claim → session → authenticated request; Playwright: full Steward journey (bootstrap →
create Grandma → open claim link in a fresh context → land signed-in), and revoked-device
lockout. Out of scope: emailing links (phase 11 — links are copied/shown manually for now).
