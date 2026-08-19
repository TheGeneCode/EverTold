"""Named, restorable snapshots of the whole database, for testing.

A checkpoint is a directory `<checkpoint_root>/<name>/` holding `db.sqlite` (a verified
`sqlite3.Connection.backup()` copy) and `meta.json`. `save` follows `ops/prebackup.make_backup`'s
body rather than inventing a second snapshot path: `.backup()` and not `shutil.copy`, because WAL
pages that have not been checkpointed live in `-wal` and a plain file copy silently omits recent
writes; the integrity check runs against the copy, not the source; a failed copy is preserved as
evidence rather than deleted.

`restore` is the dangerous half and carries two independent guards. The first is opt-in: a
`.testing-instance` marker, written only by `enable_testing_instance()`, without which restore
refuses. The second is unconditional: before overwriting anything, restore takes its own
auto-checkpoint of the current database under a reserved `_pre-restore-<ts>` name that the public
name regex cannot produce, so no invocation of this module -- not even with `force=True` -- can
make state unrecoverable.

Restoring an older checkpoint runs `upgrade_to_head()` afterwards, the same forward path
`ops/migrate.py` already exercises on every boot. Restoring a checkpoint whose schema revision
the current code has never heard of is a hard refusal: the only way to serve it would be a
downgrade, and `docs/ops/UPDATE.md` #8 states plainly that downgrades are not a supported path.
"""

import logging
import re
import shutil
import socket
import sqlite3
import subprocess
from pathlib import Path
from uuid import uuid4

from alembic.script import ScriptDirectory

from evertold import db
from evertold.checkpoint.meta import (
    DB_FILENAME,
    META_FILENAME,
    CheckpointCorruptError,
    CheckpointError,
    CheckpointMeta,
    count_rows,
    read_meta,
    sha256_file,
    write_meta,
)
from evertold.config import get_settings
from evertold.migrations import alembic_config, upgrade_to_head
from evertold.models.base import utcnow
from evertold.ops.prebackup import current_revision, integrity_check

logger = logging.getLogger(__name__)


class CheckpointNotFoundError(CheckpointError):
    """No checkpoint exists under the given name."""


class CheckpointExistsError(CheckpointError):
    """A checkpoint already exists under the given name and `overwrite` was not set."""


class RefusedToRestoreError(CheckpointError):
    """Restore refused by a guard (marker, schema revision) -- not a corruption finding."""


class InvalidCheckpointNameError(CheckpointError):
    """A checkpoint name does not satisfy `NAME_RE`."""


#: Public names. The leading character rules `_` out by construction, which is what reserves
#: the `_pre-restore-*` and `_replaced-*` namespaces for this module's own bookkeeping.
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
AUTO_RESTORE_PREFIX = "_pre-restore-"
REPLACED_PREFIX = "_replaced-"
TESTING_MARKER_FILENAME = ".testing-instance"
AUTO_KEEP = 5


def _stamp() -> str:
    """`YYYYMMDD-HHMMSS`, used by every internal name so they sort lexicographically."""
    return utcnow().strftime("%Y%m%d-%H%M%S")


def _git_commit() -> str | None:
    """The current commit, or `None` if `git` is unavailable, fails, or times out.

    In the container there is no git checkout, and that is normal -- never let this be the
    reason a checkpoint save fails.
    """
    backend_dir = Path(__file__).resolve().parents[3]
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=backend_dir,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def validate_name(name: str) -> str:
    """Return `name` unchanged, or raise `InvalidCheckpointNameError` naming the rule."""
    message = (
        f"Invalid checkpoint name {name!r}: must use lowercase letters, digits, '.', '-' and "
        "'_', starting with a letter or digit, 64 characters max."
    )
    # `.` and `..` already fail NAME_RE (it requires a leading alnum), but checked explicitly
    # here because the error message matters more than the redundancy.
    if name in (".", ".."):
        raise InvalidCheckpointNameError(message)
    if not NAME_RE.match(name):
        raise InvalidCheckpointNameError(message)
    return name


def checkpoint_root() -> Path:
    root = get_settings().checkpoint_root
    root.mkdir(parents=True, exist_ok=True)
    return root


def checkpoint_path(name: str) -> Path:
    return checkpoint_root() / validate_name(name)


def testing_marker_path() -> Path:
    return get_settings().data_dir / TESTING_MARKER_FILENAME


def is_testing_instance() -> bool:
    return testing_marker_path().exists()


def enable_testing_instance() -> Path:
    """Mark this instance as safe to restore into. Idempotent."""
    path = testing_marker_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("created by evertold.checkpoint\n", encoding="utf-8")
    return path


