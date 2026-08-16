# Strategy: Granting an existing person access to another journal

## Overview

`docs/FUTURE-IDEAS.md` Tier 1 item 2. The *reading* side of a multi-journal Viewer already
works end to end: `journals/service.py::list_journals` returns everything a person writes or
holds a `Grant` on, `frontend/src/lib/viewer/selection.ts`'s `readableJournals` /
`pickSelectedJournal` drive the header switcher in `(viewer)/+layout.svelte`, and the Journal
tab is per-journal. The **admin** side cannot express it: `POST /admin/people/viewer`
(`backend/src/evertold/api/admin.py:200`) always calls `people_service.create_viewer`, which
always creates a **new** `Person` scoped to one `journal_id`, and no route adds a grant to
somebody who already exists. So a granddaughter who reads both grandparents' journals is
invited twice, as two accounts, with two links and two devices' worth of history.

The whole domain-layer job is already done and already idempotent —
`people_service.grant_viewer` (`backend/src/evertold/people/service.py:157`) tops up a `Grant`
and its `AudienceMember` rows without duplicating either, and is already shared by
`create_viewer` and the claim path. What is missing is a *route*, a *revoke*, and a control on
`/admin/people/[id]`.

Two phases, split at the API boundary: phase 1 is backend-only and independently testable with
`TestClient`; phase 2 is the Steward's control. Each is sized to complete in one
`/implement-plan` session, so a token limit loses at most one phase.

Model tiering convention: see `plans/V2-TIER-1.md` — Sonnet is the default implementer.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Grant listing shape | New `GET /admin/people/{person_id}/grants` returning `PersonGrantOut[]` | Leaves `AdminPersonOut.role` / `.journal_id` untouched. Those two fields are wrong for a multi-role person and `plans/multi-role-people/` fixes them properly; widening them here would mean reshaping the same schema twice. |
| Revoke semantics | Delete the `Grant` row **and** the person's `AudienceMember` rows for that journal's audiences; leave `EntryShare` rows alone | `visible_entry_filter`'s viewer branch is gated on `has_grant`, so dropping the grant alone already cuts every read. Membership goes too, because `set_audience_members` rejects an ungranted person (`_require_grants_on`) and leaving orphan rows would make the roster lie. `EntryShare` rows are the *Journaler's* explicit per-entry decisions — inert without a grant, and destroying them would silently discard an elder's choice. |
| No-hard-delete invariant | Revoke is a real delete, documented as an accepted exception | Same reasoning `people_service.delete_audience` already records: a grant is an access label, not a memory. `CLAUDE.md`'s invariant is about entry bodies and drafts. |
| Self-grant | Refused with a new `SelfGrantError` → 409 | A `Grant` naming the journal's own writer is meaningless (`visible_entry_filter`'s `is_journaler` branch already covers them) and would make them appear in their own journal's reader picker (`journals/service.py::list_journal_readers` filters on `GrantRole.viewer`, which such a row would satisfy). |
| Audience selection on grant | Default to the journal's standing audience, same as the create-viewer form | `routes/admin/+page.svelte::addViewer` already does exactly this, with the comment "so a new Viewer can actually see something the moment they claim their link". One behaviour, not two. |

## Architecture Overview

```
backend/src/evertold/
  people/service.py          # + list_grants, revoke_viewer, SelfGrantError; grant_viewer gains a self-grant guard
  api/schemas.py             # + PersonGrantOut, GrantCreateIn
  api/admin.py               # + GET/POST /admin/people/{id}/grants, DELETE .../grants/{journal_id}
  main.py                    # + SelfGrantError in _ERROR_MAP
backend/tests/
  test_admin_grants.py       # new module

frontend/src/lib/
  api/admin.ts               # + PersonGrant, listPersonGrants, grantJournal, revokeJournal
  admin/grants.ts            # new: pure presentation helpers
  admin/grants.test.ts       # new
  strings.ts                 # + strings.admin.grant*
frontend/src/routes/admin/people/[id]/
  +page.svelte               # + "Journals they can read" section
frontend/e2e/
  admin-grants.spec.ts       # new
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/people/service.py:157` | `grant_viewer` — already idempotent, already validates audience ownership via `_require_audiences_of` |
| `backend/src/evertold/people/service.py:182` | `_require_audiences_of` — the only guard stopping a foreign journal's audience id |
| `backend/src/evertold/api/admin.py:108` | `_audience_out` — the per-journal audience shape and the ownership re-assert pattern |
| `backend/src/evertold/main.py:49` | `_ERROR_MAP` — domain exception → status + plain-language fallback |
| `backend/tests/factories.py` | `make_person`, `make_journal`, `make_audience`, `make_grant`, `make_entry` |
| `backend/tests/conftest.py` | `db_session`, `client`, `app_db` fixtures |
| `frontend/src/lib/admin/people.ts` | The pure-presentation split (`roleLabel`, `personLinkSummary`): choose copy, never author it |
| `frontend/src/routes/admin/+page.svelte:60-80` | `addViewer` — the "default them into the standing audience" behaviour to mirror |
| `frontend/src/routes/admin/people/[id]/+page.svelte` | Section layout, `refresh()`, `ApiError` → `error` handling |
| `frontend/e2e/audiences.spec.ts`, `frontend/e2e/steward.ts` | Steward e2e helpers and the admin navigation pattern |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `journal-grants-phase-01.md` | Grant/revoke API | `GET`/`POST`/`DELETE` `/admin/people/{id}/grants`, service functions, `SelfGrantError`, backend tests | — |
| 2 | `journal-grants-phase-02.md` | Steward's control | "Journals they can read" section on `/admin/people/[id]`, API client, strings, vitest + e2e | Phase 1 |

Each phase is ≤6 steps and ≤300 new lines.

## Deferred / Out of Scope

- **Changing which audiences an existing grant points at.** Adding a grant picks the standing
  audience; refining membership afterwards is what `/admin/audiences` already exists for.
- **Granting a `steward`-role grant.** `GrantRole.steward` exists but nothing issues one and
  reads ignore the distinction (`visible_entry_filter`: "Grant role does not affect reads").
- **Inviting by email from this control.** The person already exists and already has a link
  history; `POST /admin/people/{id}/links/send` is the path for re-sending.
- **Fixing `AdminPersonOut.role` / `.journal_id`** — `plans/multi-role-people/` phase 1.

## End-to-End Verification

```powershell
cd backend; uv run pytest tests/test_admin_grants.py tests/test_admin_api.py tests/test_visibility.py -q
cd backend; uv run ruff check src tests
cd frontend; npm run lint; npm run check; npm run test:unit
cd frontend; npx playwright test e2e/admin-grants.spec.ts e2e/viewer-no-leak.spec.ts
```

Manual: create two Journalers and one Viewer on the first journal. From
`/admin/people/<viewer>`, grant the second journal. Claim the Viewer's link on a second
browser profile and confirm the header switcher in `(viewer)/+layout.svelte` now offers both
names. Revoke the second grant from admin and confirm the switcher drops back to one journal
and `/journals/<second>` no longer renders.
