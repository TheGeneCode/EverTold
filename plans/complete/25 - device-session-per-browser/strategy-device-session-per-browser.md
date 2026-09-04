# Strategy: One device session row per browser

## Overview

`docs/BACKLOG.md` item 8: signing out and back in on the same browser leaves a second entry
in the Steward's device list, and nothing can ever remove it. Over a year of ordinary Steward
use that list becomes a wall of ghosts, and the row the Steward is *reading the page on right
now* sits below several dead copies of itself.

The cause is that a `device_session` row records one **sign-in**, not one **device**.
`api/auth.py::_sign_in` (L91-96) unconditionally mints a fresh row; `logout` (L191-197) only
stamps `revoked_at` and the row lives forever; `people/service.py::list_devices` (L741-752)
returns every row ever created, revoked included, unbounded; and
`routes/admin/people/[id]/+page.svelte` (L672-727) renders each one with its own rename box.
The claim route already solves the same problem for elders (`api/auth.py` L423-440
revokes-and-replaces a same-person row on the same browser), so this is structurally
Steward-only — elders get a ~13-month sliding window and never meet a login screen.

End state: **one browser produces exactly one `device_session` row for a given person**,
across any number of sign-out/sign-in cycles, and the admin list shows live devices plainly
with signed-out history folded into one disclosure. A persistent, hashed-at-rest device key
cookie is what lets a returning browser be recognised; it authenticates nothing on its own.

Phased because the presentational fix is worth shipping on its own the same day, and because
the identity fix carries a schema migration that must land, be verified, and be reversible
before any route reads the new columns.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Recognising a returning browser | Second cookie holding a 256-bit random **device key**, stored only as `hash_token(raw)` in `device_session.device_key_hash` | No fingerprinting, no new table, and it reuses the exact hashed-token discipline `CLAUDE.md` already mandates for claim/invite/session tokens |
| Is the device key a credential? | **No.** `auth/deps.py::resolve_current_person` never reads it. It only names *which row* a successful password login should reuse | Keeps the auth surface exactly where it is; a stolen device cookie grants nothing |
| Reuse semantics | Rotate the existing row in place: new `token_hash`, `revoked_at = None`, `last_seen_at = now`, **keep `label`** | Keeps `device_session.id` stable, so the `sync_op.device_session_id` FK and the sync/search rate-limit buckets survive a sign-out — and a Steward's rename (BACKLOG item 11) survives too |
| Which revoked rows may be reused | Only rows revoked by the person themself, a password reset, or a claim replacement. **Never** a Steward's deliberate "Sign this device out" | User decision, 2026-09-04: the reported bug is the Steward's *current* device appearing as an old one; a Steward's explicit remote revoke is a record that must stay honest |
| How the reason is known | New nullable `device_session.revoked_reason` enum column, set at all five `revoke_session` call sites | The alternative (inferring from who called) is not recoverable after the fact and cannot survive a restart |
| Cleaning up existing rows | Presentational only — a `<details>` disclosure | HARD CONSTRAINT: `sync_op.device_session_id` is a **non-null** FK (`models/misc.py:139`) and `device_session` is a counted checkpoint table (`checkpoint/meta.py:28`). Rows can never be hard-deleted |
| Server-side cap on `list_devices` | **Rejected.** The API keeps returning every row | The list is audit surface; Phase 1's disclosure solves the clutter without lying to the client. Revisit only if a real family ever exceeds a screenful |
| Device key cookie survives logout | Yes, deliberately. No "forget this device" affordance in v1 | User decision, 2026-09-04: the shared-public-computer case is too rare to spend the UI on, and the cookie's survival is precisely what makes the reunion work |

## Architecture Overview

