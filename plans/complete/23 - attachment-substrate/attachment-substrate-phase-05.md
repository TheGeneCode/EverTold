# Plan: Attachment substrate — Phase 5: Export + import round-trip

## Phase Context

Phase 5 of 6. Phases 1–4 built the blob store, the table, the domain service, the HTTP surface
and the offline mirror's view of attachments. Everything works while the instance is alive —
but the archive a family walks away with still contains none of their photographs.

This phase puts the bytes in the zip: a canonical `data/attachments.json` record,
`media/<sha256>` members written by streaming from the blob store, a manifest that counts
them, and an import path that reads them back without ever holding the archive in memory.

Run this after `attachment-substrate-phase-04.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

"Export must always work: a family must be able to walk away with a complete archive" is a v1
safety invariant, and an archive whose photographs are missing does not satisfy it. Today
`export/archive.py` builds the zip from an in-memory `list[(name, bytes)]` and
`importer/reader.py` holds the whole upload as `bytes` under a 64 MB cap — both fine for text,
both wrong the moment a single member is a 30 MB recording.

Two properties must survive the change. The archive stays **deterministic** (two exports of
identical data are byte-identical: fixed `ZipInfo` timestamps, one fixed member order, pinned
compression). And the import stays **safe against a hostile zip** (an exact member allowlist,
budgets enforced while reading rather than trusted from the directory, nothing ever extracted
to an attacker-influenced path).

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Deterministic zip writer | `backend/src/evertold/export/archive.py::write_archive`, `FIXED_DATE_TIME` |
| Canonical record serializers | `backend/src/evertold/export/canonical.py` (`Record`, `dump_json`, `iso_utc`, `entry_record`, `reaction_record`) |
| Member allowlist + FK-safe order | `backend/src/evertold/export/manifest.py` (`DATA_MEMBERS`, `ALL_MEMBERS`, `build_manifest`, `FORMAT_VERSION`) |
| Scope resolution and the Steward carve-out | `backend/src/evertold/export/scope.py` (`ScopedRows`, `resolve`) |
| Archive assembly | `backend/src/evertold/export/service.py::_write_scoped_archive` |
| Human-readable half of the archive | `backend/src/evertold/export/markdown.py` (`MarkdownEntry`, `render_journal_md`) |
| Safe archive reading, budgets, bomb defence | `backend/src/evertold/importer/reader.py` (`read_archive`, `_read_member`, `MAX_*`) |
| Upload bounding | `backend/src/evertold/api/imports.py::_read_upload` |
| Plan/apply collection wiring | `backend/src/evertold/importer/plan.py` (`_MEMBER_MODEL`, `_MEMBER_RECORD_FN`, `_MEMBER_ARCHIVE_ATTR`), `backend/src/evertold/importer/apply.py` (`_apply_reactions` is the closest analogue) |
| Blob store | `from evertold.attachments import blobs`, `from evertold.attachments.service import attachment_root` |

## Approach

The zip gains a second class of member. Text members keep going through the existing
in-memory path — they are small, and byte-identity depends on their exact serialization.
Media members are written with `ZipFile.open(info, "w")` and copied in 64 KiB chunks straight
off the blob store, with `compress_type=ZIP_STORED`: photographs and audio are already
compressed, so deflating them burns NAS CPU to save nothing, and `STORED` keeps determinism
trivially true. Media members sort by sha256, after every text member, so the fixed order
survives.

On the way back in, the upload is spooled to a temp file instead of `bytes`, and
`read_archive` takes a `Path`. JSON members are still read into memory (they are small and
the planner needs them all at once); media members are never read during *preview* at all —
only their directory entries are inspected — and during *apply* each is streamed straight into
`blobs.put_stream`, which re-hashes it. That re-hash is the integrity check: a media member
whose contents do not hash to its own name is refused, so a tampered archive cannot
substitute one family's photograph for another.

## Implementation Steps

**Model profile:** 2 opus · 5 sonnet · 1 haiku — assumes `/implement-plan` runs on Sonnet;
`opus` steps escalate to a subagent.

### Step 1 — The canonical attachment record
**Model:** sonnet — one function following `reaction_record` exactly.

Edit `backend/src/evertold/export/canonical.py`. Add `attachment_record`, placed after
`entry_record` and modelled on `reaction_record`:

```python
def attachment_record(attachment: Attachment) -> Record:
    """One attachment, as the archive stores it.

    `sha256` is the join to the archive's `media/<sha256>` member — the record does not carry
    a filename or a path, because the blob store has neither. `original_filename` travels as
    information about where the file came from, never as somewhere to write it.
    """
