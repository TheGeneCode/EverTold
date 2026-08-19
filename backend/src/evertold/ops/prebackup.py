"""Taking a verified copy of the SQLite database before anything is allowed to change it.

Three things here are deliberate and easy to get wrong:

1. `sqlite3.Connection.backup()`, not `shutil.copy`. The database runs in WAL mode
   (`db.py::_set_sqlite_pragmas`), so committed pages live in `-wal` until a checkpoint —
   copying the main file alone produces a backup that is missing recent memories and looks
   perfectly valid. Not `VACUUM INTO` either: that rebuilds the database from its content,
   which would launder exactly the corruption this copy exists to preserve evidence of.

2. The integrity checks run against the COPY, not the source. The only property that matters
   is whether the copy is restorable; checking the original proves nothing about that.

3. A failed check does not delete the copy. If the source is already damaged, that copy is
   the forensic artifact — refusing to keep it because it is imperfect is backwards.
"""

import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)


class PreBackupError(RuntimeError):
    """Raised when a verified pre-migration copy could not be produced. Callers must treat
    this as 'do not migrate' — never as a warning to log and continue past."""


def integrity_check(db_path: Path) -> tuple[bool, str]:
    """Run `PRAGMA integrity_check` and `PRAGMA foreign_key_check`. Returns (ok, detail).

    Both, not just the first: `integrity_check` validates the b-tree structure and says
    nothing about a dangling foreign key, which is the shape a half-applied migration leaves
    behind. `integrity_check` returns the single row 'ok' when healthy; `foreign_key_check`
    returns zero rows when healthy.
    """
    connection: sqlite3.Connection | None = None
    try:
        # The connect() call itself, not just the pragmas below, must stay inside this try:
        # a missing file or a directory path fails at connect-time (sqlite3.OperationalError,
        # a DatabaseError subclass), not at execute-time, and must still land in the "could
        # not open" branch rather than escape as an unhandled exception.
        connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        rows = connection.execute("PRAGMA integrity_check").fetchall()
        if rows != [("ok",)]:
            return False, f"integrity_check: {rows!r}"
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            return False, f"foreign_key_check found {len(violations)} violation(s)"
        return True, "ok"
    except sqlite3.DatabaseError as exc:
        # A file too damaged to even open reports here rather than as a bad pragma result.
        return False, f"could not open the database: {exc}"
    finally:
        if connection is not None:
            connection.close()


def current_revision(db_path: Path) -> str | None:
    try:
        connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        row = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        return row[0] if row else None
    except sqlite3.DatabaseError:
        # No alembic_version table: never migrated. Not an error.
        return None
    finally:
        connection.close()


def backup_filename(revision: str | None, *, now: datetime | None = None) -> str:
    """`<utc-timestamp>-<revision>.db`. Timestamp first so a lexical sort is a chronological
    sort, which is what makes pruning a simple `sorted()[:-keep]`."""
    moment = now if now is not None else datetime.now(UTC)
    stamp = moment.strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{revision or 'unknown'}.db"


def make_backup(db_path: Path, dest_dir: Path, *, revision: str | None = None) -> Path:
    """Take a verified online backup. Raises `PreBackupError` if it cannot be verified.

    Returns the path to the copy. The copy is left in place even when verification fails —
    see the module docstring.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    destination = dest_dir / backup_filename(revision)

    source: sqlite3.Connection | None = None
    target: sqlite3.Connection | None = None
    try:
        # Both connect() calls, not just backup(), must stay inside this try: a missing
        # source file or an unwritable destination fails at connect-time
        # (sqlite3.OperationalError), and must still become a PreBackupError rather than
        # escape unwrapped past callers who only catch PreBackupError/OSError.
        source = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        target = sqlite3.connect(destination)
        source.backup(target)
    except sqlite3.Error as exc:
        raise PreBackupError(f"could not copy the database: {exc}") from exc
    finally:
        if target is not None:
            target.close()
        if source is not None:
            source.close()

    ok, detail = integrity_check(destination)
    if not ok:
        raise PreBackupError(f"the pre-migration copy failed its own integrity check: {detail}")

    size = destination.stat().st_size
    if size == 0:
        raise PreBackupError("the pre-migration copy is empty")
    logger.info("Pre-migration backup written to %s (%d bytes)", destination, size)
    return destination


def prune(dest_dir: Path, keep: int) -> list[Path]:
    """Delete all but the newest `keep` copies. Returns what was deleted.

    Never raises on a delete failure: failing to free disk space must not be the reason a
    migration is refused. Logs and moves on.
    """
    if not dest_dir.is_dir():
        return []
    existing = sorted(p for p in dest_dir.glob("*.db") if p.is_file())
    doomed = existing[: max(len(existing) - keep, 0)]
    removed = []
    for path in doomed:
        try:
            path.unlink()
            removed.append(path)
        except OSError:
            logger.warning("Could not prune old pre-migration backup %s", path, exc_info=True)
    if removed:
        logger.info("Pruned %d old pre-migration backup(s)", len(removed))
    return removed
