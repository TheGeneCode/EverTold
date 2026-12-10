# Strategy: Photos on entries

## Overview

`docs/FUTURE-IDEAS.md` item 2: a Journaler adds a photo, or a phone snap of an old print, to a
memory, writes a few words about it, and every Viewer who can read the memory sees the photo with
it. A photo's EXIF "taken on" date may suggest the memory's date, but only as a suggestion the
Journaler accepts with one tap. It is never applied on its own, because the date a print was
*scanned* is not the date of the wedding in it.

The attachment substrate (`plans/complete/23 - attachment-substrate/`) already stores, serves,
syncs, exports and backs up photos, and the voice feature (`plans/complete/voice-capture-transcription/`)
built the durable `pendingUploads` queue. A photo is queued in IndexedDB *before* the network is
involved, so no photo is lost to airplane mode or a closed tab. The new work is: width/height on
upload, an on-device **prepare** step (decode → rotate → downscale → JPEG, which strips GPS),
the picker, the pending/stuck list generalised to photos, the date suggestion, photo display with
caption editing and undoable removal, print layout, and caption search.

The work is phased because it crosses backend → frontend sync → frontend pure modules → UI → search
and includes one migration. Each phase fits one `/implement-plan` session.

## Stack decisions

| Concern | Choice | Why |
|---|---|---|
| What bytes are stored | **Re-encoded on the device** (decided with the user, 2026-12-10): long edge ≤ 3200 px, JPEG quality 0.9, EXIF orientation applied in the pixels, all metadata dropped. | Strips GPS before a photo reaches every Viewer and every export. Gives a size Viewers can load over a family DSL (~1–2 MB, not 3–12 MB). Every browser can show a JPEG, while a desktop HEIC is blank in Chrome and Firefox. 3200 px is 10.7 in at 300 dpi, enough for the printed book (item 3). The original stays on the phone or with the scanned print. Evertold is a memory journal, not a photo archive. |
| Where re-encoding happens | Browser: `HTMLImageElement` + `img.decode()` → `<canvas>` `drawImage` → `toBlob('image/jpeg', 0.9)` | No Pillow or libvips in the 1 GB app container, so the server stays "stores the bytes it was given" (substrate decision). `drawImage` of an `<img>` honours EXIF orientation in every current engine (Chrome 81+, Safari 13.1+, Firefox 77+). `createImageBitmap`'s `imageOrientation` option is not used, because its Safari support is the weak link. |
| A file the browser cannot decode | Refused **before** queueing, with kind copy | Mostly HEIC on desktop Chrome/Firefox. iOS Safari already hands a file input a JPEG. Queueing bytes nobody can display would hand a Viewer a broken image. |
| Server allowlist | **Unchanged** (`attachments/mime.py`) | Imports and other clients may still send PNG/HEIC/WebP. The server does not assume this client. |
| Width/height | Sent by the client as form fields, bounds-checked by the server, stored only for `kind = photo` and only as a pair | Used for `<img width height>` so the page does not jump while a photo loads. Display metadata only: a wrong value can only misshape a placeholder. The columns already exist (substrate phase 1), so no migration is needed. |
| EXIF date | Read **client-side** from the original bytes before re-encoding, using a small hand-written JPEG/TIFF reader (`DateTimeOriginal` only). Offered as a suggestion only if the memory is still undated, the date is not in the future, and it is more than 60 days old. | No dependency ("everything self-contained"). The 60-day rule suppresses a fresh phone snap of an old print, whose EXIF says "today". |
| Offline | Photos ride the existing `pendingUploads` queue (`sync/uploads.ts`), so idempotency, `stuck` handling and "save a copy" apply as-is | "A local unsynced draft must never be silently lost." No new store. The two new fields are not indexed, so no Dexie version bump is needed. |
| Caption edits | Direct REST (`PUT /api/attachments/{id}/caption`), disabled offline with a kind line. This follows the transcript-edit precedent. | The voice strategy already decided "Transcript edits offline" is deferred. Captions follow it rather than inventing a caption outbox. |
| Removal | Trash with **"Put it back"** undo (`POST …/restore`), no confirm dialog | UX-PRINCIPLES §12: undo instead of confirm. |
| Display | Full-width, stacked vertically, `loading="lazy"`, no lightbox, no carousel | UX-PRINCIPLES §6 forbids carousels and swipe. Browser pinch-zoom covers "see it bigger" in v1. |
| Steward switch | **None** | Voice got switches because transcription needs a host engine and sends voices to a worker. Photos need neither. |
| Search | Captions indexed: `attachment_fts` is rebuilt with a second `caption` column (phase 5) | "The wedding photo" must find the memory whose only mention of the wedding is under the photo. |

## Architecture overview

