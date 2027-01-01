"""Wipe-and-rebuild for the local demo database. Never deletes data: it renames."""

import logging
import sqlite3
from datetime import UTC, datetime
from itertools import count
from pathlib import Path

from evertold import db
from evertold.config import get_settings
from evertold.demo_seed.personas import BACKUP_INFIX, DEMO_MARKER_FILENAME
from evertold.migrations import upgrade_to_head
from evertold.prompts.reservoir import load_reservoir

logger = logging.getLogger(__name__)


class RefusedToResetError(Exception):
    """Refusing to reset a database that doesn't look like a demo seed."""


def demo_marker_path() -> Path:
    return get_settings().data_dir / DEMO_MARKER_FILENAME


def is_unmigrated(db_path: Path) -> bool:
    """Whether `db_path` is a valid SQLite file with no schema, so it can hold no data.

    `db.build_engine` creates the file on first connect, so starting the API before any
    migration leaves one of these behind. Opened as a real connection rather than judged by
    size, so tables still sitting in the -wal count. Unreadable is not the same as empty: a
    damaged or locked file answers False.
    """
    wal = _sidecar(db_path, "-wal")
    # Checked before opening: SQLite discards the -wal of a zero-length database.
    if db_path.stat().st_size == 0 and wal.exists() and wal.stat().st_size > 0:
        return False
    try:
        connection = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            return connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is None
        finally:
            connection.close()
    except sqlite3.Error:
        return False


def check_resumable() -> str | None:
    """Why the current database cannot be resumed, or `None` if it can."""
    db_path = get_settings().data_dir / "evertold.db"
    if not db_path.exists():
        return f"No database at {db_path} - nothing to resume. Run 'just demo' first."
    if is_unmigrated(db_path):
        return f"{db_path} has no tables - nothing to resume. Run 'just demo' first."
    return None


def _timestamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _sidecar(path: Path, suffix: str) -> Path:
    return path.with_name(path.name + suffix)


def _free_backup_path(db_path: Path) -> Path:
    """A backup name that nothing uses yet, sidecars included.

    The marker says how a database was created, not what it holds now: `--force` over real data
    writes it, and a backup renamed back into place keeps it. So no backup is ever overwritten
    or pruned. A leftover `-wal` rules a name out too, since SQLite would pair it with the file.
    """
    stem = f"{db_path.name}{BACKUP_INFIX}.{_timestamp()}"
    for attempt in count(1):
        candidate = db_path.with_name(f"{stem}.bak" if attempt == 1 else f"{stem}-{attempt}.bak")
        if not any(_sidecar(candidate, suffix).exists() for suffix in ("", "-wal", "-shm")):
            return candidate
    raise AssertionError("unreachable")


def reset_database(*, force: bool = False) -> Path | None:
    """Back up and clear the local database. Returns the backup path, or `None` if there
    was nothing to back up.

    Never deletes data: the existing file is renamed to a new, timestamped `.bak` sibling, and
    earlier backups stay. A file with no schema is dropped instead. Refuses to touch a
    database that lacks the `.demo-seed` marker unless `force` is set, so aiming this at a
    real family database fails loudly instead of quietly destroying memories.
    """
    settings = get_settings()
    data_dir = settings.data_dir
    db_path = data_dir / "evertold.db"
    wal = _sidecar(db_path, "-wal")

    unmigrated = db_path.exists() and is_unmigrated(db_path)
    if db_path.exists() and not unmigrated and not demo_marker_path().exists() and not force:
        raise RefusedToResetError(
            f"{db_path} doesn't look like a demo database (no .demo-seed marker). "
            "Pass --force if you really mean to reset it."
        )

    db.reset_engine()

    backup: Path | None = None
    if unmigrated:
        db_path.unlink()
        logger.info("Dropped %s: it had no tables", db_path)
    elif db_path.exists():
        backup = _free_backup_path(db_path)
        db_path.replace(backup)
        # Committed rows can exist only in the -wal (a killed server leaves them there).
        # SQLite finds it by name, so it moves with the file.
        if wal.exists():
            wal.replace(_sidecar(backup, "-wal"))
        logger.warning("Backed up %s to %s", db_path, backup)
    elif wal.exists() and wal.stat().st_size > 0:
        # A reset that stopped between the two renames above leaves this. Its rows belong to
        # that run's backup, but nothing proves which one, and a wrong pairing corrupts.
        kept = _sidecar(_free_backup_path(db_path), "-wal")
        wal.replace(kept)
        logger.warning(
            "Kept %s as %s: it has no database, so an earlier reset probably stopped halfway. "
            "To recover its rows, rename it to match that reset's .bak file plus '-wal'.",
            wal,
            kept,
        )

    for suffix in ("-wal", "-shm"):
        _sidecar(db_path, suffix).unlink(missing_ok=True)

    data_dir.mkdir(parents=True, exist_ok=True)
    return backup


def prepare_schema() -> int:
    """Migrate to head and load the reservoir. Returns the reservoir row count."""
    upgrade_to_head()
    logger.info("Migrated to head")
    with db.session_scope() as session:
        count = load_reservoir(session)
    logger.info("Reservoir loaded (%d prompts)", count)
    demo_marker_path().write_text("created by evertold.demo_seed\n", encoding="utf-8")
    return count
