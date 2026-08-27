# Plan: Attachment substrate — Phase 1: Blob store + attachment table

## Phase Context

Phase 1 of 6. Nothing exists yet: entries are text-only and the data volume holds only the
database, `instance_id`, logs and operational directories.

This phase adds the two foundations everything else composes: a content-addressed blob store
on the data volume, and the `attachment` table with its migration. No HTTP surface, no service
layer, no sync — those are phases 2–4.

Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `plans/attachment-substrate/strategy-attachment-substrate.md` for the decisions behind
content-addressing, the never-delete rule, and the directory location.

## Context

`docs/FUTURE-IDEAS.md` Tier-1 items 1–3 all need bytes that are not text. Naming them by their
sha256 makes a blob immutable, self-verifying, and deduplicated, and it means no file is ever
renamed when an entry is trashed, restored or conflict-copied. Putting the store under
`EVERTOLD_DATA_DIR` means the existing `./data:/data` bind mount and the existing restic
snapshot already cover it with no ops change.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Settings + the "blank env var is unset" validator pattern | `backend/src/evertold/config.py` (`checkpoint_dir` / `checkpoint_root`, `_blank_checkpoint_dir_is_unset`) |
| Write-to-unique-temp-then-`replace()`, and its Windows caveat | `backend/src/evertold/datadir_file.py::DataDirFile.read` |
| Syncable-row columns | `from evertold.models.base import Base, SyncMixin, enum_type` |
| Model + explicitly-named-index pattern | `backend/src/evertold/models/reaction.py` |
| Migration template | `backend/alembic/versions/f1d74718b35f_add_reaction.py` |
| Deliberately-scoped read-only relationship | `backend/src/evertold/models/entry.py::Entry.answered_prompt` |
| Migration drift + round-trip tests | `backend/tests/test_migrations.py::test_migration_matches_metadata`, `::test_downgrade_then_upgrade_round_trips` |

Current alembic head is `9c1e5b7a3d20` (`hash_person_unsubscribe_token`). The new migration's
`down_revision` is that value.

## Approach

Two new files and three edits. `attachments/blobs.py` is a pure filesystem module that knows
nothing about SQLAlchemy or FastAPI: it hashes a stream into a temp file under
`attachments/incoming/`, then moves it to its sharded final path. `models/attachment.py` is an
ordinary `SyncMixin` table. `Entry.attachments` is a read-only `selectin` relationship whose
join condition filters tombstones, so the wire only ever carries live attachments — the
decision that lets phase 4 skip an entire sync arm. The migration is hand-written from the
reaction template with every index named.

The one non-obvious safety rule lives in `blobs.py`: a sha256 that does not match
`\A[0-9a-f]{64}\Z` is never turned into a path. Path traversal is not sanitised away, it is
made unrepresentable — the same posture `importer/reader.py` takes with member names.

## Implementation Steps

**Model profile:** 1 opus · 4 sonnet · 2 haiku — assumes `/implement-plan` runs on Sonnet;
`opus` steps escalate to a subagent.

### Step 1 — Config: attachment directory and size ceiling
**Model:** sonnet — additive settings following an in-file pattern exactly.

Edit `backend/src/evertold/config.py`.

Add after the `checkpoint_dir` field (keep the comment-above-the-field style):

```python
    # Where attachment blobs live. Defaults to an `attachments/` directory inside data_dir,
    # which puts them on the same volume as the database (so the temp-then-rename that lands
    # a blob is atomic), inside the NAS bind mount, and — the load-bearing part — inside the
    # tree `ops/backup/restic-backup.sh` already snapshots. Litestream replicates the
    # database file ONLY and will never carry these; see docs/ops/BACKUPS.md.
    attachments_dir: Path | None = None
```

Add after the `max_upload_bytes` field:

```python
    # Per-file ceiling for one attachment upload, in bytes. Its own setting rather than a
    # reuse of either neighbour: max_request_bytes (1 MiB) cannot hold a phone photo, and
    # max_upload_bytes means "a whole family's archive coming back in" — letting that become
    # the per-photo limit would be an accident, not a decision. 32 MiB holds a high-resolution
    # scan or several minutes of compressed audio.
    max_attachment_bytes: int = Field(default=33_554_432, ge=1_024, le=1_073_741_824)
```

