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

The mechanism lives in `genekit.sqlite_snapshot`; the three choices above are the parameters
passed to it (`method="backup"`, verify the copy, `keep_failed=True`).
"""

import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from genekit.sqlite_snapshot import SqliteVerificationError, verified_snapshot, verify_sqlite

logger = logging.getLogger(__name__)


class PreBackupError(RuntimeError):
    """Raised when a verified pre-migration copy could not be produced. Callers must treat
    this as 'do not migrate' — never as a warning to log and continue past."""


def integrity_check(db_path: Path) -> tuple[bool, str]:
    """Run `PRAGMA integrity_check` and `PRAGMA foreign_key_check`. Returns (ok, detail).

    Both, not just the first: `integrity_check` validates the b-tree structure and says
    nothing about a dangling foreign key, which is the shape a half-applied migration leaves
    behind. `integrity_check` returns the single row 'ok' when healthy; `foreign_key_check`
    returns zero rows when healthy. The work is done by `genekit.sqlite_snapshot.verify_sqlite`;
    this keeps evertold's `(ok, detail)` contract over it.
    """
    try:
        verify_sqlite(db_path, check_foreign_keys=True)
    except FileNotFoundError as exc:
        # Missing file or a directory path: the "too damaged to even open" case.
        return False, f"could not open the database: {exc}"
    except SqliteVerificationError as exc:
        return False, exc.detail
    return True, "ok"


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

    Returns the path to the copy. A copy that fails verification is preserved as
    `<name>.failed` rather than deleted — see the module docstring.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    destination = dest_dir / backup_filename(revision)

    try:
        verified_snapshot(
            db_path, destination, method="backup", check_foreign_keys=True, keep_failed=True
        )
    except SqliteVerificationError as exc:
        raise PreBackupError(
            f"the pre-migration copy failed its own integrity check: {exc.detail}"
            f" (kept at {exc.kept})"
        ) from exc
    except (sqlite3.Error, FileNotFoundError, FileExistsError) as exc:
        raise PreBackupError(f"could not copy the database: {exc}") from exc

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
