## Phase Context
Phase 5 of 5. Phases 1-4 shipped photos end to end: on-device preparation, durable upload,
display, captions, removal with undo, and print. This phase makes **captions searchable** on the
server and offline, and closes the feature out in the docs. Strategy:
`plans/photos-on-entries/strategy-photos-on-entries.md`.
Run after `photos-on-entries-phase-04.md` is complete and green. Sized for one `/implement-plan`
session; if interrupted, re-run `/implement-plan <this file>`, which resumes from its checkpoint.

# Plan: Photos on entries — caption search + close-out

## Context
A Viewer looking for "the wedding" must find the memory whose only mention of the wedding is
the line under its photo. Today `attachment_fts` indexes only `attachment.transcript`, and both
search passes are audio-only. External-content FTS5 tables cannot gain a column in place, so the
index is dropped and recreated with `(transcript, caption)` and its three triggers are rewritten.
The index content is derived, so no memory data is touched, and the migration is fully reversible.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| FTS DDL + triggers template, current head | `backend/alembic/versions/5d8a3f2e9c71_add_attachment_fts.py` (revision `5d8a3f2e9c71`) |
| Server attachment pass | `backend/src/evertold/search/service.py::_transcript_pass` (~273-298), called at line ~128 |
| Server snippet fallback | `backend/src/evertold/search/service.py::_snippet` (~220-239) |
| FTS maintenance (column-agnostic) | `backend/src/evertold/search/maintenance.py` (docstring lines 1-10 name the triggers) |
| Offline search | `frontend/src/lib/search/local.ts::transcriptText` (~138-144), used at ~60 and in `snippetFor` (~147) |
| Existing tests | `backend/tests/test_search_transcripts.py`, `backend/tests/test_migrations.py`, `frontend/src/lib/search/local.test.ts` |
| Docs to close | `docs/FUTURE-IDEAS.md` (item 2; "Next item number: 24"), `docs/ARCHITECTURE.md` `## Attachments` (line ~162), `GLOSSARY.md` (Attachment/Recording, lines ~32-43), `README.md` |

