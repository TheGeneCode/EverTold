## Notes for future plans (from phase 3)
- `worker/transcriber/` is a standalone uv project (no `evertold` import); `just lint-worker test-worker` are in `check-fast`, `check-full` and `ci.yml` (pinned by `test_ci_workflow.py`) — new tiers must keep that composition.
- The worker only speaks the HTTP contract: any change to `/api/transcriber/*` shapes must update `worker/transcriber/src/evertold_transcriber/client.py` and `docs/ops/TRANSCRIPTION.md` together.
- `just test-api-ops` currently fails on the NAS-toolkit drift test (sibling-project snapshot drift; retired in the public-release privacy scrub), unrelated to this feature.

## Phase Context
Phase 4 of 7. Phases 1-2 made the upload route idempotent on a client-minted `attachment_id`
(a repeat returns the existing row, 201) and added `uploadAttachment(entryId, {attachmentId, blob,
filename, durationMs})` to `frontend/src/lib/api/attachments.ts`. This phase adds the **durable
upload queue**: a recording is written to IndexedDB *before* any network call and deleted only
after the server confirms it, so airplane mode, a dropped connection, or a closed tab never loses
a recording. No UI yet (phase 5). Strategy:
`plans/voice-capture-transcription/strategy-voice-capture-transcription.md`.
Run after `voice-capture-transcription-phase-02.md` is complete and green (phase 3 is not
required). Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan <this
file>` — it resumes from its checkpoint.

# Plan: Durable upload queue

## Context
"A local unsynced draft must never be silently lost" (CLAUDE.md). A spoken answer is a draft
until the server has it. The outbox already guarantees this for text; recordings need the same
guarantee for a `Blob`, scoped to the person who made it and drained by the same single-flight
sync cycle.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Dexie schema + version history | `frontend/src/lib/sync/db.ts` (`EvertoldDb`, latest `this.version(9)`) |
| Sync cycle | `frontend/src/lib/sync/engine.ts::run()` (`drainOutbox` → `drainPull`), `ApiError.status === 0` = offline |
| Person scoping | `frontend/src/lib/sync/session.ts::readAuth(db)` → `{ person_id }`; `outbox.ts::claim` filters by it |
| Pending-op check | `frontend/src/lib/sync/outbox.ts::pendingEntityIds` (used by engine) / `db.outbox.where('entity_id')` |
| Client ids | `frontend/src/lib/sync/ids.ts::uuidv7()` |
| Upload call | `#lib/api/attachments.ts::uploadAttachment` (phase 2) |
| Storage persistence | `frontend/src/lib/pwa/storage.ts` (`navigator.storage.persist()`) |
| Tests | `frontend/src/lib/sync/test-helpers.ts`, `fake-indexeddb` (devDependency), `engine.test.ts` patterns for mocking `#lib/sync/api.ts` |

