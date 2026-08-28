# Plan: Attachment substrate — Phase 6: Backups, integrity report, docs

## Phase Context

Phase 6 of 6. Phases 1–5 built the blob store, the table, the domain service, the HTTP
surface, the offline mirror's view, and the export/import round trip. The substrate works.

This phase closes the one gap that would otherwise be discovered years later by an elder
opening a memory to a broken image: **Litestream replicates the SQLite database and nothing
else**, so a database-only restore returns every attachment row and no attachment file. This
phase makes that fact explicit in the ops documentation, pins the restic coverage it relies on
with a guard test, and ships an integrity report that turns the gap from silent into visible.
It also lands the remaining documentation the substrate needs.

Run this after `attachment-substrate-phase-05.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

The location chosen in phase 1 — `data/attachments/`, inside `EVERTOLD_DATA_DIR` — means
`ops/backup/restic-backup.sh` already covers attachments: it snapshots `/data` wholesale and
its five `--exclude` flags name `backup-status`, `logs`, `dev-mail`, `pre-migration` and
`checkpoints`, none of which is `attachments`. That coverage is *implicit*, which is exactly
how it gets removed by a future edit adding one more exclude. A guard test makes it explicit.

`ops/litestream.yml` names a single `dbs:` entry pointing at `/data/evertold.db`. Nothing will
ever make it carry files, and it should not be asked to — it is a SQLite replicator. What must
happen instead is that the asymmetry is written down where a person restoring at 2am will read
it, and that a restored instance can be *asked* whether its files came back.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Blob enumeration and verification | `from evertold.attachments import blobs` → `iter_digests`, `exists`, `verify` |
| Blob root | `from evertold.attachments.service import attachment_root` |
| Steward-only admin router | `backend/src/evertold/api/admin.py` (`router = APIRouter(..., dependencies=[Depends(get_current_steward)])`, and `@router.get("/backups/status")` as the closest analogue) |
| Ops read-only service shape | `backend/src/evertold/ops/backup_status.py` (`TargetStatus`, `read_all`, `overall`) |
| Admin schemas | `backend/src/evertold/api/schemas/admin.py` (`BackupStatusOut`) |
| Backup script and its excludes | `ops/backup/restic-backup.sh` |
| Litestream config | `ops/litestream.yml` |
| Compose guard tests | `backend/tests/test_ops_compose.py` |
| Backup docs | `docs/ops/BACKUPS.md` (§1 layers table, §8 "What is NOT backed up"), `docs/ops/RESTORE-DRILL.md` (§5 "Restoring for real") |

## Approach

One small read-only module (`attachments/integrity.py`), one Steward route that reports it, two
guard tests that pin the ops invariants, and a documentation pass. No new dependencies, no
compose change — the whole point of putting blobs under `data/` is that the deployment does not
change.

The integrity report deliberately offers **no delete button**. It names rows whose file is
missing and files with no row; removing an orphaned blob stays a manual, deliberate ops act
while `purge_enabled` is off, matching `jobs/purge.py`'s posture exactly.

## Implementation Steps

**Model profile:** 0 opus · 4 sonnet · 2 haiku — assumes `/implement-plan` runs on Sonnet.
No escalation needed: every step is either a small read-only module with a named test, a guard
test over a file this plan quotes, or documentation.

### Step 1 — The integrity report
**Model:** sonnet — a small read-only module, fully specified, with a named test suite.

Create `backend/src/evertold/attachments/integrity.py`:

```python
"""Do the rows and the files still agree?

This exists because of one asymmetry a family will otherwise meet years later, in the worst
possible way. Litestream replicates `/data/evertold.db` and nothing else, so a database-only
restore — a Litestream restore, or a checkpoint restore into a fresh volume — brings back
every `attachment` row and not one attachment file. Nothing errors. The journal opens, the
words are all there, and the photographs are broken images.

restic is the layer that carries the files (`ops/backup/restic-backup.sh` snapshots `/data`
whole), so a full restore is fine. This module is how a Steward finds out *which* kind of
restore they just did, on the day they do it, instead of finding out from an elder.

Read-only, always. Nothing here deletes a row or a blob: v1 has no hard deletes, and an
orphaned file is harmless — it costs disk and nothing else. Removing one is a deliberate ops
act, not a button.
"""