def disable_testing_instance() -> None:
    testing_marker_path().unlink(missing_ok=True)


def list_checkpoints(*, include_internal: bool = False) -> list[CheckpointMeta]:
    """All checkpoints, newest first. A corrupt `meta.json` is skipped with a warning, not
    raised -- one bad checkpoint must not make `list` unusable."""
    metas: list[CheckpointMeta] = []
    for entry in checkpoint_root().iterdir():
        if not entry.is_dir():
            continue
        if not include_internal and entry.name.startswith(("_", ".")):
            continue
        try:
            metas.append(read_meta(entry))
        except (CheckpointCorruptError, OSError):
            logger.warning("Skipping unreadable checkpoint at %s", entry, exc_info=True)
    metas.sort(key=lambda meta: meta.created_at, reverse=True)
    return metas


def _snapshot_into(dest_name: str, *, note: str | None) -> CheckpointMeta:
    """Build a verified snapshot in a staging directory and move it into place as `dest_name`
    under `checkpoint_root()`. Shared by `save`'s normal path and `restore`'s mandatory
    pre-restore auto-checkpoint, so the staging-and-rename dance is written once.

    Everything is built under a `.staging-*` directory (skipped by `list_checkpoints`) and
    moved into place last, so an interrupted save never produces a half-written checkpoint
    under a real name.
    """
    root = checkpoint_root()
    db_path = get_settings().data_dir / "evertold.db"
    staging = root / f".staging-{uuid4().hex}"
    staging.mkdir()

    db_dest = staging / DB_FILENAME
    source = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    target = sqlite3.connect(db_dest)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()

    ok, detail = integrity_check(db_dest)
    if not ok:
        # The copy is preserved as evidence rather than deleted -- see the module docstring's
        # third principle, carried over from ops/prebackup.py.
        failed = root / f"{dest_name}.failed-{_stamp()}"
        staging.replace(failed)
        logger.error("Checkpoint snapshot of %s failed its integrity check: %s", dest_name, detail)
        raise CheckpointError(
            f"The snapshot for {dest_name!r} failed its own integrity check ({detail}); "
            f"preserved at {failed} for inspection."
        )

    meta = CheckpointMeta(
        name=dest_name,
        created_at=utcnow(),
        schema_revision=current_revision(db_dest),
        sha256=sha256_file(db_dest),
        db_bytes=db_dest.stat().st_size,
        counts=count_rows(db_dest),
        note=note,
        source_host=socket.gethostname(),
        git_commit=_git_commit(),
    )
    write_meta(staging, meta)

    dest = root / dest_name
    if dest.exists():
        # An overwrite renames the old checkpoint aside rather than deleting it; the replaced
        # copies are pruned by prune_internal(). Only reached after a successful snapshot, so
        # a failed save above never displaces the checkpoint it was trying to replace.
        dest.replace(root / f"{REPLACED_PREFIX}{dest_name}-{_stamp()}")
    staging.replace(dest)
    return meta


def save(name: str, *, note: str | None = None, overwrite: bool = False) -> CheckpointMeta:
    validate_name(name)
    db_path = get_settings().data_dir / "evertold.db"
    if not db_path.exists():
        raise CheckpointError(f"No database at {db_path} to checkpoint.")
    dest = checkpoint_path(name)
    if dest.exists() and not overwrite:
        raise CheckpointExistsError(
            f"Checkpoint {name!r} already exists; pass overwrite=True (--overwrite) to replace it."
        )
    meta = _snapshot_into(name, note=note)
    prune_internal()
    logger.info(
        "Saved checkpoint %s (%d bytes, revision %s)", name, meta.db_bytes, meta.schema_revision
    )
    return meta


def prune_internal(keep: int = AUTO_KEEP) -> list[Path]:
    """Keep the `keep` newest of each internal prefix, independently, and delete the rest.

    Not `ops/prebackup.prune()`: that prunes files by `mtime`; these are directories keyed by
    a name-embedded, lexicographically sortable timestamp.
    """
    root = checkpoint_root()
    removed: list[Path] = []
    for prefix in (AUTO_RESTORE_PREFIX, REPLACED_PREFIX):
        candidates = sorted(p for p in root.iterdir() if p.is_dir() and p.name.startswith(prefix))
        doomed = candidates[: max(len(candidates) - keep, 0)]
        for path in doomed:
            shutil.rmtree(path)
            removed.append(path)
    if removed:
        logger.info("Pruned %d internal checkpoint(s)", len(removed))
    return removed


