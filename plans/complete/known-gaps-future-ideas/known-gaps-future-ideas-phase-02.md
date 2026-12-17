## Notes for future plans (from phase 1)
- **Protocol addition not in the original design:** the server's `pull` response also carries
  `resync_rev: int` (the person's marker, 0 if `resync_ok` was false) and the request accepts
  `resync_seen: int = 0`. The client MUST store the last `resync_rev` it received (also from the
  `resync: true` page) and send it back as `resync_seen` on every later pull. Reason: pages of a
  restart-from-0 sweep end below the marker, so without the echo page 2 would resync again
  forever. So `syncPull` sends `{ cursor, limit, resync_ok: true, resync_seen }`, and the tests
  that assert the request body must include `resync_seen`.

## Phase Context
Phase 2 of 2. Phase 1 gave the server `person.resync_rev` and the `pull` fields
`resync_ok` (request), plus `journal_ids` and `resync` (response). The server enters
resync mode only for a client that sends `resync_ok: true`. This phase makes the client
opt in, restart its pull from cursor 0 on a resync, and prune mirror rows from journals
that left `journal_ids`. It also updates the docs. Design rationale:
`plans/known-gaps-future-ideas/strategy-known-gaps-future-ideas.md`.
Run after `known-gaps-future-ideas-phase-01.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` and it
resumes from its checkpoint.

# Plan: Client — honour resync, prune unreachable journals, close the doc gaps

## Context
After phase 1 the server can tell a client "your mirror predates a change to what you may
read". The client must act on it, or nothing changes for the user. It must also forget a
journal whose grant was revoked: the server can no longer tombstone rows from that journal
without leaking ids from a journal the person has no relationship with.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Pull wire type + apply | `frontend/src/lib/sync/mirror.ts`: `PullResponse` (line 24), `readCursor` (37), `applyPull` (65-99, one Dexie `rw` transaction over entries/prompts/facts/reactions/deferredPulls/outbox/meta) |
| Pull loop | `frontend/src/lib/sync/engine.ts::drainPull` (~line 201) |
| Pull request | `frontend/src/lib/sync/api.ts::syncPull` (line 27) |
| Meta keys | `frontend/src/lib/sync/db.ts`: `CURSOR_KEY` (line 138); `frontend/src/lib/sync/session.ts`: private `AUTH_KEY = 'auth'` (line 5), `CachedAuth.person_id` |
| Dexie indexes | `entries.journal_id`, `prompts.journal_id`, `prompts.author_person_id`, `reactions.entry_id` (all single-column, present since db.ts versions 1/2/4/6) |
| Pending-op guard | `import { pendingEntityIds } from '#lib/sync/outbox.ts'` |
| Test fixtures | `frontend/src/lib/sync/mirror/helpers.ts`: `withFreshDb`, `page(overrides)`; `frontend/src/lib/sync/test-helpers.ts` row builders; `engine.test.ts` mocks `#lib/sync/api.ts` (`vi.mocked(syncPull)`) |

## Approach
A new module, `sync/reach.ts`, holds the two new mirror operations: `resetCursor` and
`pruneUnreachable`. `mirror.ts` (already ~700 lines) only calls them. Pruning runs inside
`applyPull`'s existing transaction, so a prune and its cursor advance commit together. It
only does work when `journal_ids` differs from the set stored last time, so the usual pull
costs one meta read. `AUTH_KEY` moves to `db.ts`, because `reach.ts` needs the cached
person id. Importing it from `session.ts` would create a cycle
(`session.ts → mirror.ts → reach.ts → session.ts`). The engine restarts the drain at most
once per run, so a misbehaving server cannot make it spin.

## Implementation Steps
**Model profile:** 1 opus · 3 sonnet · 0 haiku

### Step 1 — Wire types and meta keys
**Model:** sonnet — mechanical.
- `frontend/src/lib/sync/db.ts`: next to `CURSOR_KEY`, add
  `export const AUTH_KEY = 'auth';` and
  `export const REACHABLE_JOURNALS_KEY = 'reachable_journals';` (the sorted `string[]` last
  pruned against).
- `frontend/src/lib/sync/session.ts`: delete the local `const AUTH_KEY`, import it from
  `#lib/sync/db.ts`.
- `frontend/src/lib/sync/mirror.ts::PullResponse`: add optional
  `journal_ids?: string[];` (doc comment: every journal the caller can reach at pull time;
  absent only in hand-built test pages, never from the server) and `resync?: boolean;`.
  Optional so the many existing `page()` fixtures stay valid.
- `frontend/src/lib/sync/api.ts::syncPull`: body becomes `{ cursor, limit, resync_ok: true }`.
  Comment: this client can restart from cursor 0, see `engine.ts::drainPull`.

### Step 2 — `reach.ts`, `applyPull` hook, engine resync
**Model:** opus — mirror-deletion safety ("a local unsynced draft must never be silently lost") and transaction scoping.

Create `c:\Users\localuser\dev\evertold\frontend\src\lib\sync\reach.ts`:
```ts
import { AUTH_KEY, CURSOR_KEY, REACHABLE_JOURNALS_KEY, type EvertoldDb } from '#lib/sync/db.ts';
import { pendingEntityIds } from '#lib/sync/outbox.ts';
```
(adjust to how `db.ts` exports the `EvertoldDb` type.)
- `export async function resetCursor(db: EvertoldDb): Promise<void>`: `db.meta.put({ key: CURSOR_KEY, value: 0 })`.
  Doc: the only sanctioned way to move the cursor *backwards*. `applyPull` refuses a page
  behind the stored cursor, so a server-requested restart has to clear it first.
- `export async function pruneUnreachable(db: EvertoldDb, journalIds: readonly string[]): Promise<void>`.
  **Must be called inside a transaction that includes entries, prompts, reactions, outbox
  and meta** (it does not open its own). Algorithm:
  1. `const wanted = [...new Set(journalIds)].sort()`. Read `REACHABLE_JOURNALS_KEY`. If
     the stored value is an array equal to `wanted` element-wise, return.
  2. Entry candidates: if `wanted.length === 0`, use `db.entries.toCollection().primaryKeys()`,
     otherwise `db.entries.where('journal_id').noneOf(wanted).primaryKeys()`. The explicit
     empty branch matters because a `noneOf([])` regression would silently prune nothing. Cast
     keys to `string[]`.
  3. `pending = await pendingEntityIds(db, candidates)`. `entryIds = candidates.filter(id => !pending.has(id))`.
     `await db.entries.bulkDelete(entryIds)`.
  4. Reactions on those entries: `db.reactions.where('entry_id').anyOf(entryIds).primaryKeys()`
     (skip when `entryIds` is empty), minus `pendingEntityIds`, then `bulkDelete`.
  5. Prompts: read `const me = (await db.meta.get(AUTH_KEY))?.value?.person_id` (narrow the
     type safely, since meta values are untyped). If `me` is not a string, **skip prompts**:
     without an identity the client cannot tell its own asks apart, and the server keeps
     sending those via the author arm. Otherwise, collect prompts in journals not in
     `wanted` (same empty/`noneOf` split on the `journal_id` index) with
     `author_person_id !== me`, remove pending ids, `bulkDelete`.
  6. `await db.meta.put({ key: REACHABLE_JOURNALS_KEY, value: wanted })`.
  Facts are untouched: they are Journaler-only, and a Journaler's own journal is always
  reachable. Module doc comment: why this exists, i.e. `revoke_viewer` removes the journal
  from `_reachable_journal_ids`, so the server's sweep can never tombstone its rows (see
  `backend/src/evertold/sync/reach.py`), and why pending rows survive (CLAUDE.md:
  a local unsynced draft must never be silently lost; their push will be refused with
  the usual kind copy).
