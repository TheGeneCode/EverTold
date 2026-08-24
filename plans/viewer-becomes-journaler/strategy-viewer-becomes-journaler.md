# Strategy: A Viewer Promoted to Journaler

## Overview

`FUTURE-IDEAS.md` item 1's third scenario — Grandma reads Grandpa's journal, then starts her
own. The *mechanism* already shipped with `plans/complete/15 - multi-role-people/`:
`POST /admin/people/{person_id}/journal` (`people/service.py::give_journal`) gives any existing
person a journal, and the admin person page already offers it to anyone who doesn't yet write
one. What remains is everything that assumed the person receiving a journal was a **stranger**:
the copy calls them a Steward, the route hands the Steward a one-time credential the recipient
doesn't need, redeeming it mints a second device session on a phone that already has one, and
a warm PWA never notices the journal exists at all.

Three phases, each shippable and each sized for one `/implement-plan` session so a token-limit
kill loses at most one. Phase 1 is the Steward's screen, phase 2 is the claim flow, phase 3 is
the promoted person's own already-running app. Phases 1 and 2 are independent of each other;
phase 3 stands alone but is the one that makes the promotion visible without any link at all,
so it is last on purpose — phases 1 and 2 make the link path correct first.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Optional link on the promotion response | New `GivenJournalOut` schema, **not** loosening `NewPersonOut.link` to nullable | `NewPersonOut` is the create-flow contract that `routes/admin/+page.svelte::created` and `holdIssued(personId, link)` both read as non-null. The two create flows *always* mint a link; only promotion sometimes doesn't. Loosening the shared shape would push a null check into two screens that can never see one. |
| "Live device" = `revoked_at IS NULL` | Not also `is_expired(...)` | An elder's session window is long and a quiet session is still the phone in their hand. `removal_impact.device_count` already counts exactly this way (`people/service.py::removal_impact`); a second definition of "live device" in the same file would be the drift this codebase avoids. |
| Re-claim revokes the caller's own session | Inside the claim transaction, before minting | The cookie is overwritten regardless, so the old row is already orphaned — it just stays *live* in the Steward's device list until the window expires, and elder sessions do not expire. Reusing the existing session instead (mint nothing) was rejected: it consumes a single-use token for no session, which breaks "a link works once and signs this device in". |
| `ClaimOut.returning` is derived, never stored | Computed from `resolve_current_person` at claim time | It is a fact about *this request*, not about the person. Storing it would be a column that is stale the moment it is written. |
| Shell flags read from a `$state` module, not a one-shot `readAuth` | `$lib/boot/authState.svelte.ts` | Both shells read `journal_id`/`has_grants` once on mount today, so a mid-session change is invisible until relaunch. A shared reactive holder updates them in place with **no navigation** — an elder mid-entry must never be yanked to another shell because a fact changed. |
| Promotion sets `default_surface = "journal"` for everyone, not just Stewards | Existing `is_steward` clause dropped; `default_surface is None` guard kept | The cascade already lands a promoted Viewer on `/home`, so the destination is unchanged. The gain is that the surface picker then reads "Their own journal" instead of "Work it out for them" — the family can *see* the choice that was made for them and change it. |

## Architecture Overview