```

Fields, in this order: `id`, `entry_id`, `kind` (`.value`), `sha256`, `mime`, `size_bytes`,
`original_filename`, `caption`, `position`, `width`, `height`, `duration_ms`, `transcript`,
`created_at`/`updated_at`/`deleted_at` via `iso_utc`. Import `Attachment` from
`evertold.models`.

Note for the implementer: **tombstoned attachments are included** in the export, exactly as
tombstoned entries are for an owner. The archive is the family's whole history, and
`export/scope.py`'s existing owner carve-out already puts trashed entries in it; the same
reasoning applies here, and their blobs travel too.

### Step 2 — Manifest: the new member and the media block
**Model:** sonnet — additive constants plus two manifest keys.

Edit `backend/src/evertold/export/manifest.py`:

- Bump `FORMAT_VERSION` to `2`, with a comment saying version 2 adds `data/attachments.json`
  and the `media/` member class, and that a version-1 archive still imports (nothing in the
  reader requires the new member).
- Insert `"data/attachments.json"` into `DATA_MEMBERS` **immediately after
  `"data/entries.json"`** — `attachment.entry_id` is a real FK and `PRAGMA foreign_keys=ON`
  makes this order load-bearing on import, which the existing comment already explains.
- Add:

```python
#: Media members are named `media/<sha256>` — content-addressed, exactly as the blob store
#: names them, so the archive needs no filename mapping and a member's own name is its
#: integrity check. Not part of ALL_MEMBERS: the media set varies per archive, so the reader
#: matches this prefix plus a 64-hex-character name rather than an exact allowlist.
MEDIA_PREFIX = "media/"
```

- `build_manifest` gains a `media: Record` parameter written as
  `"media": {"count": n, "bytes": total}`, and `counts` gains an `"attachments"` key from the
  caller. Document that `media.count` may be smaller than `counts["attachments"]` when several
  attachments share one blob — that is dedupe working, not a missing file.

### Step 3 — The zip writer learns to stream
**Model:** opus — this is the file whose entire docstring is about byte-identity; adding a second member class without breaking determinism, and streaming a 30 MB file without buffering it, are both easy to get subtly wrong and neither fails loudly.

Edit `backend/src/evertold/export/archive.py`. Change the signature to:

```python
def write_archive(
    target: Path,
    members: list[tuple[str, bytes]],
    media: list[tuple[str, Path]] | None = None,
) -> Path:
```

Requirements, all load-bearing:

- Text members are written exactly as today (`writestr`, `ZIP_DEFLATED`, `compresslevel=6`,
  `FIXED_DATE_TIME`, `_UNIX_MODE_644`, `_CREATE_SYSTEM_UNIX`) — **do not touch that path**, or
  every existing byte-identity test changes meaning.
- Media members are written after every text member, in ascending order of member name (the
  caller may pass them unsorted; sort here so order is a property of the writer, not of a
  caller's dict iteration). Each gets its own `ZipInfo` with the same fixed `date_time`, mode
  and create-system, but `compress_type = zipfile.ZIP_STORED`.
- Each media member is copied in `blobs.CHUNK_BYTES` pieces:

```python
            with zf.open(info, "w") as dest, source.open("rb") as src:
                shutil.copyfileobj(src, dest, length=CHUNK_BYTES)