- `frontend/src/lib/sync/mirror.ts::applyPull`: after the four `applyEntityPage` calls and
  **before** the cursor `put`, add
  `if (page.journal_ids !== undefined) await pruneUnreachable(db, page.journal_ids);`.
  The transaction's table list already covers what it needs. Leave a short comment that the
  stale-page early return also skips the prune, which is intended: a stale page's
  `journal_ids` are stale too.
- `frontend/src/lib/sync/engine.ts::drainPull` becomes:
  ```ts
  async function drainPull(): Promise<void> {
  	// One restart per drain: a server that kept answering `resync` must not spin this loop.
  	let restarted = false;
  	for (;;) {
  		const page = await syncPull(await readCursor(db));
  		if (page.resync === true) {
  			if (restarted) return;
  			restarted = true;
  			// What this person may read changed without any row moving (a group edit, a new
  			// grant). Restart from 0: the server re-sends what they can now read and
  			// tombstones what they no longer may. Parked rows in deferredPulls stay valid.
  			await resetCursor(db);
  			continue;
  		}
  		await applyPull(db, page);
  		if (!page.has_more) return;
  	}
  }
  ```
  Import `resetCursor` from `#lib/sync/reach.ts`.

### Step 3 — Vitest
**Model:** sonnet — from the Tests table with named fixtures.
New `frontend/src/lib/sync/reach.test.ts` (`withFreshDb`, row builders from
`#lib/sync/test-helpers.ts`, `page()` from `#lib/sync/mirror/helpers.ts`). Add the
engine cases to `frontend/src/lib/sync/engine.test.ts` next to its existing pull cases,
using its `pull` mock.