```
backend/src/evertold/
  people/service.py          # + has_live_device(); give_journal() surface clause widened
  api/schemas.py             # + GivenJournalOut; ClaimOut.returning
  api/admin.py               # give_person_journal(): conditional link issue
  api/auth.py                # claim(): revoke the caller's own same-person session; returning
backend/tests/
  test_admin_person_journal.py   # extended
  test_claim_api.py              # extended
  test_auth_sessions.py          # extended (re-claim de-duplication)

frontend/src/lib/
  api/admin.ts               # + GivenJournal; giveJournal() returns it
  api/auth.ts                # ClaimResult.returning
  admin/promotion.ts         # NEW — pure: which give-journal copy this person gets
  admin/promotion.test.ts    # NEW
  boot/identity.ts           # NEW — identity() lifted out of the root layout
  boot/authState.svelte.ts   # NEW — the reactive CachedAuth both shells read
  boot/identity.test.ts      # NEW
  strings.ts                 # promotion copy, join returning copy
frontend/src/routes/
  +layout.svelte             # imports identity(); foreground refresh effect
  join/+page.svelte          # returning greeting
  admin/people/[id]/+page.svelte    # promotion section reads promotion.ts
  (journaler)/+layout.svelte # ownJournal from authState
  (viewer)/+layout.svelte    # ownJournal from authState
frontend/e2e/
  viewer-promotion.spec.ts   # NEW — the whole journey
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/people/service.py::give_journal` | The promotion transaction itself — unchanged except the `default_surface` clause |
| `backend/src/evertold/people/service.py::list_devices` | The `DeviceSession` query shape `has_live_device` mirrors |
| `backend/src/evertold/auth/deps.py::resolve_current_person` | Optional-session lookup that answers "is this browser already signed in, and as whom" without a 401 |
| `backend/src/evertold/auth/sessions.py::revoke_session` | Idempotent revocation; already used by the Steward's device list |
| `backend/src/evertold/api/admin.py::_admin_person_out` | The person shape the promotion response returns |
| `frontend/src/lib/admin/removal.ts` | The precedent for a pure `lib/admin/*.ts` helper that turns API shapes into elder-facing sentences, unit-tested apart from the page |
| `frontend/src/lib/session.ts::landingRouteFor` / `LandingFacts` | Unchanged; phase 3's refresh feeds it fresher facts, nothing more |
| `frontend/src/lib/sync/session.ts` (`CachedAuth`, `readAuth`, `rememberAuth`) | The cache phase 3's `authState` mirrors reactively |
| `frontend/e2e/steward.ts`, `frontend/e2e/multi-role.spec.ts` | Steward sign-in helper and the promotion e2e precedent |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `viewer-becomes-journaler-phase-01.md` | The Steward's screen | Promotion copy that names what this person actually is, and a one-time link minted only when somebody genuinely needs one | — |
| 2 | `viewer-becomes-journaler-phase-02.md` | Claiming with a session already in hand | A re-claim leaves one device session, not two, and the join page greets a returning person as returning | — (independent of phase 1) |
| 3 | `viewer-becomes-journaler-phase-03.md` | The warm app notices | An already-open PWA picks up the new journal on foreground, with no navigation and no relaunch | Phases 1–2 (e2e journey asserts their copy) |

Each phase is sized to finish in one `/implement-plan` session (≈ ≤8 steps, ≤400 new lines).

## Deferred / Out of Scope for v1 of this feature

- **Claim/invite email copy.** `mail/copy.py::CLAIM_BODY` ("This link opens your journal on this
  device and keeps you signed in") is already correct for a promoted person on a new device, and
  after phase 1 a person with a live device is not handed a link to send at all. Changing the
  mail would mean teaching `enqueue_link_delivery` about promotion, for one sentence.
- **Refreshing the Viewer's *journal list* on foreground.** Phase 3 refreshes the identity flags
  (`journal_id`, `has_grants`, `default_surface`) so the shells' cross-links appear. The
  Viewer's journal switcher (`(viewer)/+layout.svelte::adopt`) still reloads on its own mount.
  A newly *granted* journal appearing in the switcher without a relaunch is the same shape of
  problem and worth its own pass.
- **Re-running `guardShell` after a foreground refresh.** If a foreground refresh reveals the
  person has *lost* a surface (a journal retired, a grant revoked), phase 3 leaves them on the
  shell they are standing in until the next navigation, which re-guards. Bouncing a reading
  elder mid-entry is the worse failure.
- **Multi-journaler collaboration.** `give_journal` still refuses a second journal
  (`AlreadyWritesError`). That is `FUTURE-IDEAS.md` item 15, unchanged.

## End-to-End Verification

```powershell
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
cd frontend; npm run lint; npm run check; npm run test:unit
cd frontend; npx playwright test
```

Then the manual pass no test covers, on a phone at 200% OS font scale:

1. As a Steward, open a Viewer who has claimed a device. The promotion section says they read
   somebody's journal (not that they look after the family), and offers **no** one-time link —
   it says the journal will be there next time they open Evertold.
2. Leave that Viewer's PWA open on `/feed` on a second device. Promote them. Background the app
   and bring it forward: the header's "My journal" link appears without a relaunch, and the
   feed they were reading is still on screen and still scrolled where they left it.
3. Promote a Viewer who has **never** claimed a device. A one-time link and QR appear. Open it
   in a fresh browser: the greeting is the journaler welcome and it lands on `/home`.
4. Open that same link's replacement on a device that is already signed in as that person: the
   greeting says "welcome back", and the Steward's device list for them still shows one live
   device, not two.
