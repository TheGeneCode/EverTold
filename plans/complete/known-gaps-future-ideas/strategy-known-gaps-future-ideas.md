# Strategy: Close the two "Known gap" items in docs/FUTURE-IDEAS.md
**Verify:** `just check-fast`

## Overview
`docs/FUTURE-IDEAS.md` carries two unnumbered "Known gap" sections:

1. **Audience-level changes don't reach the affected clients.** Changes to `Grant`,
   `AudienceMember`, a deleted `Audience` or a journal's default audience change who may read
   an entry, but they never touch the `Entry` row. `pull` pages strictly by `rev`, so a
   client's mirror is never told. The doc proposed re-stamping every affected entry, and
   exploration showed that fix is **wrong on two counts**:
   - **A revoked grant cannot be fixed by re-stamping at all.** `revoke_viewer` deletes the
     `Grant`, so `sync/service.py::_reachable_journal_ids` drops the journal and the pull sweep
     never fetches *any* row from it again. A re-stamped entry would still never reach the
     revoked person as a tombstone. Today the client feed hides those rows only because
     `viewer/feed.ts::feedFilter` drops entries whose journal left the cache, but the bodies
     stay in IndexedDB.
   - **A re-stamp makes spurious conflict copies.** `sync/service.py::_apply_one` rule:
     `op.base_rev is not None and entry.rev != op.base_rev` creates a conflict copy. A Steward
     editing a group while an elder has an offline edit queued would split that memory in two.
   - It is also the rev-storm the doc warned about: every client (Journaler included)
     re-downloads every affected entry, for a change that concerns one person.
2. **A revoked device can still be renamed through the API.** The doc is partly stale: the
   admin page (`frontend/src/routes/admin/people/[id]/+page.svelte`, lines ~744-766) already
   lists revoked devices in a read-only "previous" list with no rename control. So the
   product decision is effectively made ("freeze"), and only `PATCH
   /api/admin/devices/{id}` still allows it. This fix brings the API in line with the UI.

**Chosen design: per-person resync plus a reachable-journal prune.** A change to who can
read what marks only the affected people with `person.resync_rev = next_rev()`. When an
opted-in client pulls with `0 < cursor < resync_rev`, the server answers `resync: true`
and an empty page. The client resets its cursor to 0 and re-pulls. A sweep from 0 already
sends every row the person can now see and tombstones every published row they no longer
can, because that is how `pull` partitions. No entry's `rev` moves, so no conflict copies
and no storm: only the affected person re-downloads. For a full grant revocation, every
pull page now also carries `journal_ids`, the person's reachable journals. The client
prunes mirror rows in journals that dropped out of that set, but never a row with a
pending outbox op.

Phased because there are two layers and a persisted schema change. The backend ships first
and is safe on its own: it enters resync mode only when the request says `resync_ok:
true`, so a cached old PWA, which can survive for a long time (`lib/pwa/update.ts`
activates updates only when the page is hidden and the outbox is empty), never sees a
resync page it would drop as stale and loop on.

## Stack Decisions
| Concern | Choice | Why |
|---|---|---|
| Propagating reach changes | Per-person `resync_rev` + client cursor reset | Re-stamping entries cannot reach a revoked person (journal unreachable), creates conflict copies via `base_rev`, and storms every client |
| Revoked grant | `journal_ids` on every pull page; client prunes | The server cannot tombstone rows in a journal the person no longer reaches without leaking ids from that journal (`_reachable_journal_ids` docstring) |
| Back-compat | `SyncPullIn.resync_ok: bool = False` opt-in | An old client drops a `new_cursor: 0` page as stale (`mirror.ts::applyPull` guard) and would never advance |
| Repeat-resync guard | On a final page (`has_more` false) with `resync_ok`, `new_cursor = max(new_cursor, resync_rev)` | `resync_rev` belongs to no row, so without the floor a client paging up from 0 would end below it and resync forever |
| Revoked-device rename | Refuse with 409 (`DeviceRevokedError`) | The UI already freezes it, so the API should not allow what the UI hides |

