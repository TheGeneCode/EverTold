# Strategy: Attachment substrate

## Overview

`docs/FUTURE-IDEAS.md` Tier-1 items 1–3 (voice capture, photos on entries, printed book
export) all need the same thing an entry does not have today: bytes that are not text. This
strategy builds that substrate **once** — a content-addressed blob store on the data volume, an
`attachment` table with the project's existing soft-delete semantics, an authenticated
streaming serve path composed from `visible_entry_filter`, nested-on-entry sync for the offline
mirror, media members in the export archive, and an explicit backup story — so that voice and
photos each land afterwards as a thin UI feature rather than as two divergent storage stories.

It is phased because it crosses six layers (storage → model → domain → HTTP → sync → export/ops)
and adds a migration. Each phase is sized to complete in a single `/implement-plan` session, so
a token or time limit costs at most one phase; the pattern follows
`plans/complete/12 - ops-backups-deploy/`. **No feature UI ships here** — no recorder, no photo
picker, no EXIF, no transcription, no book PDF. The deliverable is a substrate with tests.

## Stack decisions

| Concern | Choice | Why |
|---|---|---|
| Blob naming | **Content-addressed sha256**, sharded `attachments/ab/cd/abcd…` | Immutable and self-verifying; the same photo attached twice (or re-imported from an archive) stores once; nothing is renamed when an entry is trashed, restored, or conflict-copied. Deleting a blob would need refcounting — and v1 never deletes one, so the storage model and "memories are sacred" agree by construction rather than by discipline. |
| Blob location | `data/attachments/` (i.e. **inside** `EVERTOLD_DATA_DIR`) | The `./data:/data` bind mount in `docker-compose.yml` already covers it, so no compose change; restic already snapshots `/data` and `attachments/` is not in its exclude list. Same reasoning as `checkpoint_root` in `config.py`. |
| Blob deletion | **Never, in v1.** No sweeper, no GC, no unlink | Directly the "no hard deletes in v1" invariant. `jobs/purge.py` (off by default) deletes attachment *rows* so an expired entry can be deleted; the files stay. The asymmetry is deliberate and stated in the code. |
| Sync shape | **Nested on `EntryOut.attachments`**, entry `rev` bumped via `sync/revision.py::touch` | Attachments get no independent sync identity: no fifth `pull` arm, no `attachment_tombstones`, no new Dexie store, no new op verbs. The relationship filters `deleted_at IS NULL`, so removal is expressed by the row disappearing from the entry's array — a `bulkPut` of the entry replaces the whole array, which *is* the tombstone. Withdrawal from a Viewer whose access changes is inherited from the entry's existing `visible_entry_filter` behaviour for free. |
| Blob caching | Metadata syncs; **blobs are never precached into Dexie or the service worker** | `frontend/src/service-worker.ts` already refuses to cache anything under `/api/*`, so blob URLs are excluded by an existing rule; phase 4 pins that with a test. Blobs ride the ordinary browser HTTP cache instead (`immutable`, safe because content-addressed). |
| Upload ceiling | New `EVERTOLD_MAX_ATTACHMENT_BYTES` (default 32 MiB), **not** a reuse of `max_upload_bytes` | `max_request_bytes` (1 MiB) is far too small for a photo; `max_upload_bytes` (100 MiB) means "a whole family's archive coming back in" and must not silently become the per-photo ceiling. Three ceilings, three meanings. |
| Serving | `FileResponse` with Range, `ETag: "<sha256>"`, `Cache-Control: private, max-age=31536000, immutable` | Starlette 1.3.1's `FileResponse` handles `Range` natively, which is what makes `<audio>` seek. `private` because the bytes are permission-gated; `immutable` is honest because the URL names a row whose blob can never change. |
| Export | **Blobs embedded** as `media/<sha256>` members, streamed both ways, `ZIP_STORED` | "Export must always work: a family must be able to walk away with a complete archive" is a v1 invariant, and an archive whose photos are missing does not satisfy it. `STORED` because photos and audio are already compressed — it keeps determinism trivial and the NAS CPU idle. |
| `Attachment` is a `SyncMixin` | Yes, even though `pull` never pages it | Uniform `created_at`/`updated_at`/`deleted_at`/`rev` columns, and headroom if attachments ever do need their own pull arm. Its `rev` is deliberately unread today; the plans say so in the code. |

