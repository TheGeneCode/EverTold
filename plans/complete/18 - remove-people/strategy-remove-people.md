# Strategy: Remove mistakenly-added people

## Overview

A Steward can add Journalers and Viewers from `/admin` but has no way to take one back:
`docs/FUTURE-IDEAS.md` item 9. A wrong name, a duplicate row, a person invited to the wrong
journal — all of it is permanent, and the people list only grows. This feature adds a
**soft-delete path for people**: `person.removed_at` ends every read and every email, keeps
every grant and group membership intact so **Restore is a true undo**, and never touches a
word anybody wrote. When the removed person *writes* a journal, the journal is **retired**
(`journal.retired_at`) rather than deleted — cadence stops, it drops out of Viewers' feeds and
switchers, and its entries, shares and exports stay exactly where they are.

Phased in four slices because the enforcement is a security boundary and the read-path filters
are spread over seven files: each phase is sized to complete in a single `/implement-plan`
session, so a token or time limit loses at most one phase. It follows the shape of
`plans/complete/15 - multi-role-people/` (schema → service → API → admin UI, one phase each).

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Column name on `person` | `removed_at`, **not** `deleted_at` | Every other `deleted_at` in this schema means "in the 30-day trash, purgeable by `jobs/purge.py`". A removed person is never purged and `Person` is not a `SyncMixin`, so reusing the name would invite a reader — or a future purge job — to treat a person like a trashed entry. |
| Column name on `journal` | `retired_at` | Same reasoning, and it matches the vocabulary already used for retired prompts (`prompts/service.py::retire`). |
| Where removal is enforced | `auth/deps.py::resolve_current_person` returns `None` for a removed person | One chokepoint every authenticated route already passes through. A missed list filter then leaks a *name*, never a memory — whereas the alternative (deleting grants) would make Restore lossy and leave a removed Steward holding a live session. |
| What removal deletes | **Nothing.** `Grant`, `AudienceMember` and `EntryShare` rows all stay | The same reasoning `revoke_viewer` already applies to `EntryShare`: they are inert without a live person, and deleting them silently discards decisions the Steward and the elder made. Keeping them is what makes Restore give back the exact same journals and groups. |
| What retirement gates | Journal **listing** and **cadence** only — never `visible_entry_filter` | `journals/visibility.py` is the one entry-visibility predicate in the app, guarded by `test_visibility_property.py`. Retirement is a listing state, so `GET /api/journals` drops the journal, `putJournals` (which replaces rather than merges) prunes it from the Dexie mirror, and `feedItems` drops its entries for free — with zero change to the predicate or to sync. A deep-linked entry still reads, which is honest: the memories are still there. |
| Export format | `FORMAT_VERSION` stays **1** | `export/canonical.py::person_record` and `journal_record` already serialize a subset of columns; `removed_at`/`retired_at` are this instance's admin state, not the family's archive. No bump, no `importer/reader.py` change, no re-snapshotting. |
| Restore window / purge | None. A removed person stays removed until a Steward restores them | Memories are sacred, and nothing schedules `purge_expired_trash` either. A "Removed" disclosure at the foot of the people list is the whole recovery UI. |
| Confirmation UX | Warnings **above** the button, plus an export link — never a modal | `docs/UX-PRINCIPLES.md` §7 forbids modal confirmations; `strings.admin.grantRevokeExplain` and the grant-revoke row in `routes/admin/people/[id]/+page.svelte` are the pattern this copies. |

## Architecture Overview