```
backend/src/evertold/
  attachments/service.py           + MAX_IMAGE_EDGE_PX, photo_dimensions(), add_attachment(width, height)   (P1)
  api/attachments.py               + width/height form fields                                             (P1)
  search/service.py                transcript pass -> attachment-text pass (transcript + caption)         (P5)
  search/maintenance.py            docstring only                                                         (P5)
backend/alembic/versions/<rev>_add_caption_to_attachment_fts.py                                           (P5)

frontend/src/lib/
  api/attachments.ts               uploadAttachment(width,height, optional duration), setCaption,
                                   restoreAttachment, attachmentsOfKind                                   (P1, P4)
  sync/db.ts                       PendingUpload: duration_ms nullable, width?, height?                   (P1)
  sync/uploads.ts                  enqueueUpload (shared), queuePhoto, extensionFor + 'jpg'               (P1)
  photos/exif.ts                   NEW  readTakenDate / exifTakenDate                                     (P2)
  photos/exifFixture.ts            NEW  test-only builder: tiny decodable JPEG + spliced EXIF             (P2)
  photos/prepare.ts                NEW  preparePhoto / fitWithin / PhotoUnreadableError                   (P2)
  photos/dateSuggestion.ts         NEW  suggestMemoryDate                                                 (P2)
  attachments/runAction.ts         NEW  shared busy/error wrapper for attachment REST calls               (P4)
  components/PhotoPicker.svelte    NEW  "Add a photo" -> prepare -> queue                                 (P3)
  components/PhotoDateSuggestion.svelte NEW  "Use that date?" banner                                      (P3)
  components/PendingUploads.svelte RENAMED from PendingRecordings.svelte; renders photos too              (P3)
  components/PhotoAttachment.svelte NEW  figure + caption + Journaler actions                              (P4)
  components/EntryEditor.svelte    hosts picker, suggestion, photos                                       (P3, P4)
  components/EntryArticle.svelte   renders photos for both roles                                          (P4)
  components/AudioAttachment.svelte uses runAction.ts                                                     (P4)
  search/local.ts                  captions searched offline                                              (P5)
  strings.ts                       + photos block                                                         (P3, P4)
frontend/src/routes/layout.css     print rules for photos                                                 (P4)
frontend/e2e/photos.spec.ts        NEW                                                                    (P4)
```

## Infrastructure to reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/attachments/service.py::add_attachment` | Whole upload pipeline (writability, idempotency, cap, sniff, blob write, `touch(entry)`). Only gains two parameters. |
| `backend/src/evertold/api/attachments.py` | Upload, caption, trash, restore, blob routes. All exist already. |
| `frontend/src/lib/sync/uploads.ts` | `queueRecording`'s transaction shape, `drainUploads`, `PERMANENT_STATUSES`, `releaseStuck`. |
| `frontend/src/lib/components/VoiceRecorder.svelte::persist` | `ensureEntry()` then queue then `onqueued` is the pattern `PhotoPicker` follows. |
| `frontend/src/lib/components/PendingRecordings.svelte` | Object-URL lifecycle and save-a-copy/release flow. Generalised, not copied. |
| `frontend/src/lib/components/AudioAttachment.svelte` | Actions layout, `online` gating, `run()` error handling (extracted in P4). |
| `frontend/src/lib/journaler/entryDisplay.ts::memoryDateSummary` | Wording of the suggested date. |
| `backend/alembic/versions/5d8a3f2e9c71_add_attachment_fts.py` | FTS5 + trigger DDL template for P5. |

## Phase breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `photos-on-entries-phase-01.md` | Upload plumbing | Server width/height, client API (`setCaption`, `restoreAttachment`), `queuePhoto` on the shared queue | — |
| 2 | `photos-on-entries-phase-02.md` | Photo preparation | `photos/exif.ts`, `photos/prepare.ts`, `photos/dateSuggestion.ts` + fixture builder, all unit-tested | — |
| 3 | `photos-on-entries-phase-03.md` | Capture UI | `PhotoPicker`, `PhotoDateSuggestion`, `PendingUploads` rename + photo rows, editor wiring | 1, 2 |
| 4 | `photos-on-entries-phase-04.md` | Display UI | `PhotoAttachment`, caption edit, remove + undo, article/editor/print, `runAction` extraction, e2e | 3 |
| 5 | `photos-on-entries-phase-05.md` | Caption search + close-out | `attachment_fts(transcript, caption)` migration, server + local search, docs | 4 |

Phases 1 and 2 are independent and may run in either order.

## Deferred / out of scope for v1

- **Keeping the original file** alongside the display copy (original + derived variant). This
  was rejected at planning time. It is still a pure addition if the printed book ever needs more
  than 3200 px: a derived-variant column, keyed `sha256 + variant`, as the substrate strategy
  describes.
- **Server-side thumbnails** and photo thumbnails in the Viewer feed. The feed shows no photo in
  v1. Thumbnails would need an image library in the container.
- **Lightbox / zoom viewer, reordering photos, rotating after upload, cropping.**
- **Offline caption edits** (the transcript precedent), and a caption typed *before* upload.
- **HEIC decode on Chrome/Firefox** (a WASM decoder). Refused with copy instead.
- **Editing the EXIF-suggested date heuristics** (the 60-day window) from the UI.
- **Photos on prompts / journal covers** (the substrate already excludes these).

## End-to-end verification

```powershell
just check-fast
just test-matrix-fast
just check-e2e-smoke e2e/photos.spec.ts e2e/voice-recording.spec.ts e2e/search.spec.ts
```

Manual pass (no test covers it): on an iPhone Home-Screen install, in airplane mode, add a
portrait photo from the camera roll. It shows upright under "Still on this phone". Close the
app, reopen online, and the photo uploads. A Viewer on desktop Chrome sees it upright. The blob's
bytes contain no `Exif` segment and the long edge is ≤ 3200. Add a 20-year-old photo to an
undated memory and accept the date suggestion. Snap a print with the phone camera and confirm
no suggestion appears. Search the caption's words as the Viewer.