```

  Never `writestr(info, source.read_bytes())` — that is the whole point of the change.
- Update the module docstring: say that `STORED` is deliberate for media (already-compressed
  bytes; deflating them costs NAS CPU and saves nothing) and that it also keeps determinism
  free of any dependence on the zlib build, which `compresslevel=6` only pins for text.
- `zipfile.ZipFile` needs `allowZip64=True` (the default) — confirm and note it: a family
  archive with a few hundred photographs will exceed the 4 GB / 65535-entry classic limits
  sooner than the text-only format ever could.

### Step 4 — Scope and service: gather the rows, the media, and the markdown
**Model:** sonnet — three coordinated edits, each following an existing collection's pattern verbatim.

**4a.** `backend/src/evertold/export/scope.py`:
- Add `attachments: list[Attachment]` to `ScopedRows` (after `entries`, matching the FK order).
- In `resolve`, select attachments whose `entry_id` is in the resolved entry ids, ordered by
  `entry_id, position, created_at`. Tombstoned rows included (step 1's note). Scoped by the
  already-resolved entry set, so it inherits the visibility decision rather than making a new
  one — add that sentence as a comment, matching how `reactions` is scoped today.

**4b.** `backend/src/evertold/export/service.py::_write_scoped_archive`:
- Add `"data/attachments.json": dump_json([attachment_record(a) for a in rows.attachments])`
  to `data_bytes`, positioned after `data/entries.json`.
- Build the media list:

```python
    root = attachment_root()
    media: list[tuple[str, Path]] = []
    media_bytes = 0
    missing: list[str] = []
    for sha256 in sorted({a.sha256 for a in rows.attachments}):
        try:
            path = blobs.resolve(root, sha256)
        except blobs.BlobMissingError:
            # A row with no file. The archive is still worth building — the family's words
            # are the irreplaceable part — so the member is skipped, the manifest's media
            # count reflects what is actually inside, and the omission is logged loudly.
            # `attachments/integrity.py` is where a Steward sees this properly.
            missing.append(sha256)
            continue
        media.append((f"{MEDIA_PREFIX}{sha256}", path))
        media_bytes += path.stat().st_size
    if missing:
        logger.error(
            "Export for journal %s is missing %d attachment file(s): %s",
            rows.journal.id, len(missing), ", ".join(missing),
        )