```
backend/
  alembic/versions/
    <new>_add_person_removed_at_journal_retired_at.py   # phase 1 — down_revision "f1d74718b35f"
  src/evertold/
    models/people.py            # phase 1 — Person.removed_at
    models/journal.py           # phase 1 — Journal.retired_at
    people/service.py           # phase 1 — remove_person, restore_person, removal_impact,
                                #           SelfRemovalError; first raiser of LastStewardError
                                # phase 2 — list_people(include_removed), help_contact,
                                #           audience_member_ids, set_audience_members
    auth/deps.py                # phase 1 — resolve_current_person refuses a removed person
    api/auth.py                 # phase 1 — login + claim refuse a removed person
    mail/prefs.py               # phase 1 — may_send returns False for a removed person
    journals/service.py         # phase 2 — list_journals excludes retired; list_journal_readers
    jobs/cadence.py             # phase 2 — skip retired journals
    jobs/digest.py              # phase 2 — skip removed recipients
    importer/people.py          # phase 2 — match_people excludes removed; docstring fix
    api/schemas.py              # phase 3 — AdminPersonOut.removed_at, PersonJournalOut.retired,
                                #           RemovalImpactOut
    api/admin.py                # phase 3 — DELETE /people/{id}, POST /people/{id}/restore,
                                #           GET /people/{id}/removal-impact, ?include_removed
    main.py                     # phase 3 — SelfRemovalError in _ERROR_MAP
  tests/
    test_remove_person.py       # phase 1
    test_remove_person_reads.py # phase 2
    test_admin_remove_person.py # phase 3
frontend/
  src/lib/strings.ts            # phase 4 — admin.remove* copy
  src/lib/api/admin.ts          # phase 4 — removePerson, restorePerson, fetchRemovalImpact
  src/lib/admin/removal.ts      # phase 4 — NEW, pure: removalWarnings, livePeople, removedPeople
  src/lib/admin/removal.test.ts # phase 4
  src/lib/admin/grants.ts       # phase 4 — grantableJournals skips removed + retired
  src/routes/admin/people/[id]/+page.svelte   # phase 4 — Remove / Restore section
  src/routes/admin/+page.svelte               # phase 4 — Removed disclosure; picker filters
  e2e/remove-people.spec.ts     # phase 4
docs/
  FUTURE-IDEAS.md               # phase 4 — strike item 9
  GLOSSARY.md                   # phase 4 — Removed, Retired
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/people/service.py::LastStewardError` | Already declared and already mapped to 409 in `main.py::_ERROR_MAP` with the copy "There has to be at least one helper." — it has no raiser yet. `remove_person` becomes its first. |
| `backend/src/evertold/people/service.py::revoke_viewer` | The precedent for "an access label is not a memory", and the docstring that explains why `EntryShare` rows are preserved. `remove_person` extends the same reasoning to `Grant` and `AudienceMember`. |
| `backend/src/evertold/auth/sessions.py::revoke_session` | Idempotent per-session revocation. `remove_person` loops it over `list_devices`. |
| `backend/src/evertold/auth/links.py::_invalidate_unused` | Burns a person's outstanding links of one purpose by stamping `used_at`. Call it for both `LinkPurpose.claim` and `LinkPurpose.invite`. |
| `backend/src/evertold/mail/prefs.py::may_send` | The single authoritative gate before every send (`mail/worker.py:42` re-checks it). One added clause stops all four mail kinds. |
| `backend/alembic/versions/b0994cfd1a72_add_person_default_surface.py` | The exact shape for a nullable-column-on-`person` migration, including the docstring that explains why NULL is the right default. |
| `frontend/src/lib/sync/mirror.ts::putJournals` | Already **replaces** the journal cache and prunes stale ids, so a retired journal leaves the Dexie mirror on the next boot with no client change. |
| `frontend/src/lib/viewer/feed.ts::feedItems` | Already drops entries whose journal is not in the cache, so a retired journal's rows leave the feed for free. |
| `frontend/src/routes/admin/people/[id]/+page.svelte` grant-revoke row | The destructive-action pattern: explanation sentence above the tap, `data-testid`, `min-h-touch`, no modal. |
| `backend/tests/factories.py` | `make_person`, `make_steward`, `make_journal`, `make_grant`, `make_entry`, `make_audience`, `share_entry`, `make_link`, `steward_client`, `login_as`. |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | remove-people-phase-01.md | Schema + removal core | `person.removed_at` / `journal.retired_at`, `remove_person` / `restore_person` / `removal_impact`, and the auth + mail chokepoints that make removal actually end access | — |
| 2 | remove-people-phase-02.md | Read-path filters | Every list that must stop naming a removed person, and retirement's effect on journal listing and cadence | Phase 1 |
| 3 | remove-people-phase-03.md | Admin API | `DELETE /admin/people/{id}`, `POST /admin/people/{id}/restore`, `GET /admin/people/{id}/removal-impact`, `?include_removed` | Phase 2 |
| 4 | remove-people-phase-04.md | Admin UI + docs | The "Remove from the family" section with its warnings and export pointer, the Removed disclosure with Restore, e2e, and the docs updates | Phase 3 |

Each phase is sized to finish in one `/implement-plan` session (≈ ≤8 steps, ≤400 new lines).

## Deferred / Out of Scope for v1

- **A purge job for removed people.** No hard delete, ever, in this feature. A family that
  truly needs a person gone forever has `just ckpt-*` and direct SQL; wiring that to a button
  is a separate, deliberate decision.
- **Un-retiring a journal on its own.** `restore_person` clears `journal.retired_at` for the
  journal that person writes; there is no standalone "retire/un-retire this journal" control.
  Cadence stays `off` after a restore — the Steward re-picks a schedule deliberately.
- **Reassigning a journal to another writer.** `Journal.journaler_person_id` never changes
  here. Two people telling one memory is `FUTURE-IDEAS.md` item 17.
- **Retirement as an access gate.** Deep-linked reads of a retired journal's entries still
  work; see the Stack Decisions table.
- **Hiding a removed person's name from history.** A `Reaction` or a `Prompt` they authored
  keeps naming them, and `export/scope.py` still puts them in `people.json`. Erasing a name
  from an entry's history would rewrite what the family already saw.

## End-to-End Verification

After all four phases:

```
just lint-api && just test-api
just lint-web && just test-web
cd frontend && npx playwright test --project=desktop-chromium --project=mobile-iphone remove-people.spec.ts
```

Then a manual pass on a seeded local instance (`just seed` / `just dev`):

1. `/admin` → add a Viewer on grandma's journal, put them in a group, then open their page and
   remove them. The section warns, names the group and journal, and the button reads plainly.
2. The people list no longer lists them; the "Removed" disclosure at the foot does.
3. Grandma's composer visibility picker no longer offers them; the group roster no longer
   shows them; editing that group's members and saving does **not** discard their membership.
4. Restore them from the Removed disclosure → the same journal and the same group are back.
5. Add a Journaler, write two entries as them, then open their admin page: the remove section
   names the entry count, links to that journal's export page, and says the journal will stop.
   Remove them → a Viewer of that journal sees it gone from their switcher and feed;
   `GET /api/journals/{id}/export` still returns a complete archive. (Export is deliberately
   *not* under `/admin` — `api/export.py` mounts one unprefixed route that a Journaler,
   Steward and Viewer all call, differing only in what `visible_entry_filter` lets in.)
6. Try to remove the only Steward → 409 with "There has to be at least one helper."; try to
   remove yourself → 409 with the self-removal copy.