Add the property beside `checkpoint_root`:

```python
    @property
    def attachment_root(self) -> Path:
        if self.attachments_dir is not None:
            return self.attachments_dir
        return self.data_dir / "attachments"
```

Add the blank-value validator beside `_blank_checkpoint_dir_is_unset`, same body and docstring
shape, named `_blank_attachments_dir_is_unset`, decorated
`@field_validator("attachments_dir", mode="before")`.

### Step 2 — The content-addressed blob store
**Model:** sonnet — a self-contained new module, fully specified below.

Create `backend/src/evertold/attachments/__init__.py` containing only a module docstring
(phase 2 fills in the re-exports).

Create `backend/src/evertold/attachments/blobs.py`:

```python
"""The content-addressed blob store: files named by the sha256 of their own contents.

Immutability is the whole design. A blob's name IS its hash, so it can never change under a
row that points at it, it never needs renaming when an entry is trashed or restored or
conflict-copied, and the same photo attached to two entries is stored once.

**No function here ever deletes a blob**, and none should ever be added. v1 has no hard
deletes (CLAUDE.md, "memories are sacred"); `jobs/purge.py` may one day delete attachment
*rows* so an expired entry can go, and the files it orphans stay on disk on purpose. The only
thing this module ever unlinks is its own temp spool.

`incoming/` holds partial writes. It sits inside the store rather than in the system temp
directory so the final move is a same-volume rename — atomic — exactly as
`checkpoint_dir` is placed beside the database for the same reason.
"""

import hashlib
import logging
import re
import shutil
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

logger = logging.getLogger(__name__)

#: Lowercase hex, exactly 64 characters. A value that does not match is never turned into a
#: path — traversal is not sanitised here, it is unrepresentable, the same posture
#: `importer/reader.py` takes with archive member names.
_SHA256_RE = re.compile(r"\A[0-9a-f]{64}\Z")

INCOMING_DIRNAME = "incoming"

#: Chunk size for hashing and copying. 64 KiB is the usual sweet spot for a NAS spindle and
#: keeps peak memory per concurrent upload trivial.
CHUNK_BYTES = 64 * 1024


class BlobError(Exception):
    """Something is wrong with a blob or the name given for one."""


class BlobTooLargeError(BlobError):
    """The stream exceeded the byte budget it was given."""


class BlobMissingError(BlobError):
    """A blob this instance has a row for is not on disk.

    Almost always means a database-only restore: Litestream replicates the SQLite file and
    nothing else, so a Litestream restore brings back every row and no file. See
    docs/ops/BACKUPS.md and `attachments/integrity.py`.
    """


@dataclass(frozen=True)
class BlobRef:
    """A stored blob: what it is called and how big it is."""

    sha256: str
    size_bytes: int
    #: False when an identical blob was already present, so the caller can log a dedupe.
    created: bool


def is_valid_digest(sha256: str) -> bool:
    return bool(_SHA256_RE.match(sha256))


def blob_path(root: Path, sha256: str) -> Path:
    """Where a blob with this digest lives: `root/ab/cd/abcd…`.

    Two levels of two hex characters: 65,536 leaf directories, so even an implausibly
    prolific family keeps every directory listing small on a NAS filesystem.
    """
    if not is_valid_digest(sha256):
        raise BlobError("That is not a valid content hash.")
    return root / sha256[:2] / sha256[2:4] / sha256


def put_stream(root: Path, chunks: Iterable[bytes], *, max_bytes: int) -> BlobRef:
    """Hash `chunks` into the store, returning where they landed.

    The stream is written to a unique temp file under `incoming/` while being hashed, then
    moved into place. Nothing is buffered in memory beyond one chunk, so a 32 MiB upload
    costs 64 KiB of RAM rather than 32 MiB — which is what keeps several concurrent uploads
    inside the container's 1 GB limit.

    `max_bytes` is enforced while reading, not from a declared length: a declared size is
    metadata a caller controls, and the middleware ceiling it has already passed is a
    different (looser) number.
    """
    incoming = root / INCOMING_DIRNAME
    incoming.mkdir(parents=True, exist_ok=True)

    digest = hashlib.sha256()
    size = 0
    with NamedTemporaryFile(dir=incoming, prefix="blob.", suffix=".tmp", delete=False) as handle:
        tmp = Path(handle.name)
        try:
            for chunk in chunks:
                size += len(chunk)
                if size > max_bytes:
                    raise BlobTooLargeError("That file is too big for us to take.")
                digest.update(chunk)
                handle.write(chunk)
        except BaseException:
            handle.close()
            tmp.unlink(missing_ok=True)
            raise

    if size == 0:
        tmp.unlink(missing_ok=True)
        raise BlobError("That file is empty.")

    sha256 = digest.hexdigest()
    final = blob_path(root, sha256)
    final.parent.mkdir(parents=True, exist_ok=True)

    if final.exists():
        # Dedupe: the bytes are already here, by definition identical. Drop the spool and
        # keep the existing file — never replace it, because another request may have it
        # open for reading and Windows refuses a replace over an open file.
        tmp.unlink(missing_ok=True)
        return BlobRef(sha256=sha256, size_bytes=size, created=False)

    try:
        tmp.replace(final)
    except OSError:
        # Lost a race with a concurrent writer of the same content. Identical bytes, so
        # whoever won is correct; drop the spool rather than fight for it.
        if final.exists():
            tmp.unlink(missing_ok=True)
            return BlobRef(sha256=sha256, size_bytes=size, created=False)
        tmp.unlink(missing_ok=True)
        raise

    return BlobRef(sha256=sha256, size_bytes=size, created=True)


def put_bytes(root: Path, payload: bytes, *, max_bytes: int) -> BlobRef:
    """`put_stream` for a caller that already holds the whole value (tests, small imports)."""
    return put_stream(root, [payload], max_bytes=max_bytes)


def resolve(root: Path, sha256: str) -> Path:
    """The path of an existing blob, or `BlobMissingError`."""
    path = blob_path(root, sha256)
    if not path.is_file():
        raise BlobMissingError("We couldn't find the file for that attachment.")
    return path


def exists(root: Path, sha256: str) -> bool:
    return is_valid_digest(sha256) and blob_path(root, sha256).is_file()


def verify(root: Path, sha256: str) -> bool:
    """Re-hash a stored blob and compare. The integrity report's workhorse."""
    try:
        path = resolve(root, sha256)
    except BlobMissingError:
        return False
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest() == sha256


def iter_digests(root: Path) -> Iterator[str]:
    """Every blob in the store, by digest. Skips `incoming/` and anything misnamed."""
    if not root.is_dir():
        return
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if INCOMING_DIRNAME in path.parts:
            continue
        if is_valid_digest(path.name):
            yield path.name


def copy_into(root: Path, sha256: str, target: Path) -> None:
    """Copy a stored blob out to `target` (the export writer's escape hatch)."""
    shutil.copyfile(resolve(root, sha256), target)
```