## Architecture Overview
```
backend/
  alembic/versions/<new>_add_person_resync_rev.py      NEW  person.resync_rev BIGINT NOT NULL DEFAULT 0
  src/evertold/models/people.py                        Person.resync_rev
  src/evertold/sync/reach.py                           NEW  reachable_journals_select, reachable_journal_ids,
                                                            mark_reach_changed, audience_reaches_entries, resync_rev_of
  src/evertold/sync/service.py                         pull(resync_ok=...), PullPage.journal_ids/.resync
  src/evertold/api/schemas/sync.py                     SyncPullIn.resync_ok, SyncPullOut.journal_ids/.resync
  src/evertold/api/sync.py                             pass-through
  src/evertold/people/service.py                       mark_reach_changed at 5 call sites; DeviceRevokedError
  src/evertold/main.py                                 409 mapping
  tests/test_sync_reach.py                             NEW
  tests/test_admin_api.py                              +revoked-rename test
frontend/src/lib/sync/
  db.ts                                                export AUTH_KEY, REACHABLE_JOURNALS_KEY
  session.ts                                           import AUTH_KEY from db.ts
  reach.ts                                             NEW  resetCursor, pruneUnreachable
  reach.test.ts                                        NEW
  mirror.ts                                            PullResponse fields; applyPull calls pruneUnreachable
  api.ts                                               syncPull sends resync_ok: true
  engine.ts                                            drainPull handles resync (once per drain)
  engine.test.ts                                       +resync cases
docs/ARCHITECTURE.md, docs/FUTURE-IDEAS.md
```

## Infrastructure to Reuse
| Source | What to reuse |
|---|---|
| `backend/src/evertold/sync/revision.py::next_rev` | Draw the resync marker from the one global counter |
| `backend/src/evertold/sync/service.py::_reachable_journal_ids` | Its select moves to `sync/reach.py`, and the original becomes a one-line wrapper (no duplicate) |
| `backend/src/evertold/people/service.py::audience_shared_entry_count` | Decide whether deleting a group changes anyone's reach |
| `frontend/src/lib/sync/outbox.ts::pendingEntityIds` | Never prune a row with an unacked local op |
| `frontend/src/lib/sync/mirror/helpers.ts::page`, `withFreshDb` | Vitest fixtures for pull pages and a fresh Dexie |
| `backend/tests/factories.py` | `make_person`, `make_journal`, `make_grant`, `make_audience`, `make_entry`, `login_as` |

## Phase Breakdown
| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `known-gaps-future-ideas-phase-01.md` | Server: resync marker, reachable journals, revoked-device guard | Migration, `sync/reach.py`, `pull` protocol fields, mark call sites, 409 on revoked rename, backend tests | — |
| 2 | `known-gaps-future-ideas-phase-02.md` | Client: resync + prune, docs | Opt-in `resync_ok`, cursor reset, journal prune, Vitest, ARCHITECTURE + FUTURE-IDEAS updates | Phase 1 |

## Deferred / Out of Scope for v1
- **`set_visibility`'s own `touch` still bumps `rev`**, so a Journaler changing visibility on
  one device while editing offline on another still conflict-copies. That predates this work
  and is scoped to the Journaler's own action. Moving `set_visibility` onto the resync
  mechanism would need per-entry, not per-person, reach, so it is left as is.
- **Photo/attachment blob cache pruning** on a revoked grant: the prune drops mirror rows,
  not cached blobs.
- **`remove_person`** needs no mark: it revokes every device session, and `restore_person`
  (which does mark) makes each device claim afresh.

## End-to-End Verification
- `just check-fast` after each phase (lint at 0 warnings + backend/frontend unit tests).
- Manual (dev stack, after phase 2): sign in as a Viewer in one browser profile and pull
  the feed. As the Steward, remove that Viewer from the journal's default group. Reload
  the Viewer: the standing memories are gone from the feed and from DevTools → IndexedDB →
  `entries`. Add them back: the memories return without a manual refresh of anything else.
  Then revoke the Viewer's grant entirely. On the Viewer's next sync, IndexedDB `entries`
  holds no row from that journal, while `prompts` still holds the questions they asked.
- Manual: `curl -X PATCH` a revoked device's label as a Steward → 409 with the plain-English detail.