## Approach
One migration rebuilds `attachment_fts` over two columns. The server pass is renamed
`_attachment_text_pass`, and the `kind = 'audio'` filter is dropped: a transcript only exists on a
recording, and a caption on any attachment is the Journaler's own words. `_snippet` falls back to
a marked transcript *or* caption. Offline search does the same over the mirror. A caption hit
counts as a body hit, exactly as a transcript hit does. Rejected: a third FTS table for captions
(two indexes over one content table, twice the triggers), and adding captions to `entry_fts`
(an external-content table can only index its own content table's columns).

## Implementation Steps
**Model profile:** 1 opus · 4 sonnet · 0 haiku

### Step 1 — Migration: `attachment_fts(transcript, caption)`
**Model:** opus — external-content FTS5 triggers fail silently: a `'delete'` row whose values differ from what was indexed corrupts the index with no error.
New `C:\Users\localuser\dev\evertold\backend\alembic\versions\<new12hex>_add_caption_to_attachment_fts.py`.
Generate the id with `cd backend; uv run alembic revision -m "add caption to attachment_fts"`, then
replace the body. `down_revision` is the head at run time: confirm with `uv run alembic heads`
(today `5d8a3f2e9c71`). Module docstring: why recreate (FTS5 virtual tables have no ADD COLUMN);
reversible; no data change (the closing `'rebuild'` re-indexes every row from `attachment`).
```python
_TRIGGER_NAMES = ["attachment_fts_ai", "attachment_fts_ad", "attachment_fts_au"]

def _create(columns: tuple[str, ...]) -> None:
    cols = ", ".join(columns)
    new_vals = ", ".join(f"new.{c}" for c in columns)
    old_vals = ", ".join(f"old.{c}" for c in columns)
    op.execute(
        f"CREATE VIRTUAL TABLE attachment_fts USING fts5({cols}, "
        "content='attachment', content_rowid='rowid', tokenize='porter unicode61')"
    )
    op.execute(
        f"CREATE TRIGGER attachment_fts_ai AFTER INSERT ON attachment BEGIN "
        f"INSERT INTO attachment_fts(rowid, {cols}) VALUES (new.rowid, {new_vals}); END"
    )
    op.execute(
        f"CREATE TRIGGER attachment_fts_ad AFTER DELETE ON attachment BEGIN "
        f"INSERT INTO attachment_fts(attachment_fts, rowid, {cols}) "
        f"VALUES ('delete', old.rowid, {old_vals}); END"
    )
    op.execute(
        f"CREATE TRIGGER attachment_fts_au AFTER UPDATE OF {cols} ON attachment BEGIN "
        f"INSERT INTO attachment_fts(attachment_fts, rowid, {cols}) "
        f"VALUES ('delete', old.rowid, {old_vals}); "
        f"INSERT INTO attachment_fts(rowid, {cols}) VALUES (new.rowid, {new_vals}); END"
    )
    op.execute("INSERT INTO attachment_fts(attachment_fts) VALUES ('rebuild')")

def _drop() -> None:
    for name in _TRIGGER_NAMES:          # triggers reference the table: drop them first
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    op.execute("DROP TABLE IF EXISTS attachment_fts")

def upgrade() -> None:
    _drop()
    _create(("transcript", "caption"))

def downgrade() -> None:
    _drop()
    _create(("transcript",))
```
Invariants to state in comments:
- The `'delete'` command must pass exactly the values that were indexed, which means **every**
  indexed column from `old.*`. Leaving `caption` out of `_ad`/`_au` corrupts the index silently.
- `AFTER UPDATE OF transcript, caption` re-indexes only when an indexed column changes, so a
  `rev` bump from `touch()` on a sibling write does not churn the index.
- The column names are module constants, never user input, so the f-strings carry no injection
  risk.
- This migration does not touch `attachment` itself, so `test_migration_matches_metadata` is
  unaffected. FTS objects are excluded there (`fts_tables` tuple in `tests/test_migrations.py`).
Update the comment on `transcript` in `backend/src/evertold/models/attachment.py` (lines ~76-79)
to say it is indexed with `caption`, and add the same note on the `caption` column (line ~69-70).

### Step 2 — Server search
**Model:** sonnet — rename + SQL/loop edit with tests as backstop.
`C:\Users\localuser\dev\evertold\backend\src\evertold\search\service.py`
- Rename `_transcript_pass` → `_attachment_text_pass` (and its call at ~128). In the SQL, drop
  `AND a.kind = 'audio'` (keep `a.deleted_at IS NULL`). Rewrite the docstring: it matches a
  recording's words *or* any attachment's caption, a hit is a body hit, the deleted filter is still
  this pass's own job, and it is still blind to the voice switches.
- `_snippet`: iterate `entry.attachments` (live rows, already position-ordered by the
  relationship; if not, sort by `position`). For each, try `attachment.transcript` then
  `attachment.caption`, returning the first `make_snippet(text, highlight_terms)` with marks.
  Remove the `kind != AttachmentKind.audio` guard and the import if it becomes unused. Update the
  docstring ("…a recording's words or a photo's caption…").
- Update the docstring paragraph at ~98-105 that names `_transcript_pass`.
- `backend/src/evertold/search/maintenance.py`: docstring only, to name the new migration
  alongside `5d8a3f2e9c71`.

### Step 3 — Offline search
**Model:** sonnet — small rename in one file.
`C:\Users\localuser\dev\evertold\frontend\src\lib\search\local.ts`: rename `transcriptText` →
`attachmentText`, returning every attachment's transcript (audio) and caption (any kind),
non-empty, joined by `'\n'`, in `position` order. Update both call sites and comments ("Spoken
words and photo captions rank as body words…").

### Step 4 — Tests
**Model:** sonnet — from the Tests table.
Extend `backend/tests/test_search_transcripts.py` (or add `test_search_captions.py` if the
former's module docstring scopes it to transcripts only; the CLAUDE.md test-split rule says split
by subject). Extend `frontend/src/lib/search/local.test.ts`. Search for any existing test asserting
that a photo or caption does **not** match, and invert it deliberately.

### Step 5 — Close-out docs
**Model:** sonnet — doc edits needing judgment about wording.
- `C:\Users\localuser\dev\evertold\docs\FUTURE-IDEAS.md`: delete item 2's text, leaving the gap (the
  file's own "Item numbering" rule). Add new **item 24, "Photo follow-ups"**, under Tier 2 next
  to item 23. It lists keeping the original alongside the ≤3200 px copy if the printed book (item
  3) needs more, server thumbnails and photos in the Viewer feed, a lightbox/zoom, reordering and
  rotating, offline caption edits, and HEIC decode on Chrome/Firefox. Set **"Next item number:
  25."** In item 3, add one sentence saying photos are stored at ≤3200 px JPEG (10.7 in at 300 dpi).
  In item 20, change "when photos/audio arrive" to past tense.
- Grep `backend/src frontend/src` for comments citing FUTURE-IDEAS item 2 / "photos UI" as
  future work, and repoint them to `plans/photos-on-entries/`, or to the `plans/complete/` folder
  if it has been archived by then.
- `docs/ARCHITECTURE.md` `## Attachments`: add a "Photos" paragraph covering client-side
  re-encode (≤3200 px, JPEG 0.9, orientation applied, metadata incl. GPS dropped, so the server
  stays image-library-free), width/height as display-only client metadata, the EXIF date
  suggestion rule (undated memory, > 60 days old, never automatic), and captions in
  `attachment_fts`.
- `GLOSSARY.md`: add **Caption**, the Journaler's words about one Attachment, shown under a photo,
  searchable. Add **Photo**, an image Attachment, re-encoded on the device before upload. Use the
  style of the neighbouring Attachment/Recording entries.
- `README.md`: add photos to the feature list, in the same style as the voice line.

## Tests
| Test name | Setup | Expected |
|---|---|---|
| `test_caption_finds_entry` | published entry with body "a day out", photo attachment captioned "Ruth's wedding"; Viewer with grant searches "wedding" | entry in results; snippet text is the caption with a mark |
| `test_trashed_photo_caption_not_found` | same, then `trash_attachment` | no result |
| `test_caption_edit_reindexes` | caption "picnic" → `set_caption(...,"wedding")` | "wedding" finds it; "picnic" does not |
| `test_caption_respects_visibility` | private entry with captioned photo; Viewer searches | no result |
| `test_transcript_still_found` | existing transcript tests | unchanged pass |
| `test_attachment_fts_upgrade_downgrade` (in `test_migrations.py` style) | migrate to head, insert captioned attachment, `downgrade -1`, `upgrade head` | after each step `INSERT INTO attachment_fts(attachment_fts) VALUES('integrity-check')` succeeds; caption match works at head |
| local: caption matches offline | mirror entry with photo caption "wedding" | `searchMirror(...)` (same call shape as the existing `local.test.ts` cases) for `'wedding'` returns it with a caption snippet |
| local: legacy row without attachments | `attachments` undefined | no throw, body-only behaviour |

## Verification
```powershell
just check-fast
just check-e2e-smoke e2e/search.spec.ts e2e/search-offline.spec.ts e2e/photos.spec.ts
```
Smoke (intent): `just migrate` on a dev database that already has a captioned photo, then
`just rebuild-index` (it must report `attachment_fts` rebuilt without error). Run `just dev-api` +
`just dev-web`, sign in as a Viewer, and search a word that appears only in a photo caption. The
memory is found and the result card shows the caption with the word highlighted. Then
`cd backend; uv run alembic downgrade -1; uv run alembic upgrade head`, and both steps succeed.