### Step 3 — The `Attachment` model
**Model:** sonnet — a new model file closely modelled on `models/reaction.py`.

Create `backend/src/evertold/models/attachment.py`:

```python
"""Attachment domain: one file hanging off one entry.

The row is metadata only. The bytes live in the content-addressed store
(`evertold/attachments/blobs.py`) under `sha256`, which several rows may legitimately share —
the same photo attached to two entries, or an archive re-imported over rows that already have
it. That is why `sha256` is indexed but not unique, and why deleting a row never implies
deleting a file.
"""

from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from evertold.models.base import Base, SyncMixin, enum_type


class AttachmentKind(StrEnum):
    photo = "photo"
    audio = "audio"


class Attachment(SyncMixin, Base):
    """One photo or one voice recording, attached to one entry.

    A `SyncMixin` row even though `sync/service.py::pull` never pages it directly: the mixin's
    `created_at`/`updated_at`/`deleted_at` are exactly the columns this needs, and every write
    here calls `sync/revision.py::touch` on the parent *entry* so the entry's `rev` is what
    moves a client's cursor. `Attachment.rev` is therefore stamped and currently unread —
    deliberate headroom if attachments ever need their own pull arm, not an oversight.
    """

    __tablename__ = "attachment"
    # Index names are spelled explicitly to match the migration's `create_index` calls, which
    # `test_migrations.py::test_migration_matches_metadata` compares by name (same reason as
    # `models/reaction.py`).
    __table_args__ = (
        sa.Index("ix_attachment_entry_position", "entry_id", "position", "created_at"),
        CheckConstraint("size_bytes > 0", name="attachment_size_positive"),
        CheckConstraint("length(sha256) = 64", name="attachment_sha256_len"),
    )

    entry_id: Mapped[str] = mapped_column(ForeignKey("entry.id"), nullable=False, index=True)
    kind: Mapped[AttachmentKind] = mapped_column(enum_type(AttachmentKind), nullable=False)
    # Indexed but NOT unique: content-addressing means several rows share one blob on purpose.
    # The index is what makes the integrity report and the export's media-member set cheap.
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # The *sniffed* type, never the one the client declared — see `attachments/mime.py`.
    mime: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # What the file was called on the device it came from. Shown when offering a download and
    # kept in the export; never used to build a path.
    original_filename: Mapped[str | None] = mapped_column(String(255))
    # A photo caption, or a title for a voice note. The elder's own words about the file.
    caption: Mapped[str | None] = mapped_column(String(2000))
    # Ordering within one entry. Ties break on created_at, per the index above.
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    # Reserved for FUTURE-IDEAS item 1 (voice capture). The column lives in the substrate so
    # the transcription feature is a writer rather than a migration; nothing populates it
    # today, and nothing indexes it — adding it to the FTS triggers is a deliberate later
    # decision, not something to slip in.
    transcript: Mapped[str | None] = mapped_column(Text)
```