```

- Pass `media={"count": len(media), "bytes": media_bytes}` and
  `counts["attachments"] = len(rows.attachments)` to `build_manifest`, and `media` through to
  `write_archive`.

**4c.** `backend/src/evertold/export/markdown.py`: `MarkdownEntry` gains an `attachments`
sequence, and `render_journal_md` emits one line per live attachment beneath the entry body —
e.g. `*Photo: media/3fa91c…e2 — "Nan on the pier"*` / `*Recording (2:14): media/7b02de…41*`.
The human half of the archive must say which file belongs to which memory, or a family opening
`media/` finds 300 hex-named files and no way to tell what they are. Keep the copy in the
plain, kind register the rest of `markdown.py` uses. Tombstoned attachments are not listed —
they are in `data/attachments.json` for completeness, but the readable document is the story
as it stands.

### Step 5 — The reader stops holding the archive in memory
**Model:** opus — `importer/reader.py` is the app's hostile-input boundary; its whole docstring is a list of things a crafted zip does. Changing it from bytes to a file handle, adding a new member class, and adding a second budget are four chances to open a hole that no test will notice.

Edit `backend/src/evertold/importer/reader.py`.

Signature change: `read_archive(source: Path) -> Archive`. Keep a `read_archive_bytes(payload: bytes) -> Archive`
thin wrapper that spools to a `NamedTemporaryFile` and delegates, so existing tests that pass
bytes keep working with a one-word change; update the tests to the new name rather than
leaving both public forever.

Rules the escalated agent must hold to:

- **Member classification is exhaustive and allowlist-first.** A name is one of: exactly one of
  `ALL_MEMBERS`; or `MEDIA_PREFIX + <64 lowercase hex>` validated with
  `blobs.is_valid_digest` on the part after the prefix. **Anything else is an error**, with the
  existing `_truncate_name` treatment. Do not add a "starts with media/" check without the hex
  validation — `media/../../x` starts with `media/` too, and while nothing here extracts to a
  path, the digest is used as a blob name later.
- **`MAX_MEMBERS` must rise**, because it currently bounds a format with eleven members. Make
  it `64 + MAX_MEDIA_MEMBERS` where `MAX_MEDIA_MEMBERS = 5_000`, with a comment: a family
  archive with thousands of photographs is plausible; a directory of a million entries is
  still rejected before a single name is inspected.
- **Media gets its own budget, separate from the text one.** Add
  `MAX_MEDIA_TOTAL_BYTES` and `MAX_MEDIA_MEMBER_BYTES` (start at the value of
  `get_settings().max_upload_bytes` and `max_attachment_bytes` respectively — read from
  settings, do not hard-code a second ceiling that can drift from the middleware's). Media
  members are `STORED`, so the declared/actual expansion ratio is 1:1 for an honest archive
  and any large discrepancy is itself a signal — check the declared `file_size` against the
  per-member ceiling before opening, and enforce again while reading, exactly as
  `_read_member` already does for text.
- **Media members are NOT read here.** `Archive` gains
  `media_digests: frozenset[str]` and `media_bytes: int` (from the zip directory), plus the
  source `Path` so `apply` can reopen it. The bytes are streamed during apply only. Preview
  must stay cheap: uploading a 500 MB archive to see a diff must not decompress 500 MB.
- **Retire `MAX_ARCHIVE_BYTES`'s independent value.** It is currently 64 MiB while
  `settings.max_upload_bytes` — the ASGI ceiling on the same route — is 100 MiB, so the
  constant silently shadows the setting. Make the module read `get_settings().max_upload_bytes`
  and keep the name as a deprecated alias only if something outside this package imports it
  (grep first). Say in the docstring which number is the real one.
- `Archive` gains `attachments: list[dict[str, Any]]`, populated from
  `data/attachments.json`; an archive that omits the member (a `FORMAT_VERSION == 1` archive)
  gets an empty list rather than an error.

### Step 6 — The import route spools to disk
**Model:** sonnet — a small, well-bounded change to one function.

Edit `backend/src/evertold/api/imports.py`. Replace `_read_upload` with `_spool_upload`, which
copies `file.file` into a `NamedTemporaryFile(delete=False)` in `blobs.CHUNK_BYTES` pieces,
enforcing `get_settings().max_upload_bytes` while copying and raising `ArchiveError` past it,
and returns the `Path`. Both routes then `read_archive(path)` inside a `try/finally` that
unlinks the spool — including on the error paths, or a rejected 500 MB upload stays on the NAS.

Keep the module docstring's "uploaded twice, nothing staged on the server" property intact and
add one sentence: the spool is per-request and is deleted before the response is written, so
nothing is staged in the sense that mattered (no expiring row, no orphaned upload).

### Step 7 — Plan and apply
**Model:** sonnet — additive wiring into three existing dictionaries plus one function modelled on `_apply_reactions`.

**7a.** `backend/src/evertold/importer/plan.py`: add `"data/attachments.json"` to
`_MEMBER_MODEL` (→ `Attachment`), `_MEMBER_RECORD_FN` (→ `attachment_record`) and
`_MEMBER_ARCHIVE_ATTR` (→ `"attachments"`). Nothing else — the existing disposition machinery
(new / updated / identical / conflict, decided by comparing against the exporter's own
serializer) applies unchanged, which is the payoff for making `attachment_record` canonical.

**7b.** `backend/src/evertold/importer/apply.py`: add `_attachment_row` and `_apply_attachments`
modelled on `_reaction_row` / `_apply_reactions`, with two additions unique to media:

```python
    # The blob first, the row second. A row whose file failed to land is a broken image in a
    # family's journal forever; a blob with no row is invisible and harmless. So a media
    # member that is missing from the archive, or that does not hash to its own name, drops
    # the ROW and counts a dropped reference — the same treatment `_apply_prompts` gives a
    # prompt pointing at an entry that did not come along. A half-archive still imports its
    # words, which is the part that cannot be re-taken.
