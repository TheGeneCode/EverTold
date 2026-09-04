# Strategy: Accounts, claim links & Steward admin (MVP phase 3)

## Overview

Turns the existing account *schema* into a working account *system*. Phase 2 landed
`Person`, `DeviceSession`, `LinkToken`, `Grant`, `Audience`, `AudienceMember` and a
lookup-only auth dependency; nothing yet creates a session, mints a link, or renders a
screen. This phase adds Steward bootstrap + password login, single-use claim/invite links
with QR, sliding device sessions, the Steward admin API and area, and the two elder-facing
claim landing pages — the first real UI in the product.

It is phased because it spans four layers and two stacks, adds a migration, and would
otherwise be a ~2000-line single run. Each phase below is sized to complete in one
`/implement-plan` session (≤8 steps, ≤400 new production lines), so a token/time-limit kill
loses at most one phase. Backend lands first (phases 1–2) so the frontend phases (3–5) have
real endpoints to build against, mirroring how `plans/complete/data-model-api-core/`
sequenced models → service → API.

Out of scope (deferred to MVP phase 11): emailing links. Links are copied or shown as a QR
by the Steward for now.

## Stack decisions

| Concern | Choice | Why |
|---|---|---|
| Claim token in the URL | **Fragment** — `https://host/join#<token>` | Fragments are never sent to the server, so the raw token cannot reach uvicorn access logs, reverse-proxy logs, or `Referer` headers. Satisfies "no token values in logs" structurally instead of by discipline. The SPA reads `location.hash`, POSTs it, then `history.replaceState`s it away. |
| Steward session lifetime | **Same `device_session` table, shorter window** (30 days vs 396 for everyone else) | One create/renew/revoke code path; the Steward's own device still appears in the device list and stays revocable. A Steward can always re-enter a password, so a year-long admin session is needless exposure. Window is a function of `person.is_steward`. |
| Session expiry storage | **Computed** as `last_seen_at + window`, no `expires_at` column | A sliding window *is* `last_seen + window`; storing it duplicates the fact and would need a migration plus a backfill for zero gain. |
| `last_seen_at` writes | **Throttled touch** — only written when it is older than `session_touch_interval_minutes` (default 60) | `auth/deps.py`'s docstring flags the real hazard: renewing on literally every request puts a write on every authenticated request. Throttling bounds it to ~1 write/hour/device while keeping the window effectively sliding. |
| Password hashing | `argon2-cffi` (`PasswordHasher`) | ARCHITECTURE §Auth flows specifies argon2 for the Steward password. `hash_token()` (sha256) stays for high-entropy tokens — see `docs/plan-notes.md`; do not merge the two. |
| QR rendering | `segno` server-side, served as SVG from a Steward-only endpoint | No CDN and no npm bundle (CLAUDE.md: "no CDN assets"). Pure-Python, zero dependencies, SVG scales for elder eyesight. |
| Rate limiting | Hand-rolled in-process fixed-window limiter | The app is a single container; `slowapi` would add a dependency and a Redis-shaped abstraction for nothing. Counters reset on restart — acceptable and documented. |
| CSRF | `SameSite=Lax` + `HttpOnly` + `Secure` (configurable off for local http) | Lax withholds the cookie on cross-site POSTs, which covers every state-changing route. No token ceremony, which matters on elder devices. |
| Failed-claim response | **One uniform outcome** for invalid / used / expired | Distinguishing them is an enumeration oracle. The page copy is kind and identical either way ("this link has already been used or has expired — ask ⟨Steward⟩ for a new one"), which satisfies the UX requirement without the oracle — the same reasoning that made 401s uniform in phase 2. |
| Bootstrap protection | Open until the first Steward exists, then permanent 409 | Self-hosted; the Steward stands the instance up themselves. No setup code to fetch from logs. |

## Architecture overview

```
backend/src/evertold/
  auth/
    tokens.py        (exists — sha256 hashing, unchanged)
    deps.py          (MODIFIED — expiry check, throttled touch, StewardDep)
    passwords.py     (NEW — argon2 hash/verify/needs_rehash)
    sessions.py      (NEW — mint/touch/revoke sessions, cookie set/clear, windows)
    ratelimit.py     (NEW — in-process fixed-window limiter)
    links.py         (NEW — issue / re-issue / redeem claim+invite tokens)
  people/
    __init__.py      (NEW)
    service.py       (NEW — create journaler/viewer, devices, audiences, default audience)
  api/
    auth.py          (NEW — status, bootstrap, login, logout, me, claim)
    admin.py         (NEW — Steward-only people/links/devices/audiences)
    schemas.py       (MODIFIED — auth + admin request/response models)
    __init__.py      (MODIFIED — register the two new routers)
  config.py          (MODIFIED — session/link/cookie/rate-limit settings)
  alembic/versions/  (NEW — add person.password_hash)

frontend/src/
  lib/
    strings.ts       (MODIFIED — all new copy)
    api/client.ts    (NEW — fetch wrapper, typed errors)
    api/auth.ts      (NEW — status/bootstrap/login/logout/claim)
    api/admin.ts     (NEW — people/links/devices/audiences)
    session.ts       (NEW — pure boot-state logic, unit-tested)
  routes/
    +layout.svelte   (MODIFIED — boot gate)
    setup/+page.svelte      (NEW — first-run wizard)
    login/+page.svelte      (NEW — Steward login)
    join/+page.svelte       (NEW — claim landing, both roles + unusable state)
    admin/+page.svelte      (NEW — people list)
    admin/people/[id]/+page.svelte  (NEW — links + devices)
    admin/audiences/+page.svelte    (NEW — audiences CRUD + default)
  e2e/
    auth.spec.ts     (NEW — bootstrap → create Grandma → claim in fresh context)
    revoke.spec.ts   (NEW — revoked-device lockout)
```

