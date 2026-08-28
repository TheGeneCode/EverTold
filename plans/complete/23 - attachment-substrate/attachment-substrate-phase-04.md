## Notes for future plans (from phase 3)

- **Step 1 is already done.** Phase 3's own Tests table required `EntryOut` to expose live
  attachments (`test_trash_and_restore_round_trip` reads them off `GET /api/entries/{id}`), so
  phase 3 added `attachments: list[AttachmentOut] = []` to `backend/src/evertold/api/schemas/
  entries.py` — same position (after `conflict_of_entry_id`, before `created_at`), same
  docstring comment, same `= []` default, all copied verbatim from this file's Step 1 spec, so
  there is nothing left to change there. Skip re-editing that field; start phase 4 by
  confirming Step 1's two checks (no N+1 under `pull`'s `selectin` loading, Viewers get the
  same array as the Journaler) and writing whatever tests were planned to pin them, since
  those checks were never explicitly re-verified against the `pull` path in phase 3 (only
  against `GET /api/entries/{id}`, not the sync pull page).
- Phase 3's `test_schemas_package.py::test_openapi_component_schema_count_and_names_are_stable`
  pinned count is **107** (up from 103), already reflecting `AttachmentOut`/`AttachmentCaptionIn`
  wired onto both `attachments.py`'s routes and `EntryOut`. If phase 4 adds no new schema, that
  count should not need to move again.

# Plan: Attachment substrate — Phase 4: Sync + offline mirror

## Phase Context

Phase 4 of 6. Phases 1–3 built the blob store, the `attachment` table, the domain service and
the HTTP surface. A photo can be uploaded and fetched, but no client knows it exists: the sync
protocol has never heard of attachments.

This phase makes attachment metadata reach the offline mirror — nested on the entry, riding
the entry's `rev`, with no new pull arm, no tombstone list and no new Dexie store — and gives
the frontend a lazy blob URL helper plus the guards that keep blobs *out* of both IndexedDB
and the service-worker cache.