### Step 4 — Export the model and hang it off `Entry`
**Model:** opus — this relationship's join condition is the entire sync-withdrawal story for phase 4; getting it wrong leaks a trashed attachment's filename to a Viewer with no test failing.

Two edits, both in `backend/src/evertold/models/`.

**4a.** `backend/src/evertold/models/__init__.py`: add
`from evertold.models.attachment import Attachment, AttachmentKind` in alphabetical position
(before the `entry` import), and add `"Attachment"` and `"AttachmentKind"` to `__all__` in
sorted position (`__all__` in this file is sorted; both go before `"Audience"`).

**4b.** `backend/src/evertold/models/entry.py`: add a relationship to the `Entry` class, after
the `answered_prompt` relationship and before `conflict_of_entry_id`. Add
`from typing import TYPE_CHECKING` usage for `Attachment` (the file already has a
`TYPE_CHECKING` block importing `Prompt`; add
`from evertold.models.attachment import Attachment` to it).

```python
    # Live attachments only. The `deleted_at IS NULL` leg in the join is load-bearing and is
    # the reason attachments need no sync arm of their own: `api/schemas/entries.py::EntryOut`
    # serialises this collection, so a trashed attachment simply stops appearing in the
    # entry's array, the client's `bulkPut` of the entry replaces that array wholesale, and
    # the disappearance IS the tombstone. Sending tombstoned rows instead would mean either a
    # fifth `pull` arm with its own tombstone list, or leaking a removed photo's filename to
    # every Viewer of the entry.
    #
    # `viewonly` because `attachments/service.py` owns every write and calls
    # `sync/revision.py::touch(entry)` itself; `selectin` so a 200-entry pull page costs one
    # extra query rather than 200. A string `primaryjoin` is evaluated lazily against the
    # class registry, so no runtime import of Attachment is needed — same pattern as
    # `answered_prompt` above.
    attachments: Mapped[list["Attachment"]] = relationship(
        "Attachment",
        primaryjoin="and_(Attachment.entry_id == Entry.id, Attachment.deleted_at.is_(None))",
        order_by="(Attachment.position, Attachment.created_at)",
        viewonly=True,
        lazy="selectin",
    )
```