def restore(name: str, *, force: bool = False, migrate: bool = True) -> CheckpointMeta:
    path = checkpoint_path(name)
    if not path.is_dir() or not (path / META_FILENAME).exists():
        available = ", ".join(m.name for m in list_checkpoints()) or "none"
        raise CheckpointNotFoundError(f"No checkpoint named {name!r}. Available: {available}.")

    meta = read_meta(path)
    snapshot = path / DB_FILENAME
    if not snapshot.exists():
        raise CheckpointCorruptError(f"Checkpoint {name!r} is missing its {DB_FILENAME}.")

    # Verify before trusting, cheapest and most specific first.
    if sha256_file(snapshot) != meta.sha256:
        raise CheckpointCorruptError(
            f"Checkpoint {name!r}: the snapshot does not match its recorded digest; it was "
            "modified or the transfer truncated it."
        )
    ok, detail = integrity_check(snapshot)
    if not ok:
        raise CheckpointCorruptError(f"Checkpoint {name!r} failed its integrity check: {detail}")

    # Schema guard: never bypassed by force. Serving a checkpoint from newer code would need a
    # downgrade, which this project does not support (docs/ops/UPDATE.md #8).
    known_revisions = {
        rev.revision for rev in ScriptDirectory.from_config(alembic_config()).walk_revisions()
    }
    if meta.schema_revision is not None and meta.schema_revision not in known_revisions:
        raise RefusedToRestoreError(
            f"Checkpoint {name!r} was taken at schema revision {meta.schema_revision!r}, which "
            "this build does not know. Restoring it would require a downgrade, which this "
            "project does not support (docs/ops/UPDATE.md #8). --force does not bypass this."
        )

    # Marker guard: `force` bypasses this one.
    if not is_testing_instance() and not force:
        raise RefusedToRestoreError(
            f"{get_settings().data_dir} has no {TESTING_MARKER_FILENAME} marker and does not "
            "look like a testing instance. Run `checkpoint enable` if it is one, or pass "
            "--force if you really mean it."
        )

    db_path = get_settings().data_dir / "evertold.db"

    # Always take an auto-checkpoint of the current state before anything is overwritten,
    # regardless of `force`. If this fails, abort and re-raise -- a restore that cannot be
    # undone is not one this module performs.
    auto_name: str | None = None
    if db_path.exists():
        auto_name = f"{AUTO_RESTORE_PREFIX}{_stamp()}"
        _snapshot_into(auto_name, note=f"auto-saved before restoring {name}")

    db.reset_engine()

    try:
        # A stale -wal beside a freshly-swapped db.sqlite is a WAL from a different database;
        # SQLite may try to recover it into the new file. Remove before the swap as well as
        # after. On Windows, a connection elsewhere that still has the db file open in WAL
        # mode (an idle reader that never closed, not just a writer -- the probe only checks
        # for the latter) can hold the -wal/-shm sidecars open too, so this file swap is a
        # second place a real OS-level lock can be hit, past the probe's own check.
        for suffix in ("-wal", "-shm"):
            db_path.with_name(db_path.name + suffix).unlink(missing_ok=True)

        restoring = db_path.with_name(db_path.name + ".restoring")
        shutil.copy2(snapshot, restoring)
        restoring.replace(db_path)

        for suffix in ("-wal", "-shm"):
            db_path.with_name(db_path.name + suffix).unlink(missing_ok=True)
    except OSError as exc:
        undo = ""
        if auto_name:
            undo = f" The pre-restore state was auto-saved as {auto_name!r} if you need it."
        raise RefusedToRestoreError(
            f"Could not complete the restore of {name!r}: {exc}. Something else likely still "
            f"has the database file open -- stop it first (`just demo-stop`) and try again.{undo}"
        ) from exc

    # A database just restored from a checkpoint is a testing instance by definition, so a
    # subsequent restore does not need --force.
    enable_testing_instance()

    if migrate:
        before = current_revision(db_path)
        upgrade_to_head()
        after = current_revision(db_path)
        if before != after:
            logger.info("Migrated restored checkpoint from revision %s to %s", before, after)

    logger.info(
        "Restored checkpoint %s (saved %s); previous state auto-saved as %s",
        name,
        meta.created_at.isoformat(),
        auto_name or "n/a (no prior database)",
    )
    return meta


def delete(name: str) -> Path:
    """Rename the checkpoint aside rather than deleting it; pruning reclaims the space later.

    Deleting a fixture someone spent an afternoon building through the UI, instantly and
    irreversibly, is exactly the failure this project's invariants exist to prevent.
    """
    validate_name(name)
    path = checkpoint_path(name)
    if not path.is_dir():
        raise CheckpointNotFoundError(f"No checkpoint named {name!r}.")
    dest = checkpoint_root() / f"{REPLACED_PREFIX}{name}-{_stamp()}"
    path.replace(dest)
    return dest