Run this after `attachment-substrate-phase-03.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `plans/attachment-substrate/strategy-attachment-substrate.md` for why the nested shape was
chosen over a fifth entity in the pull envelope.

## Context

The offline mirror is a disposable cache of *rows*, rebuildable from
`POST /api/sync/pull {cursor: 0}`. Attachment bytes are the first thing in this app that is
not a row, and they must stay out of it: a family's photo library in IndexedDB would blow past
every browser's storage budget on the exact devices (iOS home-screen PWAs) whose storage is
already evictable, and it would make the mirror expensive to rebuild — the one property that
makes "disposable" true. So metadata syncs and blobs are fetched on demand by the browser's
own image/audio loading, cached by the ordinary HTTP cache, and never touched by Dexie or the
service worker.

Almost all of the work is already done by decisions made in earlier phases:
`Entry.attachments` filters tombstones (phase 1), every attachment write calls `touch(entry)`
(phase 2), and `frontend/src/service-worker.ts` already refuses to cache anything under
`/api/*` (pre-existing). This phase's real job is to serialize the field, type it on the
client, and pin all three of those properties with tests so a later change cannot quietly
undo them.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Wire shape for an entry | `backend/src/evertold/api/schemas/entries.py::EntryOut` |
| The relationship that already filters tombstones | `backend/src/evertold/models/entry.py::Entry.attachments` (phase 1) |
| Attachment wire schema | `backend/src/evertold/api/schemas/attachments.py::AttachmentOut` (phase 3) |
| The pull path that serializes entries | `backend/src/evertold/sync/service.py::pull`, `backend/src/evertold/api/sync.py::pull` |
| Client entry type | `frontend/src/lib/api/entries.ts` |
| Mirror row + Dexie schema | `frontend/src/lib/sync/db.ts` (`MirrorEntry`, `toMirrorEntry`, `EvertoldDb`) |
| Pull application | `frontend/src/lib/sync/mirror.ts::applyPull` |
| API cache exclusion (already correct) | `frontend/src/service-worker.ts` and `frontend/src/service-worker.test.ts` |
| CSP directives | `frontend/vite.config.ts` (`csp.directives`) |
| Sync conventions guard | `backend/tests/test_sync_conventions.py` |

## Approach

One field on `EntryOut`, one new frontend module, one CSP directive, and four tests that pin
invariants. No Dexie version bump: `MirrorEntry extends Entry`, so the nested array arrives
in the mirror the moment the wire type carries it, and `bulkPut` replaces the whole row —
which is exactly what makes a removed attachment disappear from the mirror with no tombstone
stream. That is worth a comment in `db.ts` and a test, not code.

The one genuinely new client surface is `attachmentBlobUrl(id)`, which deliberately does **not**
go through `$lib/api/client.ts`'s `request()`. A blob is consumed by `<img src>` / `<audio src>`,
where the browser does the fetch itself, sends the same-origin session cookie, and gets HTTP
caching and `Range` for free. Wrapping it in `fetch` + `URL.createObjectURL` would throw all
three away and put the bytes in JS memory.

## Implementation Steps

**Model profile:** 1 opus · 4 sonnet · 1 haiku — assumes `/implement-plan` runs on Sonnet;
`opus` steps escalate to a subagent.

### Step 1 — `EntryOut` carries its attachments
**Model:** opus — this field is serialized on every entry of every `pull` page for every person, so it is where a visibility mistake or an N+1 would land; the `selectin` behaviour under `pull`'s paging is the specific thing to verify rather than assume.

Edit `backend/src/evertold/api/schemas/entries.py`.

Add the import `from evertold.api.schemas.attachments import AttachmentOut` and, on `EntryOut`,
after `conflict_of_entry_id` and before `created_at`:

```python
    # The files on this memory, metadata only — the bytes are fetched lazily from
    # `GET /api/attachments/{id}/blob` and are never mirrored (docs/ARCHITECTURE.md
    # §Attachments).
    #
    # Attachments have no pull arm of their own. `models/entry.py::Entry.attachments` filters
    # `deleted_at IS NULL`, so a removed file simply stops appearing in this array; the
    # client's `bulkPut` of the entry replaces the array wholesale, and that disappearance IS
    # the tombstone. It also means an attachment inherits the entry's withdrawal semantics
    # exactly: when `visible_entry_filter` stops matching an entry for a Viewer, `pull` sends
    # an entry tombstone and the attachments go with it, with no second rule to keep in step.
    #
    # Every attachment write calls `sync/revision.py::touch(entry)`, which is what moves the
    # entry's `rev` past a client's cursor and delivers this array. Without that touch a photo
    # would exist on the server and on nobody's phone, silently.
    attachments: list[AttachmentOut] = []
```

The default of `[]` (rather than a required field) matters: `EntryOut.model_validate` is called
on ORM rows in several places, and a hand-built `EntryOut` in a test or a future code path
must not become a required-argument error.

Checks the escalated agent must make and record in the commit/summary:

1. **No N+1 in `pull`.** `Entry.attachments` is `lazy="selectin"`, so a 200-entry page costs
   one extra query. Verify with a query-count assertion (see the Tests table) — if the pull
   path detaches or re-queries entries in a way that defeats `selectin`, fix it there, not by
   changing the relationship's loading strategy to `joined` (which would multiply the entry
   rows).
2. **Viewers get the same array as the Journaler, and that is correct.** An attachment on an
   entry a Viewer may read is a file that Viewer may read; `readable_attachment` (phase 2)
   already agrees. There is no per-attachment visibility in this design and none should be
   added — if a memory has a photo the family should not see, the *entry*'s visibility is the
   control, which is the whole point of composing one predicate.
3. `api/sync.py::pull` and `api/entries.py` both call `EntryOut.model_validate(entry)` on ORM
   rows; no serialization changes are needed in either. Confirm rather than assume.

### Step 2 — Sync conventions test
**Model:** sonnet — a focused addition to an existing guard suite.

Edit `backend/tests/test_sync_conventions.py`. Add a test asserting that
`SyncPullOut.entries[*]` carries `attachments`, and one asserting the substrate's central
claim: **there is no `attachment` entity in the sync vocabulary.** Concretely, assert
`"attachment" not in get_args(SyncEntity)` with a comment explaining that attachments ride
their entry deliberately and that adding them to `SyncEntity` means also adding a tombstone
list, a Dexie store, and an op verb — i.e. it is a design change, not an extension.

### Step 3 — Frontend types and the lazy blob URL
**Model:** sonnet — a small new module plus one type edit, both fully specified.

Create `frontend/src/lib/api/attachments.ts`:

```ts
import type { AttachmentKind } from '$lib/api/entries';

/** Mirrors `AttachmentOut` in backend/src/evertold/api/schemas/attachments.py. */
export interface Attachment {
	id: string;
	entry_id: string;
	kind: 'photo' | 'audio';
	mime: string;
	sha256: string;
	size_bytes: number;
	original_filename: string | null;
	caption: string | null;
	position: number;
	width: number | null;
	height: number | null;
	duration_ms: number | null;
	created_at: string;
	updated_at: string;
}