```
backend/
  alembic/versions/
    <new>_add_device_session_key_and_revoke_reason.py   NEW  (down_revision = "c59162d149e7")
  src/evertold/
    config.py                     device_cookie_name, device_key_ttl_days
    models/people.py              DeviceSession.device_key_hash, .revoked_reason; RevokeReason enum
    auth/sessions.py              new_device_key(), set_device_cookie(), adopt_or_create_session(),
                                  revoke_session(..., reason)
    api/auth.py                   _sign_in() reads/sets the device cookie; logout/reset/claim
                                  pass a RevokeReason
    api/admin.py                  revoke_device passes RevokeReason.steward;
                                  AdminPersonOut.device_count counts live rows only
    people/service.py             live_device_count(); has_live_device + removal_impact share it;
                                  remove_person passes RevokeReason.person_removed
  tests/
    test_auth_sessions.py         reuse matrix, no-auth-bypass proof
    test_admin_api.py             device_count semantics, steward-revoked row is not reused
frontend/
  src/lib/strings.ts              devicesPreviousHeading, noPreviousDevices
  src/lib/admin/people.ts         partitionDevices()
  src/lib/admin/people.test.ts    partitionDevices units
  src/lib/admin/personPage.svelte.test.ts   live vs previous rendering
  src/routes/admin/people/[id]/+page.svelte  device section split
  e2e/device-reuse.spec.ts        NEW — sign out, sign back in, still one row
docs/
  ARCHITECTURE.md   §Auth flows: the second cookie, one row per browser
  GLOSSARY.md       "Device key"
  BACKLOG.md        item 8 closed in the established style
.env.example        EVERTOLD_DEVICE_KEY_TTL_DAYS
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/auth/tokens.py::hash_token` | SHA-256 hashing for the device key — same discipline as session/claim tokens |
| `backend/src/evertold/auth/sessions.py::set_session_cookie` | Cookie-flag shape (HttpOnly, SameSite=Lax, `settings.cookie_secure`, `path="/"`) to mirror exactly |
| `backend/src/evertold/models/base.py::enum_type` | Portable TEXT enum + real CHECK for `RevokeReason` |
| `backend/alembic/versions/c59162d149e7_widen_linkpurpose_password_reset.py` | `op.batch_alter_table` idiom and the loud-refusal downgrade pattern |
| `backend/alembic/env.py::run_migrations_online` | Already brackets the whole run in `PRAGMA foreign_keys=OFF/ON` with a post-run `foreign_key_check`, so a batch rebuild of `device_session` (an FK parent of `sync_op`) is safe without per-migration ceremony |
| `backend/src/evertold/api/auth.py` L423-440 (claim) | The precedent for same-person-same-browser row replacement, including the shared-tablet person-mismatch rule |
| `backend/tests/factories.py::login_as` | Existing session-minting helper for backend tests |
| `frontend/src/lib/admin/reseed.ts::reseedRecord` | Already wired for `deviceNames`; must keep working when the list is split |
| `frontend/src/routes/admin/people/[id]/+page.svelte` L727-799 (remove-person block) | The plain-`<details>` disclosure pattern Phase 1 copies (UX-PRINCIPLES §7: no modals) |
| `frontend/e2e/revoke.spec.ts` | Two-browser-context Playwright shape for the Phase 4 spec |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `device-session-per-browser-phase-01.md` | Layer B — fold signed-out devices away | Admin person page shows live devices plainly, signed-out ones inside one `<details>`; `device_count` on the people list stops counting dead rows | — |
| 2 | `device-session-per-browser-phase-02.md` | Schema + revoke provenance | Migration adding `device_key_hash` + `revoked_reason`; `RevokeReason` enum; all five `revoke_session` call sites record why. No behaviour change yet | 1 (independent, but sequenced) |
| 3 | `device-session-per-browser-phase-03.md` | The device cookie + row reuse | `adopt_or_create_session`; `_sign_in` and `claim` reuse the browser's row; cookie config; the no-auth-bypass proof | 2 |
| 4 | `device-session-per-browser-phase-04.md` | Docs, e2e, close the item | Playwright sign-out/sign-in spec; ARCHITECTURE/GLOSSARY/.env.example; BACKLOG item 8 closed in house style | 3 |

## Deferred / Out of Scope for v1

- **"Sign out and forget this device"** — user decision 2026-09-04: too much edge case for the value.
- **Server-side cap or pagination on `GET /admin/people/{id}/devices`** — Phase 1's disclosure
  makes it unnecessary; the endpoint stays a complete audit view.
- **A retention job that archives long-dead device rows** — blocked by the `sync_op` FK, and
  Phase 3 removes the growth source that would justify it.
- **Backfilling `device_key_hash` for rows that predate the migration** — impossible by
  construction (the browser was never handed a key). Those rows simply never match, get a
  fresh row on the next sign-in, and Phase 1 keeps them out of the way.
- **Recognising the same browser across a cleared cookie jar, a private window, or a
  different browser** — genuinely different devices as far as this design is concerned.

## End-to-End Verification

```
just lint-api
just test-api
just lint-web
just test-web
just test-e2e
just migrate          # after phase 2; must also survive `uv run alembic downgrade -1`
```

Manual smoke after Phase 3, on a real browser (not the test client), because the whole
feature is cookie transport:

1. Sign in as the Steward, open `/admin/people/<steward id>`, note the single device row and
   rename it to something recognisable.
2. Sign out from the settings sheet, sign back in with the password.
3. The device list still holds **one** row, still carrying the rename, showing "Last used
   today" — no "Signed out by you" copy of the device being read on.
4. Sign in from a second browser: a second row appears. Sign that one out from the admin list
   ("Sign this device out"), then sign in again on it — that browser gets a **new** row and the
   Steward-revoked row stays in the "Previously signed out" disclosure, unresurrected.