import logging
from dataclasses import dataclass
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.attachments import blobs
from evertold.models import Attachment

logger = logging.getLogger(__name__)

#: Cap on how many identifiers a report names individually. The counts are always exact; the
#: lists are a sample, because a report that tries to render 50,000 digests is a report nobody
#: can read and a response nobody should build.
MAX_LISTED = 50


@dataclass(frozen=True)
class IntegrityReport:
    attachment_count: int
    #: Distinct digests referenced by at least one row.
    referenced_digest_count: int
    #: Files present in the store, whether referenced or not.
    stored_blob_count: int
    #: Rows whose file is not on disk. Non-zero almost always means a database-only restore.
    missing_count: int
    missing_attachment_ids: list[str]
    #: Files no row points at. Harmless; usually a purged entry or an abandoned upload.
    orphan_count: int
    orphan_digests: list[str]
    #: Only populated when `deep` was asked for: files whose contents no longer hash to their
    #: own name, i.e. bit rot or tampering.
    corrupt_digests: list[str]
    deep: bool

    @property
    def ok(self) -> bool:
        """Every row has its file, and nothing checked was corrupt. Orphans do not count —
        a spare file has never lost anybody a memory."""
        return self.missing_count == 0 and not self.corrupt_digests


def report(session: Session, root: Path | None = None, *, deep: bool = False) -> IntegrityReport:
    """Compare the `attachment` table against the blob store.

    `deep=True` re-hashes every stored file, which is O(bytes) and is meant for the restore
    drill and a manual Steward action — never for a page load.
    """
```

Implementation: `root` defaults to `attachment_root()`; select all `(id, sha256)` pairs
(tombstoned rows included — a trashed attachment's file must still be there for a restore);
build the stored digest set from `blobs.iter_digests(root)`; missing = rows whose digest is not
stored; orphans = stored digests no row references; when `deep`, `blobs.verify` each stored
digest. Log at ERROR when `missing_count` is non-zero, with the sentence about a database-only
restore — an ops fact belongs in the log, not only in a response body.

### Step 2 — The Steward's route
**Model:** sonnet — one route and one schema following `GET /admin/backups/status` exactly.

Add `AttachmentIntegrityOut` to `backend/src/evertold/api/schemas/admin.py`, mirroring
`IntegrityReport`'s fields plus `ok: bool`, and export it from the schemas package.

Add to `backend/src/evertold/api/admin.py`, immediately after `backup_status` so the two sit
together on the Steward's health surface:

```python
@router.get("/attachments/integrity")
def attachment_integrity(
    db: SessionDep, deep: Annotated[bool, Query()] = False
) -> AttachmentIntegrityOut:
    """Whether every attachment row still has its file.

    Lives beside `GET /admin/backups/status` on purpose: this is the question that status
    cannot answer. Litestream's replica being fresh says the database is safe and says nothing
    at all about the photographs, because Litestream replicates the database file and nothing
    else (docs/ops/BACKUPS.md §1). A non-zero `missing_count` after a restore means the restore
    was database-only and the files need to come from the restic snapshot.

    `deep=1` re-hashes every stored file. It is O(bytes) — a Steward action and a restore-drill
    step, never something a page polls.
    """