/**
 * Where the bytes live.
 *
 * A plain URL, deliberately not a `request()` call. It is handed straight to `<img src>` or
 * `<audio src>`, which means the browser does the fetch: the same-origin session cookie rides
 * along exactly as it does for every other API call, the response is cached by the ordinary
 * HTTP cache (the server sends `immutable`, which is honest because the URL names a row whose
 * content can never change), and `<audio>` can issue Range requests to seek. Fetching this
 * through `request()` and wrapping it in `URL.createObjectURL` would throw away all three and
 * hold a family's photograph in JS memory.
 *
 * The bytes are NEVER written to Dexie or to the service-worker cache — see
 * `$lib/sync/db.ts` and `src/service-worker.ts`. The mirror is a cache of rows.
 */
export function attachmentBlobUrl(attachmentId: string): string {
	return `/api/attachments/${encodeURIComponent(attachmentId)}/blob`;
}
```

Drop the unused `AttachmentKind` import if the inline union is used; do not export both a
union and an enum for the same thing.

Edit `frontend/src/lib/api/entries.ts`: add `attachments: Attachment[];` to the `Entry`
interface with a one-line comment pointing at `attachmentBlobUrl`, and import the type.

### Step 4 — Document the mirror's position; add no Dexie version
**Model:** sonnet — comments and one test-visible invariant; the temptation to add a store is exactly what this step exists to refuse.

Edit `frontend/src/lib/sync/db.ts`. In the `MirrorEntry` doc comment, add:

```
 * `attachments` arrives nested inside the wire `Entry` and is mirrored as-is — metadata only,
 * a handful of strings and numbers per file. The BYTES are never stored here: a family's
 * photo library in IndexedDB would blow past the storage budget on exactly the devices whose
 * storage is evictable, and it would make a full re-pull expensive, which is the property
 * that makes this mirror disposable in the first place. Blobs are fetched on demand from
 * `$lib/api/attachments.ts::attachmentBlobUrl` and cached by the browser's HTTP cache.
 *
 * No Dexie version bump was needed for this and none should be added: `MirrorEntry extends
 * Entry`, so the nested array simply travels, and `applyPull`'s `bulkPut` replaces the whole
 * row — which is what makes a removed attachment vanish from the mirror with no tombstone
 * stream of its own.