## Architecture overview

```
backend/src/evertold/
  attachments/
    __init__.py          re-exports the service surface
    blobs.py             content-addressed store: put_stream / blob_path / open_blob / verify
    mime.py              the allowlist + magic-byte sniffer (declared type is never trusted)
    service.py           add / list / trash / restore / set_caption / readable-guard
    integrity.py         rows-without-files and files-without-rows report (phase 6)
  models/attachment.py   Attachment, AttachmentKind
  api/attachments.py     POST upload, GET blob (Range), POST trash, POST restore
  api/schemas/attachments.py
backend/alembic/versions/<rev>_add_attachment.py

frontend/src/lib/api/attachments.ts     Attachment type + attachmentBlobUrl()

data/                    (runtime, on the NAS bind mount)
  evertold.db            <- Litestream replicates THIS ONLY
  attachments/
    incoming/            <- temp spool; the only thing ever unlinked
    3f/a9/3fa91c…e2      <- sha256, no extension
    7b/02/7b02de…41
```

Files touched but not created: `config.py`, `models/__init__.py`, `models/entry.py`,
`middleware/body_limit.py`, `jobs/purge.py`, `api/__init__.py`, `api/schemas/entries.py`,
`export/{archive,canonical,manifest,service}.py`, `importer/{reader,plan,apply}.py`,
`api/imports.py`, `frontend/src/lib/sync/db.ts` (docs only), `frontend/vite.config.ts` (CSP
`media-src`), `ops/backup/restic-backup.sh` (comment only), `.env.example`, `README.md`,
`docs/ARCHITECTURE.md`, `docs/ops/BACKUPS.md`, `docs/ops/RESTORE-DRILL.md`,
`docs/FUTURE-IDEAS.md`.

## Infrastructure to reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/models/base.py` | `SyncMixin`, `enum_type`, `new_id`, `UTCDateTime` — the attachment table is an ordinary syncable row. |
| `backend/src/evertold/sync/revision.py` | `touch(entry)` on every attachment write (the exact mechanism `set_visibility` already uses for share-list changes), `soft_delete`, `restore`. |
| `backend/src/evertold/journals/visibility.py` | `visible_entry_filter(person_id)` — the serve path composes it, never restates it. |
| `backend/src/evertold/journals/service.py` | `_require_writable_entry`, `_get_visible_entry`, `NotFoundError`, `ForbiddenError`, `ConflictStateError`. |
| `backend/src/evertold/datadir_file.py` | The write-to-unique-temp-then-`replace()` pattern (and its documented Windows caveat) that `blobs.py::put_stream` copies. |
| `backend/src/evertold/api/export.py::_archive_response` | `FileResponse` + `BackgroundTask` streaming, and the "scrub the filename in the builder, not the router" rule. |
| `backend/src/evertold/api/imports.py::_read_upload` | The "never `await file.read()` unbounded" rule the attachment upload inherits. |
| `backend/src/evertold/reactions/service.py` | The shape of a small domain service with its own error types (`TooManyReactionsError` → `TooManyAttachmentsError`). |
| `backend/src/evertold/auth/ratelimit.py` | `session_bucket` + a `RateLimit`, as `api/sync.py` uses it. |
| `backend/alembic/versions/f1d74718b35f_add_reaction.py` | The migration template, including explicitly-named indexes (`test_migrations.py::test_migration_matches_metadata` compares index names). |

## Phase breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `attachment-substrate-phase-01.md` | Blob store + attachment table | `attachments/blobs.py`, `Attachment` model, `Entry.attachments`, config settings, migration | — |
| 2 | `attachment-substrate-phase-02.md` | Domain service + trash semantics | `attachments/service.py`, `attachments/mime.py`, purge-job extension | Phase 1 |
| 3 | `attachment-substrate-phase-03.md` | HTTP surface | Upload route, Range-streaming blob route, body-limit + rate-limit wiring | Phase 2 |
| 4 | `attachment-substrate-phase-04.md` | Sync + offline mirror | `EntryOut.attachments`, frontend types + `attachmentBlobUrl`, no-precache guards, CSP `media-src` | Phase 3 |
| 5 | `attachment-substrate-phase-05.md` | Export + import round-trip | Streaming zip writer, `data/attachments.json`, `media/<sha256>` members, spooled import | Phase 4 |
| 6 | `attachment-substrate-phase-06.md` | Backups, integrity report, docs | Integrity report + Steward route, the explicit Litestream caveat, all doc updates | Phase 5 |