Guard for the implementer: do **not** add `cascade="all, delete-orphan"`. `jobs/purge.py`
deletes attachment rows explicitly in phase 2 and must remain the only path that ever does.

### Step 5 — The migration
**Model:** opus — Alembic on SQLite is a known silent-failure surface in this codebase (no `ADD COLUMN NOT NULL` without a server default; `test_migrations.py` compares index names; the downgrade must round-trip).

Create `backend/alembic/versions/<new_hex>_add_attachment.py`, where `<new_hex>` is a fresh
12-character hex revision id you choose (the file's `revision:` value must equal the filename
prefix). `down_revision` is `"9c1e5b7a3d20"` — the current head
(`9c1e5b7a3d20_hash_person_unsubscribe_token.py`); confirm nothing newer has landed before
writing, by checking which revision id in `backend/alembic/versions/` is named by no other
file's `down_revision`.

Model the file exactly on `backend/alembic/versions/f1d74718b35f_add_reaction.py`, including
the docstring-explains-the-decision style. Contents:

```python
def upgrade() -> None:
    op.create_table(
        "attachment",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("entry_id", sa.String(length=36), nullable=False),
        sa.Column(
            "kind",
            sa.Enum("photo", "audio", name="attachmentkind", native_enum=False,
                    create_constraint=True),
            nullable=False,
        ),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("mime", sa.String(length=128), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=True),
        sa.Column("caption", sa.String(length=2000), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("transcript", sa.Text(), nullable=True),
        sa.Column("rev", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("size_bytes > 0", name="attachment_size_positive"),
        sa.CheckConstraint("length(sha256) = 64", name="attachment_sha256_len"),
        sa.ForeignKeyConstraint(["entry_id"], ["entry.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_attachment_entry_id"), "attachment", ["entry_id"], unique=False)
    op.create_index(op.f("ix_attachment_sha256"), "attachment", ["sha256"], unique=False)
    op.create_index(op.f("ix_attachment_rev"), "attachment", ["rev"], unique=False)
    op.create_index(
        "ix_attachment_entry_position",
        "attachment",
        ["entry_id", "position", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_attachment_entry_position", table_name="attachment")
    op.drop_index(op.f("ix_attachment_rev"), table_name="attachment")
    op.drop_index(op.f("ix_attachment_sha256"), table_name="attachment")
    op.drop_index(op.f("ix_attachment_entry_id"), table_name="attachment")
    op.drop_table("attachment")
```

Two things to check before declaring this step done, both of which fail silently otherwise:

1. Run `test_migration_matches_metadata` — it compares the migrated schema against
   `Base.metadata`, index names included. If the enum CHECK constraint's autogenerated name
   differs from the model's, reconcile by matching what `enum_type(AttachmentKind)` produces
   (`native_enum=False, create_constraint=True`), not by loosening the test.
2. The downgrade drops the table, so a round trip through
   `test_downgrade_then_upgrade_round_trips_with_real_rows` loses attachment rows the way
   dropping any new table does. That is correct and matches `add_reaction`; it does **not**
   need a refuse-with-rows guard like the template-state migration, because the downgrade
   target predates the feature entirely.

### Step 6 — Test fixtures
**Model:** haiku — mechanical additions to an existing factory module, verified by the tests in step 7.

Edit `backend/tests/factories.py`. Add, following the shape of the existing `make_entry`:

```python
def make_attachment(
    session: Session,
    entry: Entry,
    *,
    kind: AttachmentKind = AttachmentKind.photo,
    sha256: str = "a" * 64,
    mime: str = "image/jpeg",
    size_bytes: int = 1024,
    original_filename: str | None = "photo.jpg",
    caption: str | None = None,
    position: int = 0,
) -> Attachment:
    """An attachment row. The blob is NOT written — tests that need one call
    `blobs.put_bytes` themselves, so a metadata-only test never touches the filesystem."""
```

with the corresponding `from evertold.models import Attachment, AttachmentKind` import,
`session.add(...)`, `session.flush()`, `return attachment`.

Also add a `blob_root` fixture to `backend/tests/conftest.py` returning
`get_settings().attachment_root` with `mkdir(parents=True, exist_ok=True)` — match how the
existing conftest points `data_dir` at a per-test temp directory, so attachment tests inherit
the same isolation and no test writes into the repository's real `data/`.

