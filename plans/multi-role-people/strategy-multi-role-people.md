# Strategy: One person, more than one role

## Overview

`docs/FUTURE-IDEAS.md` Tier 1 item 1. The database already allows it — `Grant` is per-journal,
`Person.is_steward` is a separate flag, and `Journal.journaler_person_id` names the writer —
but no surface can express it, and three separate places actively refuse it:

- `_person_role` (`backend/src/evertold/api/admin.py:121`) returns `"steward"` before it looks
  at anything else, and `_admin_person_out` takes `.limit(1)` on grants, so a person with two
  relationships is displayed with one.
- `landingRouteFor` (`frontend/src/lib/session.ts:66`) always lands a Steward on `/admin`,
  "even if they also write a journal" — stated in its own docstring — and there is no way for
  the family to say otherwise.
- **Both shell guards bounce them.** `(journaler)/+layout.svelte` allows
  `!facts.is_steward && facts.has_own_journal` and `(viewer)/+layout.svelte` allows
  `!facts.is_steward && facts.has_grants`, so a Steward who writes a journal cannot reach the
  Journaler shell *at all*, by any route. This is the load-bearing bug; the labelling is
  cosmetic beside it.
- `POST /admin/people/journaler` always makes a **new** `Person`, so there is no way to create
  a journal *for* somebody who already exists.

Four phases. Phase 1 makes the backend's picture of a person honest; phase 2 fixes routing and
shell access, which is what actually unblocks the feature; phase 3 adds the missing "give this
person a journal" action; phase 4 makes every frontend surface say what is true. Each phase is
sized to complete in one `/implement-plan` session, so a token limit loses at most one phase.

Model tiering convention: see `plans/V2-TIER-1.md` — Sonnet is the default implementer.

## Scope

**In scope** (the two scenarios chosen at planning time):

1. **A Steward who also writes their own journal.** Needs plural role labelling, a route that
   gives an existing person a journal, relaxed shell guards, a landing override, and a fixed
   claim greeting.
2. **A Journaler who also reads someone else's journal.** Half-built already — the Journaler
   shell has a Family tab and the Viewer shell has `viewer-back-to-own`. The admin action that
   grants it is `plans/journal-grants/`; what remains here is labelling and the guard fix.

**Out of scope:** "A Viewer promoted to Journaler later." Phase 3's
`POST /admin/people/{person_id}/journal` is the exact mechanism that scenario needs, so it
becomes a follow-up rather than a rewrite. It stays in `docs/FUTURE-IDEAS.md`.

## Depends on

`plans/journal-grants/` — phase 4 rewrites `frontend/src/lib/admin/grants.ts`'s
`grantableJournals`, which that feature introduces. Run journal-grants first.

That dependency is not cosmetic. `grantableJournals` filters candidates on
`candidate.role === 'journaler'`, and after phase 1 a Steward who also writes still reports
`role === 'steward'` — so their journal would silently vanish from every other person's grant
picker. Phase 4 step 3 is the fix, and it is the reason phase 4 is not optional polish.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Role shape on the wire | **Add** `roles: list[...]` and `journals: list[PersonJournalOut]`; **keep** `role` and `journal_id` as the *primary* relationship | Every existing caller (`roleLabel`, `sortPeople`, the prompts/facts links, `grantableJournals`) reads the singular fields. Removing them means a flag-day rewrite of five call sites in the same commit as a schema change. Keeping them and documenting them as "primary" lets phase 4 migrate call sites deliberately. |
| Landing override | Persisted `person.default_surface` (`'admin' \| 'journal' \| 'feed' \| NULL`) | A Steward must be able to set it *for* an elder, and it has to survive a new device — which is precisely the person who cannot fix it themselves. A Dexie preference fails both. |
| Override validation | `landingRouteFor` falls back to the cascade when the stored surface is not one the person can actually reach | A grant revoked after the Steward set `'feed'` would otherwise strand them on a shell whose guard immediately bounces them — a redirect loop, and the guard's own `applyDecision` would send them straight back. The rule is: an override *reorders* legitimate destinations, it never invents one. |
| Shell guards | Drop the `!facts.is_steward` leg from both `(journaler)` and `(viewer)` | Being a Steward is not evidence you do not also write or read. `/admin`'s own guard (`routes/admin/+layout.svelte`) stays `is_steward`, which is the check that actually protects anything. |
| Journal creation for an existing person | New `POST /admin/people/{person_id}/journal`, refusing 409 if they already write one | `create_journaler` conflates "make a Person" with "make a Journal". Phase 3 splits the journal half out and has `create_journaler` call it, so there is one journal-creation path, not two (CLAUDE.md: zero code duplication). |
| Claim greeting | Derive `ClaimOut.role` from **what the link is for**, not from `person.is_steward` | `api/auth.py::claim` currently returns `"steward"` for a Steward redeeming a `claim`-purpose link on their own journal, so the first screen they ever see greets them as an administrator instead of a writer. |

## Architecture Overview

