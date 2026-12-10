## Phase Context
Phase 1 of 5. The attachment substrate and voice capture are complete: the server stores, serves
and syncs any allowlisted photo, and `frontend/src/lib/sync/uploads.ts` durably queues recordings.
This phase makes the upload path photo-ready: the server accepts and stores `width`/`height`, the
client API gains `setCaption` and `restoreAttachment`, and the queue gains `queuePhoto`. No UI.
Strategy: `plans/photos-on-entries/strategy-photos-on-entries.md`.
Independent of phase 2 (either may run first). Sized for one `/implement-plan` session; if
interrupted, re-run `/implement-plan <this file>`, which resumes from its checkpoint.

# Plan: Photos on entries — upload plumbing

## Context
A photo upload today stores no dimensions, so a photo would make the page jump as it loads. The
queue only knows how to enqueue a *recording* (duration required, `.webm`/`.m4a` names). This phase
makes the existing pipeline carry photos end to end, so phase 3's picker has something to call.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Upload pipeline (writability → idempotency → cap → sniff → blob → `touch`) | `backend/src/evertold/attachments/service.py::add_attachment` (lines ~159-254) |
| Upload route + form fields | `backend/src/evertold/api/attachments.py::upload_attachment` (lines ~66-100) |
| `width`/`height` columns (already exist, nullable `Integer`) | `backend/src/evertold/models/attachment.py` lines 73-74 |
| `AttachmentKind.photo` | `from evertold.models.attachment import AttachmentKind` |
| Caption/restore routes (already exist) | `PUT /api/attachments/{id}/caption` body `{caption}`; `POST /api/attachments/{id}/restore` |
| Client request helpers | `import { request, requestForm } from '#lib/api/client.ts'` |
| Queue row type | `frontend/src/lib/sync/db.ts::PendingUpload` (line ~147) |
| Queue logic | `frontend/src/lib/sync/uploads.ts::queueRecording`, `drainUploads`, `extensionFor` |
| Existing tests to extend | `backend/tests/test_attachment_service.py` (`_JPEG`, `_published_entry`), `backend/tests/test_api_attachments.py` (`JPEG_1KiB`, `_family`, `_upload_jpeg`), `frontend/src/lib/sync/uploads.test.ts`, `frontend/src/lib/api/attachments.test.ts` |

## Approach
Add two keyword parameters to `add_attachment`, routed through a pure `photo_dimensions()` so the
boundary cells live on a pure function, as the repo's test-layering rule requires. Dimensions are
stored only for `kind = photo`, only as a valid pair, and are never trusted for anything but
layout. On the client, `queueRecording`'s body becomes a private `enqueueUpload`, which both
`queueRecording` and the new `queuePhoto` call: zero duplication, and the transaction and
`readAuth` reasoning stay in one place. `duration_ms` becomes nullable on the queue row and
optional on the wire. Rejected: a separate photo queue/store, which would duplicate the
stuck/release semantics the voice feature already got right.

## Implementation Steps
**Model profile:** 0 opus · 5 sonnet · 0 haiku

### Step 1 — Server: dimensions in the domain service
**Model:** sonnet — small, test-backed change to an existing function.
`C:\Users\localuser\dev\evertold\backend\src\evertold\attachments\service.py`
- Next to `MAX_ATTACHMENTS_PER_ENTRY = 24` (line ~41) add:
  ```python
  # Longest image edge, in pixels, that is stored as display metadata. Far above anything this
  # app's own client sends (photos/prepare.ts caps at 3200) so another client or an import is not
  # refused. A value past it is dropped, not rejected: width/height only size a placeholder.
  MAX_IMAGE_EDGE_PX = 20_000
  ```
- New pure function above `add_attachment`:
  ```python
  def photo_dimensions(
      kind: AttachmentKind, width: int | None, height: int | None
  ) -> tuple[int | None, int | None]:
      """(width, height) to store, or (None, None).

      Only a photo has dimensions, and only as a pair: one side without the other cannot size
      anything. Each side must be 1..MAX_IMAGE_EDGE_PX. Client-declared and display-only.
      """
      if kind is not AttachmentKind.photo or width is None or height is None:
          return None, None
      if not (0 < width <= MAX_IMAGE_EDGE_PX and 0 < height <= MAX_IMAGE_EDGE_PX):
          return None, None
      return width, height
  ```