Each phase is ≤8 steps and ≤400 new production lines. Phases 1–3 are backend-only and could be
run back to back in one sitting; phase 4 is the first that touches the frontend.

## The backup story (decided here, written in phase 6)

This is the part most likely to be got wrong later, so it is stated once, at the top:

- **Litestream replicates `/data/evertold.db` and nothing else.** `ops/litestream.yml` names a
  single `dbs:` entry pointing at the database file. It will never copy `data/attachments/`.
  A Litestream-only restore — or a `checkpoints/` restore into a fresh volume — therefore comes
  back with **every attachment row present and every attachment file missing**. That is not a
  bug to fix in Litestream; it is the boundary of what a SQLite replicator does.
- **restic covers the files.** `ops/backup/restic-backup.sh` snapshots `/data` wholesale, and
  its five `--exclude` flags (`backup-status`, `logs`, `dev-mail`, `pre-migration`,
  `checkpoints`) do not name `attachments`. So attachments are already covered the moment they
  are written under `data/` — which is precisely why that location was chosen. Phase 6 adds a
  guard test asserting no future edit adds an `attachments` exclude.
- **The gap is made visible, not just documented.** Phase 6 ships
  `attachments/integrity.py::report` and a Steward-only `GET /api/admin/attachments/integrity`
  that counts rows whose blob is missing from disk. After a database-only restore, that screen
  is how a family finds out — instead of an elder opening a memory to a broken image years later.
- Watch item, not a change: the `backup` container is capped at 512 MB and restic's deduplicator
  is the memory-hungriest thing in the stack. Media will push it. Phase 6 notes it in
  `docs/ops/BACKUPS.md`; raising the cap is a later ops decision.

## Deferred / out of scope

- **All feature UI.** No recorder, no photo picker, no lightbox, no waveform, no caption editor.
  Voice and photos each become their own short `/plan-feature` on top of this.
- **Transcription.** The `transcript` column exists on the table (so the voice feature is one
  writer, not a migration), but nothing populates it and nothing indexes it.
- **FTS over transcripts and captions.** `search/` is untouched; a transcript is invisible to
  search until a later phase adds it to the FTS triggers deliberately.
- **EXIF extraction, thumbnails, transcoding, image resizing.** No Pillow, no ffmpeg — the
  server stores the bytes it was given. Thumbnails are a real future need and are a pure
  addition (a derived blob keyed by `sha256 + variant`), not a change to this design.
- **Blob garbage collection.** No orphan sweeper. Phase 6's integrity report *names* orphaned
  blobs; deleting one is a manual, deliberate ops act and stays that way while `purge_enabled`
  is off.
- **S3-compatible offload** (`FUTURE-IDEAS.md` item 20). Content-addressing makes this a store
  swap behind `blobs.py` rather than a data-model change; phase 6 records that in the doc.
- **Attachments on anything but an entry.** No prompt attachments, no journal cover images.

## End-to-end verification once all six phases land

```powershell
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
cd frontend; npm run lint; npm run check; npm run test
```

Then a manual round trip on a dev instance:

1. `POST /api/entries/{id}/attachments` with a JPEG → 201, and
   `data/attachments/<ab>/<cd>/<sha256>` exists on disk.
2. `GET /api/sync/pull {cursor: 0}` → the entry carries the attachment in `attachments[]`.
3. `GET /api/attachments/{id}/blob` as the Journaler → 200 with the bytes; with
   `Range: bytes=0-99` → 206. As a Viewer with no grant → 404. As a Viewer whose grant is
   revoked → 404.
4. Upload the *same* file to a second entry → a second row, one file on disk.
5. `GET /api/journals/{id}/export` → the zip contains `data/attachments.json` and one
   `media/<sha256>` member; two consecutive exports are byte-identical.
6. Import that zip into a fresh instance → the entry, its attachment row, and its blob all
   arrive, and `GET /api/admin/attachments/integrity` reports zero missing files.