### Step 7 — Tests
**Model:** haiku — bodies transcribed from the Tests table below; ruff plus the assertions themselves are the verifier.

Create `backend/tests/test_attachment_blobs.py` and `backend/tests/test_attachment_model.py`
covering the table below.

## Tests

| Test | Setup | Expected |
|---|---|---|
| `test_put_stream_lands_at_sharded_path` | `put_bytes(root, b"hello", max_bytes=1024)` | Returns `BlobRef` whose `sha256` is `hashlib.sha256(b"hello").hexdigest()`, `size_bytes == 5`, `created is True`; `root/<h[:2]>/<h[2:4]>/<h>` is a file with those bytes |
| `test_put_stream_dedupes_identical_content` | `put_bytes` the same payload twice | Second call returns `created is False`, same digest; exactly one file exists under `root` per `iter_digests` |
| `test_put_stream_rejects_over_budget_and_leaves_no_spool` | `put_stream(root, [b"x" * 100], max_bytes=50)` | Raises `BlobTooLargeError`; `list((root / "incoming").iterdir()) == []` |
| `test_put_stream_rejects_empty` | `put_bytes(root, b"", max_bytes=1024)` | Raises `BlobError`; no file created |
| `test_put_stream_cleans_spool_when_source_raises` | `put_stream` over a generator that yields one chunk then raises `RuntimeError` | `RuntimeError` propagates; `incoming/` is empty |
| `test_blob_path_rejects_traversal` | `blob_path(root, "../../etc/passwd")`, `blob_path(root, "A" * 64)` (uppercase), `blob_path(root, "abc")` | Each raises `BlobError` |
| `test_verify_detects_corruption` | Store a blob, then overwrite the file with different bytes | `verify(root, sha) is False`; an untouched blob returns `True` |
| `test_resolve_missing_blob` | `resolve(root, "b" * 64)` on an empty store | Raises `BlobMissingError` |
| `test_iter_digests_skips_incoming_and_strays` | Store one blob; also create `incoming/blob.x.tmp` and `root/ab/cd/not-a-hash` | `list(iter_digests(root)) == [that one digest]` |
| `test_attachment_root_defaults_inside_data_dir` | Settings with `data_dir=tmp`, `attachments_dir` unset | `attachment_root == tmp / "attachments"` |
| `test_blank_attachments_dir_env_is_unset` | `EVERTOLD_ATTACHMENTS_DIR=""` | `attachments_dir is None`, `attachment_root == data_dir / "attachments"` |
| `test_entry_attachments_excludes_tombstoned` | Entry with two attachments; `soft_delete` one; `session.expire_all()` | `entry.attachments` has length 1 and holds the live one |
| `test_entry_attachments_ordered_by_position` | Three attachments with `position` 2, 0, 1 | `[a.position for a in entry.attachments] == [0, 1, 2]` |
| `test_attachment_rejects_zero_size` | `make_attachment(..., size_bytes=0)` then `session.flush()` | Raises `IntegrityError` (the `attachment_size_positive` CHECK) |
| `test_attachment_write_stamps_rev` | Create an attachment, flush | `attachment.rev > 0` and `updated_at` is aware-UTC |

Migration coverage goes in the existing `backend/tests/test_migrations.py`, which already runs
`test_migration_matches_metadata`, `test_upgrade_creates_all_tables` and
`test_downgrade_then_upgrade_round_trips` against every table — no new test needed there
beyond confirming those pass.

## Verification

```powershell
cd backend; uv run pytest tests/test_attachment_blobs.py tests/test_attachment_model.py tests/test_migrations.py -x -q
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
```

Manual smoke test (from `backend/`):

```powershell
uv run python -c "from pathlib import Path; from evertold.attachments import blobs; r = Path('.smoke'); print(blobs.put_bytes(r, b'hello', max_bytes=1024)); print(blobs.verify(r, blobs.put_bytes(r, b'hello', max_bytes=1024).sha256))"
```

Then delete `.smoke/`.