- `add_attachment`: add keyword params `width: int | None = None, height: int | None = None`
  after `duration_ms`. Before constructing `Attachment`, `stored_width, stored_height =
  photo_dimensions(media.kind, width, height)` and pass `width=stored_width, height=stored_height`.
  Add one docstring line saying dimensions come from the client, are kept for photos only, and
  that an idempotent repeat returns the existing row unchanged (step 2 of the existing docstring).
- Export `photo_dimensions` and `MAX_IMAGE_EDGE_PX` from
  `backend/src/evertold/attachments/__init__.py` only if that module re-exports the service
  surface by name (check its `__all__`). Otherwise import from `attachments.service` directly.

### Step 2 — Server: form fields on the upload route
**Model:** sonnet — wiring.
`C:\Users\localuser\dev\evertold\backend\src\evertold\api\attachments.py::upload_attachment`
- Add after `duration_ms`:
  ```python
  # Display-only pixel size of a photo (`attachments/service.py::photo_dimensions` decides
  # whether to keep it). Bounded here too so a nonsense value is a 422, not a silent drop.
  width: Annotated[int | None, Form(ge=1, le=MAX_IMAGE_EDGE_PX)] = None,
  height: Annotated[int | None, Form(ge=1, le=MAX_IMAGE_EDGE_PX)] = None,
  ```
  imported as `from evertold.attachments.service import MAX_IMAGE_EDGE_PX`. Pass both through
  to `attachments_service.add_attachment(..., width=width, height=height)`.
- Update the module docstring's first line only if it lists form fields (it does not today).

### Step 3 — Client API: optional duration, dimensions, caption, restore
**Model:** sonnet — mirrors existing functions in the same file.
`C:\Users\localuser\dev\evertold\frontend\src\lib\api\attachments.ts`
- `uploadAttachment` input becomes
  `{ attachmentId: string; blob: Blob; filename: string; durationMs?: number | null; width?: number | null; height?: number | null }`.
  Append `duration_ms` only when `durationMs != null` (same `Math.max(1, Math.round(...))`).
  Append `width` and `height` only when **both** are non-null, as `String(Math.round(n))`.
- Add:
  ```ts
  /** The Journaler's words about a photo; `null` or blank clears them. */
  export function setCaption(attachmentId: string, caption: string | null): Promise<Attachment> {
  	const trimmed = caption?.trim() ?? '';
  	return request<Attachment>(`/attachments/${encodeURIComponent(attachmentId)}/caption`, {
  		method: 'PUT',
  		body: { caption: trimmed === '' ? null : trimmed }
  	});
  }

  /** Undo a removal (the 30-day trash). */
  export function restoreAttachment(attachmentId: string): Promise<Attachment> {
  	return request<Attachment>(`/attachments/${encodeURIComponent(attachmentId)}/restore`, {
  		method: 'POST'
  	});
  }
  ```

### Step 4 — Queue row type
**Model:** sonnet — type change with compiler backstop.
`C:\Users\localuser\dev\evertold\frontend\src\lib\sync\db.ts::PendingUpload`
- `duration_ms: number | null;` with the doc comment "A recording's length; `null` for a photo."
- Add `width?: number | null;` and `height?: number | null;` with the comment: "A photo's pixel
  size after `photos/prepare.ts`. Optional because rows queued before photos existed lack them.
  Not indexed, so no `version()` bump: Dexie stores unindexed fields as-is."