## Approach
A new additive Dexie store `pendingUploads` keyed by the attachment id the client minted, holding
the `Blob` and its metadata. `drainUploads` runs inside the engine's existing single-flight cycle,
**after** `drainOutbox` (so the entry's own create op has reached the server first) and before
`drainPull` (so the uploaded attachment comes back in the same cycle). Cross-tab double uploads
need no claim protocol — the server is idempotent on the id. A permanent refusal (413/415/409/404)
marks the row `stuck` and **keeps the blob**; only the person can let it go (phase 5 offers "Save
a copy to this device"). Rejected: holding the recording in memory and retrying (a closed tab
loses it); the service worker's Background Fetch (no iOS support).

**Not gated on the Steward switches.** `drainUploads` never consults the feature store: a recording
already on a device uploads even if the Steward has since turned voice recording off (the server
accepts it — phase 2). Only *making new* recordings is switchable (phase 5). Add a test:
`drainUploads uploads a queued row while features.voiceRecording is false`.

## Implementation Steps
**Model profile:** 1 opus · 3 sonnet · 0 haiku

### Step 1 — Dexie store
**Model:** sonnet — additive version, house pattern
`frontend/src/lib/sync/db.ts`:
```ts
export type PendingUploadState = 'queued' | 'stuck';

/**
 * A recording the server has not confirmed yet. NOT the mirror: the substrate's "blobs never
 * in Dexie" rule is about caching server bytes; this is the outbox's sibling — the only copy
 * of something the person made — and the row is deleted the moment the server answers 201.
 */
export interface PendingUpload {
	id: string;              // the attachment id, client-minted (uuidv7); the server's idempotency key
	entry_id: string;
	person_id: string | null;
	blob: Blob;
	mime: string;            // recorder's mime, for the filename extension and local playback
	filename: string;        // e.g. `recording-2026-12-09.webm`
	duration_ms: number;
	created_at: string;      // ISO
	state: PendingUploadState;
	attempts: number;
	last_status: number | null;   // last HTTP status seen (0 = offline)
}
```
Add `pendingUploads!: Table<PendingUpload, string>;` and
`this.version(10).stores({ pendingUploads: 'id, entry_id, person_id, state, created_at' });`
with the standard "additive store, no upgrade function, earlier versions untouched" comment.
Update the class docstring's "the outbox is the one exception" sentence to name `pendingUploads` too.

### Step 2 — `sync/uploads.ts`
**Model:** opus — data-loss surface: ordering vs. the entry's create op, permanent vs. transient failure, person scoping
Create `frontend/src/lib/sync/uploads.ts`:
```ts
export const PERMANENT_STATUSES: ReadonlySet<number> = new Set([404, 409, 413, 415, 422]);

export async function queueRecording(db: EvertoldDb, input: {
	entryId: string; blob: Blob; mime: string; durationMs: number; now?: Date;
}): Promise<PendingUpload>
export async function drainUploads(db: EvertoldDb, upload?: typeof uploadAttachment): Promise<{ uploaded: number }>
export function pendingForEntry(db: EvertoldDb, entryId: string): Promise<PendingUpload[]>   // current person, oldest first
export function pendingUploadCount(db: EvertoldDb): Promise<number>
export async function releaseStuck(db: EvertoldDb, id: string): Promise<void>   // only for state==='stuck'; caller has already saved a copy
export function extensionFor(mime: string): 'webm' | 'm4a' | 'ogg' | 'wav' | 'mp3'
```
Rules (comment each):
- `queueRecording`: refuse an empty blob (`size === 0`) with an `Error` the UI turns into kind copy;
  `id = uuidv7()`, `person_id` from `readAuth(db)`, filename `recording-<YYYY-MM-DD>.<ext>`,
  `state: 'queued'`, `attempts: 0`, `last_status: null`. Single `put`. Return the row.
- `drainUploads`: read current person; rows `state === 'queued' && person_id === person`,
  ordered by `created_at`, **one at a time** (a 10 MB upload must not compete with another on a
  phone connection). For each:
  1. Skip (leave queued, no attempt counted) if the outbox still holds any op for
     `entity_id === row.entry_id` — the entry may not exist on the server yet. `drainOutbox` ran
     first in this cycle, so a skip here means that op failed transiently and the cycle will
     retry anyway.
  2. `await upload(row.entry_id, {attachmentId: row.id, blob: row.blob, filename: row.filename, durationMs: row.duration_ms})`.
  3. Success (201, new or duplicate) → `db.pendingUploads.delete(row.id)`; count.
  4. `ApiError` with status in `PERMANENT_STATUSES` → `update(row.id, {state: 'stuck', last_status, attempts+1})`, continue with the next row. Never delete.
  5. Any other `ApiError` (0 offline, 401, 429, 5xx) → `update(attempts+1, last_status)` then
     **rethrow**, so the engine backs off exactly as it does for the outbox.
  Non-`ApiError` exceptions rethrow unchanged.
- A row belonging to another person is never touched (device handoff — same rule as `outbox.claim`).

### Step 3 — Engine wiring
**Model:** sonnet — two-line wiring + chip honesty
`frontend/src/lib/sync/engine.ts`:
- `EngineOptions` gains `upload?: typeof uploadAttachment` (tests inject a fake).
- `run()`: `await drainOutbox(); await drainUploads(db, options.upload ?? uploadAttachment); await drainPull();`
  with a comment: after the outbox so the entry exists server-side; before the pull so the new
  attachment metadata lands in the mirror in the same cycle.
- The post-cycle follow-up (`if ((await pendingCount(db)) > 0) void syncNow();`) also considers
  `pendingUploadCount(db)` **only for `queued` rows** — stuck rows must not spin the engine.
- `frontend/src/lib/sync/status.ts::chipFor` (or wherever "Saved on this device" is decided — grep
  `pendingCount(` in `src/lib`) must count queued uploads as unsynced, so the chip does not say
  "Saved" while a recording is only on the phone. Keep the existing copy; just widen the count.

### Step 4 — Tests
**Model:** sonnet — tests from the table, real Dexie via fake-indexeddb
`frontend/src/lib/sync/uploads.test.ts` and additions to `frontend/src/lib/sync/engine.test.ts`.
Use a fresh named `EvertoldDb` per test (house pattern in `test-helpers.ts`). Build blobs with
`new Blob([new Uint8Array([1,2,3])], {type: 'audio/webm'})`. Note fake-indexeddb's structured
clone of `Blob` — if it round-trips as a plain object under jsdom/happy-dom, assert on
`size`/`type` and add a one-line comment; do not stub Dexie.

## Tests
| Test | Setup | Expected |
|---|---|---|
| `queueRecording stores blob before any network call` | upload fake never called | row exists, `state: 'queued'`, person stamped |
| `queueRecording refuses an empty blob` | `new Blob([])` | throws; no row |
| `drainUploads deletes the row on success` | fake upload resolves | table empty, `uploaded: 1`, fake got `attachmentId === row.id` |
| `drainUploads waits for the entry's create op` | outbox op with `entity_id = entry` | upload not called, row still queued, attempts 0 |
| `drainUploads marks 413 stuck and keeps the blob, continues` | two rows; first → 413 | first `stuck` with blob intact; second uploaded |
| `drainUploads rethrows offline and keeps the row` | fake throws `ApiError(0)` | rejects; row queued, `attempts: 1`, `last_status: 0` |
| `drainUploads ignores another person's rows` | row with other `person_id` | untouched |
| `retry after a lost 201 is harmless` | first call resolves but test simulates crash before delete (call drain twice with same row) | fake called twice with same id; one row deleted at end |
| `engine run order outbox → uploads → pull` | spies | call order asserted |
| `engine follow-up ignores stuck uploads` | one stuck row | no second `syncNow` cycle |
| `chip counts queued uploads as unsynced` | one queued row, empty outbox | chip not "saved to server" state |

## Verification
- `just check-fast`