```

- For each attachment record whose `sha256` is in `archive.media_digests`, open that member
  from the archive and stream it into `blobs.put_stream(root, chunks, max_bytes=...)`. Compare
  the returned `BlobRef.sha256` to the member name; on mismatch, refuse that attachment
  (drop the row, `dropped_references += 1`, log at ERROR — a member whose contents do not
  match its name is a tampered or corrupted archive, not a variation).
- A digest already present in the store is left alone (`put_stream` returns
  `created=False`); do not re-write it.
- Records whose `sha256` is absent from `media_digests` drop the row and count a dropped
  reference, with a WARNING — this is the `FORMAT_VERSION == 1` archive case and the
  partial-archive case, and neither should fail the import.

Extend `ImportResult` with `imported_blob_count: int` and surface it through
`api/schemas/imports.py::ImportResultOut` and the Steward's result screen copy, so a family
sees "42 photos and recordings" rather than silence.

### Step 8 — Tests
**Model:** haiku — bodies transcribed from the table; the existing export/import suites are the pattern and pytest is the verifier.

Extend `backend/tests/test_export_archive.py`, `backend/tests/test_export_service.py` and
`backend/tests/test_import_*.py` (match the actual filenames in `backend/tests/`).

## Tests

| Test | Setup | Expected |
|---|---|---|
| `test_archive_contains_media_member` | Journal with one entry and one attachment (blob written) | Zip holds `data/attachments.json` and `media/<sha256>`; the member's bytes equal the blob's |
| `test_archive_media_is_stored_not_deflated` | Same | `ZipInfo.compress_type == ZIP_STORED` for the media member and `ZIP_DEFLATED` for `journal.md` |
| `test_archive_is_byte_identical_across_two_builds` | Build twice with a pinned `generated_at`, three attachments | The two files are byte-for-byte equal |
| `test_archive_media_order_is_sorted_by_digest` | Three attachments | Media member names appear in ascending order, after every text member |
| `test_archive_dedupes_shared_blob` | Same photo attached to two entries | Two records in `data/attachments.json`, exactly one `media/` member; manifest `media.count == 1`, `counts["attachments"] == 2` |
| `test_archive_skips_missing_blob_and_logs` | Row present, file deleted | Archive still builds; no media member for it; an ERROR naming the sha256 |
| `test_manifest_reports_media_counts` | Two attachments, distinct blobs | `manifest["media"] == {"count": 2, "bytes": <sum>}`; `format_version == 2` |
| `test_journal_md_names_each_attachment` | Entry with a captioned photo | `journal.md` contains the caption and the `media/<sha>` name; a trashed attachment is absent |
| `test_export_streams_large_attachment` | A 20 MB blob | Export succeeds; assert peak memory is not proportional to the file (e.g. patch `Path.open` to count read sizes and assert none exceeds `CHUNK_BYTES`) |
| `test_reader_accepts_media_member` | Build then read an archive with one attachment | `archive.attachments` has one record; `archive.media_digests` holds the digest |
| `test_reader_rejects_bad_media_name` | Hand-build a zip with `media/../../etc/passwd` | `ArchiveError`; the truncated name appears in the message |
| `test_reader_rejects_uppercase_digest_member` | `media/` + 64 uppercase hex | `ArchiveError` |
| `test_reader_rejects_oversize_media_member` | A media member declaring more than `MAX_MEDIA_MEMBER_BYTES` | `ArchiveError`, raised before the member is decompressed |
| `test_reader_rejects_too_many_members` | A zip with `MAX_MEMBERS + 1` entries | `ArchiveError` before any name is inspected |
| `test_reader_does_not_decompress_media` | An archive whose media member is a 20 MB blob; instrument `ZipFile.open` | `read_archive` never opens a `media/` member |
| `test_reader_accepts_version_1_archive` | An archive with no `data/attachments.json` and no media | Reads fine; `archive.attachments == []` |
| `test_import_lands_rows_and_blobs` | Export from instance A, import into an empty instance B | Attachment rows present; `blobs.exists` true for each; `ImportResult.imported_blob_count` matches |
| `test_import_is_idempotent_for_blobs` | Import the same archive twice | Second run writes no new files (one file per digest on disk) |
| `test_import_refuses_tampered_media_member` | Rewrite one media member's bytes, keeping its name | That attachment's row is dropped, `dropped_references` incremented, ERROR logged; the rest of the import succeeds |
| `test_import_drops_attachment_with_no_media_member` | Delete the media member, keep the record | Row dropped, `dropped_references` incremented, WARNING logged; the entry itself imports |
| `test_import_preview_does_not_write_blobs` | Call `/preview` with a media-bearing archive | The blob store is untouched |
| `test_import_spool_is_deleted_on_error` | Post a malformed archive | 400; no leftover file in the temp directory |

## Verification

```powershell
cd backend; uv run pytest tests/test_export_archive.py tests/test_export_service.py -x -q
cd backend; uv run pytest -k import -x -q
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
```

Manual round trip against a dev instance: export a journal with a photo, unzip it and confirm
`media/<sha256>` opens as an image in any viewer, then import the same zip into a fresh
instance (fresh `EVERTOLD_DATA_DIR`) and confirm the entry renders its photo.