- Update the `mime` comment ("Recorder's mime" → "The queued file's mime: a recorder's, or
  `image/jpeg` for a prepared photo") and the `filename` example to mention `photo-2026-12-10.jpg`.
- Fix the one consumer `npm run check` flags: `PendingRecordings.svelte` line ~85
  `formatClock(row.duration_ms)` → render the clock only when `row.duration_ms !== null`. Phase 3
  rewrites this component. This step only keeps it compiling.

### Step 5 — Queue: shared enqueue, `queuePhoto`, jpg extension
**Model:** sonnet — refactor with an existing test file as backstop.
`C:\Users\localuser\dev\evertold\frontend\src\lib\sync\uploads.ts`
- `extensionFor`: widen the return type to `'webm' | 'm4a' | 'ogg' | 'wav' | 'mp3' | 'jpg'` and
  add `case 'image/jpeg': return 'jpg';`. Update its doc ("a recorder or photo mime").
- Extract the transaction body of `queueRecording` into an unexported
  ```ts
  async function enqueueUpload(
  	db: EvertoldDb,
  	fields: Pick<PendingUpload, 'entry_id' | 'blob' | 'mime' | 'filename' | 'duration_ms' | 'width' | 'height'>,
  	now: Date
  ): Promise<PendingUpload>
  ```
  keeping every existing `// Rule:` comment (readAuth inside the transaction, id minted once,
  single `put`). `queueRecording` keeps its signature and its empty-blob refusal, and calls
  `enqueueUpload` with `filename: recording-${localDate(now)}.${extensionFor(mime)}`,
  `width: null, height: null`.
- Add:
  ```ts
  /**
   * Queue a prepared photo (`photos/prepare.ts` output: always JPEG). Same durability promise as
   * `queueRecording`: from the moment this resolves the photo survives a closed tab.
   */
  export async function queuePhoto(
  	db: EvertoldDb,
  	input: { entryId: string; blob: Blob; width: number; height: number; now?: Date }
  ): Promise<PendingUpload>
  ```
  Refuse `blob.size === 0` with `new Error('The photo is empty.')`. Mime is `input.blob.type || 'image/jpeg'`.
  Filename is `photo-${localDate(now)}.${extensionFor(mime)}`, `duration_ms: null`.
- `drainUploads`: pass `durationMs: row.duration_ms, width: row.width ?? null, height: row.height ?? null`.
- Update the `PERMANENT_STATUSES` doc sentence "not a recording the server accepts" → "not a file
  the server accepts". The 409 now also covers the per-entry cap (`TooManyAttachmentsError` → 409
  in `backend/src/evertold/main.py`), so mention that too.

## Tests
| Test name | Setup | Expected |
|---|---|---|
| `test_photo_dimensions_*` (parametrize, pure, no fixtures) in `backend/tests/test_attachment_service.py` | `photo_dimensions(kind, w, h)` cells: photo 800×600; photo w=None; photo h=None; photo 0×600; photo 20_000×1; photo 20_001×1; audio 800×600 | `(800,600)`; `(None,None)` ×4; `(20000,1)`; `(None,None)`; `(None,None)` |
| `test_add_attachment_stores_photo_dimensions` | `_published_entry`, `add_attachment(..., [_JPEG], width=3200, height=2400)` | row `width==3200`, `height==2400` |
| `test_add_attachment_repeat_keeps_original_dimensions` | add with `attachment_id=X, width=10, height=10`, then same id with `width=99, height=99` | second call returns the same row, still 10×10 |
| `test_upload_accepts_width_height` (API) | `_family`, POST `JPEG_1KiB` with `data={"width":"1600","height":"1200"}` | 201, body `width==1600`, `height==1200` |
| `test_upload_rejects_out_of_range_width` (API) | `data={"width":"0","height":"10"}` | 422 |
| `uploadAttachment omits duration and sends dimensions` (`attachments.test.ts`) | stub `fetchFn`, capture `FormData` | no `duration_ms`; `width`/`height` present when both given; neither when one is null |
| `setCaption sends null for blank` | stub fetch | body `{"caption":null}` for `'   '` |
| `queuePhoto names a jpg and stores dimensions` (`uploads.test.ts`, fake-indexeddb as existing tests) | `queuePhoto(db,{entryId,blob: new Blob(['x'],{type:'image/jpeg'}),width:4,height:3,now})` | row `filename` `photo-YYYY-MM-DD.jpg`, `duration_ms` null, `width` 4, `height` 3, `state` `queued` |
| `queuePhoto refuses an empty blob` | zero-byte blob | rejects; table empty |
| `drainUploads forwards dimensions` | queued photo row; stub `upload` | stub called with `width:4,height:3,durationMs:null`; row deleted |
| `queueRecording unchanged` | existing tests | still pass untouched |

## Verification
```powershell
just check-fast
```
Smoke (intent): on a dev instance, `POST /api/entries/{id}/attachments` with a JPEG and form
fields `width=1600`, `height=1200`. The response and the next `/api/sync/pull` show the entry's
attachment with those dimensions. The same upload as an audio file with `width` set stores `null`.