```

Do **not** add an `attachments` store, an index on the nested array (IndexedDB cannot index
into it usefully here), or a version(8). Add nothing to `mirror.ts` either — `applyPull`
already handles this correctly by doing nothing special.

### Step 5 — CSP `media-src`
**Model:** sonnet — one directive, but getting it wrong means audio silently fails to play in production only.

Edit `frontend/vite.config.ts`. The `csp.directives` block currently sets `img-src` to
`['self', 'data:', 'blob:']`, which already covers `/api/attachments/…/blob` (it is same-origin
`self`). There is **no** `media-src`, so `<audio>` falls back to `default-src: ['self']` —
which happens to work, but only by inheritance, and any future widening of `default-src` would
silently change it. Add an explicit directive beside `img-src`:

```ts
					// Attachment audio is served same-origin from /api/attachments/…/blob. Stated
					// explicitly rather than inherited from default-src, so a later change to
					// default-src cannot quietly widen or break media playback.
					'media-src': ['self'],
```

Do not add `blob:` to `media-src`: nothing creates object URLs for audio in this design, and
listing a scheme nothing uses is how a policy rots into decoration.

### Step 6 — Tests
**Model:** haiku — vitest and pytest bodies transcribed from the table below; the existing suites and `npm run check` are the verifier.

Backend: extend `backend/tests/test_sync_pull.py` (or the existing pull suite, whatever it is
named) and `backend/tests/test_api_attachments.py`.

Frontend: extend `frontend/src/lib/sync/mirror.test.ts` (idb project) and
`frontend/src/service-worker.test.ts` (server project).

## Tests

| Test | Setup | Expected |
|---|---|---|
| `test_pull_entry_carries_attachments` | Journaler, entry with two attachments | `POST /api/sync/pull {cursor: 0}` → the entry's `attachments` has both, ordered by `position` |
| `test_pull_omits_trashed_attachment` | Trash one of the two | Next pull's entry has one attachment; there is no `attachment_tombstones` key in the response |
| `test_attachment_write_moves_entry_rev_past_cursor` | Pull to get `new_cursor`; add an attachment; pull again from that cursor | Second page contains the entry, with the new attachment |
| `test_trashing_attachment_moves_entry_rev` | Same, but trash instead of add | Second page contains the entry, with the attachment gone from the array |
| `test_viewer_pull_sees_attachments_on_visible_entry` | `custom` entry shared with a Viewer, one attachment | Viewer's pull carries it |
| `test_viewer_pull_loses_attachments_when_entry_withdrawn` | Revoke the grant, pull again | Entry arrives as a tombstone; nothing attachment-shaped is left behind |
| `test_pull_attachments_do_not_cause_n_plus_one` | 50 entries, one attachment each; count queries around `pull` with a SQLAlchemy event listener | Query count is within a small constant of the no-attachment baseline (the `selectin` load is one extra query, not 50) |
| `test_sync_entity_has_no_attachment_member` | `get_args(SyncEntity)` | `"attachment"` is absent |
| `applyPull mirrors nested attachments` (vitest, idb) | `applyPull` a page whose entry has two attachments | `db.entries.get(id)` returns a row whose `attachments` has both |
| `applyPull replaces the attachment array wholesale` (vitest, idb) | Apply a page with two, then a later page for the same entry with one | Mirror row ends with exactly one — no merge, no leftover |
| `mirror stores no blobs` (vitest, idb) | After `applyPull`, enumerate `db.tables` | No table name mentions blobs or attachments; the entry row holds only JSON-serialisable metadata |
| `service worker does not cache attachment blobs` (vitest, server) | Exercise the existing path-matching helper with `/api/attachments/x/blob` | Classified as an API path and therefore network-only — the same assertion style the existing service-worker test uses for `/api/*` |
| `attachmentBlobUrl encodes the id` (vitest, server) | `attachmentBlobUrl('a/b')` | `'/api/attachments/a%2Fb/blob'` |

## Verification

```powershell
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
cd frontend; npm run lint
cd frontend; npm run check
cd frontend; npm run test
```

Manual smoke test: upload a photo to an entry (phase 3's curl), then in the browser devtools
run `await (await import('/src/lib/sync/db.ts')).db.entries.get('<entry_id>')` and confirm the
row carries `attachments` with metadata only; check the Application → Cache Storage panel and
confirm no `evertold-*` cache entry names `/api/attachments/`.