### Step 4 — Docs
**Model:** sonnet — prose that must match the shipped behaviour.
- `docs/ARCHITECTURE.md`, `## Sync protocol` (line ~254): add a short "Reach changes"
  subsection with three points. (1) Grant/group/default changes mark `person.resync_rev`
  and an opted-in client (`resync_ok`) restarts from cursor 0. (2) Every pull carries
  `journal_ids`, and the client prunes rows from journals that left it, except rows with
  pending ops and the person's own asks. (3) Why entries are not re-stamped: an unreachable
  journal plus `base_rev` conflict copies. Also add the revoked-device rename refusal
  wherever ARCHITECTURE describes device administration, if it does (grep `rename`).
- `docs/FUTURE-IDEAS.md`: delete the sections "Known gap: audience-level changes don't
  re-stamp the entries they affect" and "Known gap: renaming an already-revoked device is
  currently allowed" (both now shipped). Do not touch item numbers.
  If the "Ticketed from the elder-UX audit" or any other section cites them, re-point it
  to `plans/complete/<n> - known-gaps-future-ideas/` (check `ls plans/complete` for the
  next `<n>` at archive time). Otherwise, nothing else changes.

## Tests
| Test name | Setup | Expected |
|---|---|---|
| `prunes entries, their reactions and others' prompts from a journal that left journal_ids` | mirror: entry E1 in J1, E2 in J2; reaction on E2; prompt P2 in J2 by someone else; cached auth `person_id: me`; stored reachable `[J1,J2]`; apply `page({ journal_ids: ['J1'], new_cursor: 5 })` | E2, its reaction, P2 gone; E1 kept; meta `reachable_journals == ['J1']`; cursor 5 |
| `keeps my own asks in an unreachable journal` | prompt in J2 with `author_person_id: me` | prompt kept |
| `never prunes a row with a pending outbox op` | E2 in J2 with an outbox op on its id | E2 kept, other J2 rows pruned |
| `skips prompt pruning when no identity is cached` | no `auth` meta row | J2 prompts kept, J2 entries still pruned |
| `empty journal_ids prunes every entry` | two journals, `journal_ids: []` | all non-pending entries gone |
| `unchanged journal_ids does no work` | stored `['J1']`, page `['J1']`, spy `db.entries.where` | not called |
| `page without journal_ids prunes nothing` | `page({})` | mirror unchanged |
| `stale page neither applies nor prunes` | stored cursor 10, page `new_cursor: 3, journal_ids: []` | rows intact |
| engine: `resync resets the cursor and re-pulls from 0` | stored cursor 40; `pull` mock returns `{resync: true, new_cursor: 0, has_more: false}` then a normal page | second `syncPull` called with cursor 0; normal page applied |
| engine: `a second resync in one drain stops` | mock returns resync twice | exactly two `syncPull` calls, no throw |
| `syncPull sends resync_ok` (in the api test that already covers `syncPull`, if any; else `reach.test.ts` with a fetch stub) | call `syncPull(7)` | body `{ cursor: 7, limit: 200, resync_ok: true }` |

## Verification
- `just check-fast` (frontend ESLint at 0 warnings + Vitest; backend tier included).
- Narrow loop while building: `cd frontend && npx vitest run src/lib/sync/reach.test.ts src/lib/sync/engine.test.ts src/lib/sync/mirror`.
- Smoke (dev stack: `just dev-api` + `just dev-web`, optionally `just demo-seed`): follow the manual
  scenario in the strategy's End-to-End Verification. Remove a Viewer from the default
  group, and their standing memories leave the feed and IndexedDB after one sync. Add them
  back, and the memories return. Revoke the grant, and no row from that journal remains in
  IndexedDB `entries`, while their own questions stay in `prompts`.