## Infrastructure to reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/auth/tokens.py` | `hash_token()` — for session, claim, and invite tokens alike. Do not re-roll. |
| `backend/src/evertold/auth/deps.py` | `CurrentPerson`, `CurrentPersonDep`, the uniform `"Not signed in"` 401. |
| `backend/src/evertold/journals/service.py` | The domain-exception pattern (`NotFoundError`/`ForbiddenError`/…) and the "HTTP stays out of the service" rule. New services raise, `main._register_error_handlers` maps. |
| `backend/src/evertold/main.py` | `_ERROR_MAP` + `_register_error_handlers` — extend, don't parallel. |
| `backend/src/evertold/db.py` | `get_session` (request dep) and `session_scope()` (outside the request cycle). Never build an engine by hand. |
| `backend/src/evertold/models/base.py` | `new_id`, `utcnow`, `UTCDateTime`, `enum_type`. `utcnow()` is mandatory — naive datetimes raise at flush. |
| `backend/tests/factories.py` | `make_person`, `make_journal`, `make_audience`, `make_grant`, and especially `login_as()` — extend it rather than hand-rolling cookie setup. |
| `backend/tests/conftest.py` | `client`, `app_db`, `db_session`, `spa_client` fixtures; `run_migrations()`. |
| `frontend/src/lib/health.ts` | The pure-logic / injectable-`fetchFn` split that makes units DOM-free. Mirror it in `session.ts` vs `api/*.ts`. |
| `frontend/src/lib/strings.ts` | Every new user-facing string goes here — tests assert against `strings.*`. |
| `frontend/e2e/health.spec.ts` + `playwright.config.ts` | Existing e2e harness: uvicorn serving the built SPA, desktop + iPhone projects. |

## Phase breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `accounts-claim-links-phase-01.md` | Session core, bootstrap & login | argon2 passwords, `person.password_hash` migration, session mint/renew/revoke with sliding expiry, rate limiter, `/api/auth/{status,bootstrap,login,logout,me}` | — |
| 2 | `accounts-claim-links-phase-02.md` | Claim links & Steward admin API | `auth/links.py`, `people/service.py`, `/api/auth/claim`, the whole `/api/admin/*` surface, QR SVG endpoint | Phase 1 |
| 3 | `accounts-claim-links-phase-03.md` | SPA auth shell & claim pages | Typed API client, boot gate, `/setup`, `/login`, `/join` (both roles + unusable state) | Phase 2 |
| 4 | `accounts-claim-links-phase-04.md` | Steward admin: people, links, devices | `/admin` people list + create, `/admin/people/[id]` link issue/re-issue with QR, device list + revoke | Phase 3 |
| 5 | `accounts-claim-links-phase-05.md` | Audiences, default audience & e2e | `/admin/audiences` CRUD + membership + standing default; the two Playwright journeys; `justfile`/README/`.env.example` updates | Phase 4 |

Each phase is sized to finish in one `/implement-plan` session. If a phase looks like it
will exceed ≈8 steps or ≈400 new production lines during implementation, stop and split it
rather than pushing through.

## Deferred / out of scope for v1

- **Emailing claim links** — MVP phase 11. Links are copied or shown as a QR by hand.
- **Verified email, passkeys, ToS, public signup** — ARCHITECTURE §Auth flows lists these as
  public-phase upgrades, explicitly not v1.
- **Persisted rate-limit counters** — in-process only; a restart clears them.
- **Steward password reset** — a Steward who forgets their password recovers via a CLI/manual
  DB step, not a self-service flow. Note it in the README.
- **`EVERTOLD_DEV_SEED`** stays for tests but is superseded by real session creation. Do not
  build on it (`plans/mvp/phase-03-accounts-claim-links.md`).
- **Logout for elders** — the endpoint exists but no elder-facing UI surfaces it
  (UX-PRINCIPLES §15: no session expiry, no re-login on elder devices).

## End-to-end verification

After all five phases:

```
just check          # lint-api test-api lint-web test-web test-e2e
```

Manual smoke on a fresh database:

1. `rm -rf backend/data && just migrate && just serve-prod`
2. Open `http://localhost:8000` → redirected to `/setup`; create the Steward.
3. Admin → create Journaler "Grandma" → confirm a journal was auto-created.
4. Issue her claim link; copy the URL and scan the QR with a phone.
5. Open the link in a private window → "Hi Grandma, this is your journal now."
6. Back in admin → her device appears with a label and a last-seen time; revoke it.
7. Reload the private window → locked out, kind copy, no crash.
8. Re-issue the link; confirm the *first* link is now dead and the new one works.