```

Body: call `integrity.report(db, deep=deep)`, map to the schema, log at INFO with the counts.

### Step 3 — Ops guard tests
**Model:** sonnet — two small tests over files this plan quotes; they are the entire durability of the coverage argument.

Create `backend/tests/test_ops_attachment_backup.py`:

```python
"""Pin the two ops facts the attachment substrate depends on.

Neither is enforced by any code — they are properties of two config files — so they are
exactly the kind of thing a later, reasonable-looking edit removes silently. A family
discovers the loss when they try to restore.
"""
```

Two tests:

- `test_restic_snapshot_does_not_exclude_attachments` — read `ops/backup/restic-backup.sh`,
  assert it contains `restic backup /data` and that no `--exclude` line mentions
  `attachments`. Failure message: adding an attachments exclude means the family's
  photographs have no off-site copy at all, because Litestream does not carry files.
- `test_litestream_config_replicates_only_the_database` — read `ops/litestream.yml`, assert
  its `dbs:` section names `/data/evertold.db` and that the file contains no reference to
  `attachments`. Failure message: if someone adds one, Litestream will not replicate it
  (it is a SQLite replicator) and the config has become misleading; the covering layer is
  restic.

Add to the existing `backend/tests/test_ops_compose.py`: assert `docker-compose.yml`'s `app`
service still mounts `./data:/data` and that no separate attachments volume was introduced —
the substrate's deployment story is "no compose change", and a test is how that stays true.

### Step 4 — `docs/ops/BACKUPS.md`
**Model:** haiku — documentation edits, fully specified below; the prose to write is described sentence by sentence.

Edit `docs/ops/BACKUPS.md`:

**§1, the layers table.** Add a column or a following paragraph making the file/database split
explicit. The paragraph, in the document's existing voice:

> **What each layer actually copies.** Litestream replicates `data/evertold.db` — the SQLite
> database, and nothing else. It has no opinion about `data/attachments/`, and it never will:
> it is a database replicator. restic snapshots the whole `/data` volume, so it carries the
> database *and* every attachment file. The consequence is worth stating plainly, because it
> is invisible until the day it matters: **a Litestream-only restore comes back with every
> photograph and voice recording listed and none of them present.** The rows are in the
> database; the files were never in the replica. The journal opens, the words are all there,
> and the media are broken. If you restore from Litestream alone — or from a checkpoint into a
> fresh volume — you must also restore `data/attachments/` from the most recent restic
> snapshot, and then confirm it with `GET /api/admin/attachments/integrity`.

**New subsection, "Attachments".** Say: blobs live at `data/attachments/`, named by the sha256
of their contents and sharded two levels; they are immutable and never deleted, so a snapshot's
attachment tree only ever grows and restic's deduplicator never re-uploads a file it has seen;
`data/attachments/incoming/` holds momentary partial uploads and being caught mid-write in a
snapshot is harmless, since only a completed file is ever named by its digest. Add the watch
item: the `backup` container is capped at 512 MB and restic's deduplicator is the
memory-hungriest thing in the stack — media will push it, and raising the cap is a deliberate
ops decision to take when the nightly job first reports pressure, not pre-emptively.

**§8, "What is NOT backed up and why".** Add an explicit entry so the omission is impossible to
misread:

> - **`data/attachments` IS backed up** — by restic, not by Litestream. It is named here only
>   because this is the section people check, and its absence from the exclude list is
>   load-bearing rather than accidental. `backend/tests/test_ops_attachment_backup.py` fails if
>   an exclude is ever added.

**Verifying the engines checklist.** Add: `GET /api/admin/attachments/integrity` reports
`missing_count: 0` after standing the stack up.

### Step 5 — `docs/ops/RESTORE-DRILL.md` and `docs/ARCHITECTURE.md`
**Model:** haiku — documentation edits following the sentences below.

**`docs/ops/RESTORE-DRILL.md` §5, "Restoring for real (not a drill)".** Add a step after the
database restore: restore `data/attachments/` from the same restic snapshot, then call
`GET /api/admin/attachments/integrity?deep=1` and require `ok: true` before telling the family
the instance is back. Add one line to §3 "Reading the output" saying a non-zero `missing_count`
means the restore was database-only.

**`docs/ARCHITECTURE.md`.** New `§Attachments` section, placed after the entries/visibility
material, recording — in the document's existing decision-and-reason register — the six
decisions from the strategy index: content-addressed storage under `data/attachments/`;
never-delete blobs and what that means for trash and purge; nested-on-entry sync with no fifth
pull arm and no blob in Dexie; the three body ceilings and which means what; the serve path
composing `visible_entry_filter` with the trashed-attachment clause layered on; and the
export/backup split (media in the zip, restic covers files, Litestream does not). Also add
`attachment` to the deployment/services diagram narrative in §Deploy if the data-volume
contents are enumerated there.

### Step 6 — Remaining docs, config, and the roadmap
**Model:** sonnet — several small files; each edit is named, but they touch the family-facing README and the roadmap and deserve a judgement pass rather than transcription.

- **`.env.example`** — confirm phase 1's `EVERTOLD_MAX_ATTACHMENT_BYTES`, phase 3's
  `EVERTOLD_ATTACHMENT_UPLOADS_PER_HOUR` and an `EVERTOLD_ATTACHMENTS_DIR` entry are all
  present, each with its comment on the line **above** the key (this repo's parsers treat
  everything after `=` as the value). The `attachments_dir` comment must say: leave unset
  unless you have a reason; moving it outside `EVERTOLD_DATA_DIR` takes it out of the restic
  snapshot and out of the compose bind mount, which is how a family ends up with a backup that
  has their words and not their photographs.
- **`README.md`** — one line in whatever section enumerates the data volume's contents, naming
  `data/attachments/` and its backup layer.
- **`docs/FUTURE-IDEAS.md`** — under Tier 1 items 1 and 2, and under item 20 (media offload to
  S3), add a sentence each: the substrate now exists, so voice capture and photos are each a
  UI feature plus a small amount of metadata (`duration_ms` / `width`+`height`, and the
  reserved `transcript` column) rather than a storage design; and item 20 is now a store swap
  behind `attachments/blobs.py` rather than a data-model change, because a content-addressed
  key is the same key in an object store.
- **`docs/ENGINEERING-IMPROVEMENTS.md`** — mark item 9 (this work) done, pointing at
  `plans/complete/<n> - attachment-substrate/` once the folder is archived.
- **`GLOSSARY.md`** — add **Attachment** (a photo or voice recording on an Entry; metadata is a
  row, bytes are a content-addressed blob) and **Blob** (the file itself, named by the sha256 of
  its contents, never deleted), so later plans and commit messages use the terms exactly.

## Tests

| Test | Setup | Expected |
|---|---|---|
| `test_integrity_clean_instance` | Two attachments, both blobs present | `missing_count == 0`, `orphan_count == 0`, `ok is True` |
| `test_integrity_detects_missing_file` | Delete one blob from disk | `missing_count == 1`, that attachment id listed, `ok is False`, ERROR logged |
| `test_integrity_detects_missing_file_for_trashed_row` | Trash the attachment, then delete its blob | Still counted missing — a trashed row's file must survive for the restore window |
| `test_integrity_detects_orphan_blob` | Write a blob with no row | `orphan_count == 1`, digest listed, `ok is True` (an orphan is harmless) |
| `test_integrity_deep_detects_corruption` | Overwrite a blob's bytes in place, `deep=True` | Digest appears in `corrupt_digests`, `ok is False` |
| `test_integrity_shallow_skips_corruption` | Same, `deep=False` | `corrupt_digests == []` and the call does not read file contents |
| `test_integrity_counts_dedupe_correctly` | One blob referenced by two rows | `attachment_count == 2`, `referenced_digest_count == 1`, `stored_blob_count == 1` |
| `test_integrity_lists_are_capped` | `MAX_LISTED + 5` missing rows | `missing_count` is exact; `len(missing_attachment_ids) == MAX_LISTED` |
| `test_integrity_route_requires_steward` | Journaler session | 403/404 per the admin router's existing behaviour |
| `test_integrity_route_reports_missing` | Steward session, one blob deleted | 200 with `missing_count: 1`, `ok: false` |
| `test_restic_snapshot_does_not_exclude_attachments` | Read `ops/backup/restic-backup.sh` | `restic backup /data` present; no `--exclude` mentions `attachments` |
| `test_litestream_config_replicates_only_the_database` | Read `ops/litestream.yml` | `dbs:` names `/data/evertold.db`; no `attachments` reference |
| `test_compose_mounts_data_volume_only` | Read `docker-compose.yml` | `app` mounts `./data:/data`; no separate attachments volume |

## Verification

```powershell
cd backend; uv run pytest tests/test_attachment_integrity.py tests/test_ops_attachment_backup.py tests/test_ops_compose.py -x -q
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
cd frontend; npm run lint; npm run check; npm run test
```

Then the whole substrate's end-to-end verification from
`plans/attachment-substrate/strategy-attachment-substrate.md` §End-to-end verification, plus
the one check this phase exists for:

1. `just prod-up` (or a dev stack), upload a photo, confirm
   `GET /api/admin/attachments/integrity` reports `missing_count: 0`.
2. Simulate a database-only restore: stop the stack, move `data/attachments/` aside, start it
   again, and confirm the integrity route reports the missing files and the entry's blob route
   answers 404 with the plain-language message rather than a 500. Move the directory back and
   confirm the report returns to `ok: true`.