```
backend/
  alembic/versions/<rev>_add_person_default_surface.py   # new, down_revision = b8e2f5a71c04
  src/evertold/models/people.py                          # + Person.default_surface
  src/evertold/people/service.py                         # + PersonJournal, person_journals,
                                                         #   person_roles, set_default_surface,
                                                         #   create_journal_for
  src/evertold/api/schemas.py                            # + PersonJournalOut, SurfaceUpdate;
                                                         #   AdminPersonOut + roles/journals/
                                                         #   default_surface; PersonOut +
                                                         #   default_surface
  src/evertold/api/admin.py                              # _admin_person_out rewrite;
                                                         #   PATCH /people/{id}/surface;
                                                         #   POST /people/{id}/journal
  src/evertold/api/auth.py                               # claim() role derivation
backend/tests/
  test_admin_people_roles.py                             # new
  test_admin_person_journal.py                           # new

frontend/src/lib/
  api/auth.ts            # Person.default_surface
  api/admin.ts           # AdminPerson.roles / .journals / .default_surface; setDefaultSurface;
                         #   createJournalForPerson
  session.ts             # LandingFacts.default_surface; landingRouteFor honours + validates it
  sync/session.ts        # CachedAuth.default_surface
  shell/guard.ts         # passes default_surface through
  admin/people.ts        # roleLabel / sortPeople from roles; writesJournalId helper
  admin/grants.ts        # grantableJournals reads roles/journals
  strings.ts             # role + surface + journal-creation copy
frontend/src/routes/
  +layout.svelte                       # identity() caches default_surface
  (journaler)/+layout.svelte           # guard drops !is_steward; + Admin link
  (viewer)/+layout.svelte              # guard drops !is_steward
  admin/+page.svelte                   # journaler picker from roles
  admin/people/[id]/+page.svelte       # surface picker, "give them a journal", plural roles
frontend/e2e/
  multi-role.spec.ts                   # new
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/alembic/versions/b8e2f5a71c04_add_person_notify_prefs.py` | The additive-migration + reversible `downgrade()` shape, and it is the current head |
| `backend/src/evertold/people/service.py:102` | `create_journaler` — the journal + starter-audience + default-audience block phase 3 extracts |
| `backend/src/evertold/api/admin.py:705` | `patch_cadence` — the shape of a small single-purpose `PATCH` on the admin router |
| `backend/src/evertold/api/admin.py:400` | `patch_person_contact` — set-only via `model_fields_set` |
| `backend/src/evertold/journals/service.py:117` | `list_journals` — the "writes or is granted" query and its `created_at` ordering |
| `frontend/src/lib/session.ts` | `LandingFacts` / `landingRouteFor` purity split — the layout navigates, this decides |
| `frontend/src/lib/shell/guard.ts` | `guardShell(belongsHere)` — facts-based, already documented as allowing combinations |
| `frontend/src/lib/sync/session.ts:41` | `readAuth`'s `cached.has_grants ?? false` — the pattern for defaulting a field a remembered session predates |
| `frontend/src/lib/admin/people.ts` | `roleLabel`, `sortPeople`, `ROLE_ORDER` |
| `frontend/e2e/shell-guard.spec.ts`, `viewer-landing.spec.ts` | The existing landing/guard e2e coverage this must not regress |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `multi-role-people-phase-01.md` | Honest person shape | `person.default_surface` migration; `person_roles`/`person_journals`; `AdminPersonOut` gains `roles`/`journals`/`default_surface`; `PATCH /admin/people/{id}/surface` | `plans/journal-grants/` phase 1 |
| 2 | `multi-role-people-phase-02.md` | Routing & shell access | Both shell guards stop excluding Stewards; `landingRouteFor` honours a validated override; `CachedAuth` carries it; admin picker to set it | Phase 1 |
| 3 | `multi-role-people-phase-03.md` | Give an existing person a journal | `create_journal_for` service + `POST /admin/people/{id}/journal` + admin action; claim greeting derived from the link, not the flag | Phase 2 |
| 4 | `multi-role-people-phase-04.md` | Say what is true | `roleLabel`/`sortPeople`/`grantableJournals` read `roles`/`journals`; person page lists every relationship; Journaler shell gets an Admin link | Phase 3, and `plans/journal-grants/` phase 2 |

Each phase is ≤7 steps and ≤400 new lines.

## Deferred / Out of Scope for v1 of this feature

- **Viewer promoted to Journaler** — see Scope above.
- **Per-journal roles beyond `viewer`.** `GrantRole.steward` exists but nothing issues one and
  `visible_entry_filter` documents that role does not affect reads.
- **Letting the elder choose their own landing surface.** `default_surface` is set by the
  Steward on the admin screen; UX-PRINCIPLES §15 keeps account management off elder devices.
- **A Steward reading a journal they administer.** Administering is not reading, and
  `visible_entry_filter` has no steward branch on purpose. A Steward who should also *read*
  gets a real `Grant` through `plans/journal-grants/`.

## End-to-End Verification

```powershell
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
cd frontend; npm run lint; npm run check; npm run test:unit
cd frontend; npx playwright test e2e/multi-role.spec.ts e2e/shell-guard.spec.ts e2e/viewer-landing.spec.ts e2e/auth.spec.ts
```

Manual: as the Steward, give yourself a journal from `/admin/people/<you>`, set your landing
surface to "Their journal", sign out and back in, and confirm you land on `/home` with an
Admin link in the header — then confirm `/admin` still renders when you follow it. Separately,
grant a Journaler a viewer grant on a second journal and confirm the Family tab and
`viewer-back-to-own` round-trip works in both directions.
