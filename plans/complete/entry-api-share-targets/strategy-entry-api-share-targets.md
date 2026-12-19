# Strategy: Entry API exposes an entry's current share targets
**Verify:** `just check-fast`
**Queue:** fit

## Overview
The writer's "Choose who can see this" picker (`frontend/src/lib/components/VisibilityOverride.svelte`)
opens with nothing ticked on a `custom` entry, because `EntryOut` carries only `visibility`. And
`set_visibility` replaces the whole list. So a writer who reopens the picker to add one person
silently drops everyone already on it. End state: the server returns the entry's `audience_ids` /
`person_ids` **to the journal's writer only**, through both the REST entry routes and sync
pull/push. The offline mirror carries those lists, and the picker pre-ticks from them. It is phased
because the change crosses both stacks and the wire + mirror shape. Phase 1 is additive and safe to
ship alone: the current client ignores unknown keys.

## Stack Decisions
| Concern | Choice | Why |
|---|---|---|
| Who sees share targets | Only callers for whom `entry.journal_id in journals_written_by(session, person_id)`; everyone else gets `null` | `EntryOut` is also sent to every Viewer via sync pull. A Viewer must never learn who else a memory is shared with. Same shape as `PromptOut.for_reader(..., sees_facts=...)` |
| Loading the targets | Explicit batch query (`journals/service.py::share_targets_for`) at serialization time, **not** an ORM relationship on `Entry` | `db.py` builds sessions with `expire_on_commit=False`. A `selectin` relationship loaded by `_require_writable_entry` would still hold the *old* share rows after `set_visibility`'s Core `DELETE` + `add_all` + commit, so the PUT response would echo stale targets. A query issued after commit cannot go stale, and Viewer pages cost no extra query |
| Default for undisclosed | `None` (both fields), not `[]` | Fails closed: every `EntryOut.model_validate(entry)` that skips the helper discloses nothing. And `null` ("not yours to know") stays distinct from `[]` ("shared with nobody") |
| Share rows naming a person whose grant was revoked | **Preserved**: `set_visibility` accepts an ungranted person id only if that exact share row already exists on the entry | `people/service.py::revoke_viewer` keeps these rows on purpose ("a later re-grant is expected to restore" the elder's choice). Once the picker pre-ticks them, the old validation would turn every re-save into a 400. Decided with the user during planning |
| Existing mirror rows lacking the fields | One-time Dexie `version(11)` upgrade resets the sync cursor to 0 | Rows already in the mirror only gain the new fields when their `rev` moves. A restart-from-0 pull is the existing, tested resync path (`engine.ts::drainPull`), and `applyPull` parks rows that have pending outbox ops in `deferredPulls`, so no unsynced draft is touched |
| Offline narrowed answer (private question) | `sync/entries.ts::createEntry` writes the predicted `person_ids` onto the optimistic mirror row | This replaces the picker's `initialSharePersonId` prop. `answerAudience.ts`'s `sharePersonId` is **kept**, because it now feeds the mirror row. FUTURE-IDEAS #22 suggested deleting it, but that would regress offline pre-ticking until the first sync |

## Architecture Overview
```
backend/src/evertold/
  journals/service.py          + ShareTargets, share_targets_for(); set_visibility inert-share carve-out
  api/schemas/entries.py       EntryOut += audience_ids/person_ids (None default); EntryOut.for_reader(); EntryPageOut.from_page(page, items)
  api/entry_out.py             NEW: entries_out(), entry_out() (writer-scoped serialization helper)
  api/entries.py               every route serializes via api/entry_out.py
  api/sync.py                  pull + push serialize entries via api/entry_out.py
backend/tests/test_entry_share_targets.py   NEW
frontend/src/lib/
  api/entries.ts               Entry += audience_ids?/person_ids?: string[] | null
  sync/entries.ts              setVisibility/createEntry keep mirror targets in step
  sync/db.ts                   version(11) cursor-reset upgrade
  journaler/visibilityChoice.ts + initialSelection()
  journaler/answerAudience.ts  sharePersonId doc updated (now feeds createEntry)
  components/VisibilityOverride.svelte  seed from entry; drop initialSharePersonId
  components/SaveBar.svelte    drop initialSharePersonId prop
  components/EntryEditor.svelte pass sharePersonId to createEntry instead of SaveBar
docs/ARCHITECTURE.md           §Visibility resolution: share targets are writer-only
```

## Infrastructure to Reuse
| Source | What to reuse |
|---|---|
| `backend/src/evertold/api/schemas/prompts.py::PromptOut.for_reader` | Pattern for caller-scoped serialization |
| `backend/src/evertold/journals/visibility.py::journals_written_by` | "Does this caller write this journal" set |
| `backend/src/evertold/journals/service.py::set_visibility` / `_validate_share_targets` | Existing share write path and validation (sync push reuses it) |
| `backend/tests/factories.py` | `make_person`, `make_journal`, `make_grant`, `make_audience`, `make_prompt`, `login_as` |
| `frontend/src/lib/sync/reach.ts::resetCursor` semantics / `engine.ts::drainPull` | Restart-from-0 resync path |
| `frontend/src/lib/sync/db.ts` `version(5)` upgrade + `db.test.ts` "version(5) upgrade" test | Dexie upgrade pattern and its test harness |

## Phase Breakdown
| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `plans/entry-api-share-targets/entry-api-share-targets-phase-01.md` | Backend: writer-scoped share targets | `EntryOut.audience_ids/person_ids` on every entry route and sync pull/push, only for the writer; inert-share carve-out; docs | — |
| 2 | `plans/entry-api-share-targets/entry-api-share-targets-phase-02.md` | Frontend: mirror + picker pre-tick | Mirror carries targets; one-time backfill; picker opens pre-ticked; `initialSharePersonId` plumbing removed | Phase 1 |

## Deferred / Out of Scope for v1
- **Showing inert (revoked) people in the picker.** They stay in the selection but get no checkbox,
  because `listJournalReaders` does not return them. Known edge: if the writer unticks every
  *visible* target while an inert one remains, the entry stays `custom`, shared only with someone who
  cannot read it. Effective access then equals `private`, but the badge reads "chosen people" rather
  than private. A labelled "no longer has access" row would fix it and needs a name lookup.
- Stale share rows on non-`custom` entries (possible only via import): the server reports what the
  table holds, and the picker ignores the lists unless `visibility === 'custom'`.
- Removing item 22 from `docs/FUTURE-IDEAS.md`: that file is private/gitignored. Delete the item by
  hand after phase 2 lands.

## End-to-End Verification
1. `just check-fast` after each phase (the queue gate).
2. After phase 2: `just check-e2e-smoke e2e/journaler-publish.spec.ts` (covers the picker's custom
   path, `visibility-choose` / `visibility-option-custom`).
3. Manual smoke (human, optional): as a Journaler, share a published entry with one audience + one
   person, then close and reopen "Choose who can see this". Both stay ticked. Tick one more person,
   then sign in as the first person: the entry is still readable. As a Viewer, open devtools →
   Network → `/api/sync/pull`: every entry has `"audience_ids": null, "person_ids": null`.
