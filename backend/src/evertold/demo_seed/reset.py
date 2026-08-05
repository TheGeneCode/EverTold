"""Wipe-and-rebuild for the local demo database. Never deletes: it renames."""

import logging
from pathlib import Path

from evertold import db
from evertold.config import get_settings
from evertold.demo_seed.personas import BACKUP_SUFFIX, DEMO_MARKER_FILENAME
from evertold.migrations import upgrade_to_head
from evertold.prompts.reservoir import load_reservoir

logger = logging.getLogger(__name__)


class RefusedToResetError(Exception):
    """Refusing to reset a database that doesn't look like a demo seed."""


def demo_marker_path() -> Path:
    return get_settings().data_dir / DEMO_MARKER_FILENAME


def reset_database(*, force: bool = False) -> Path | None:
    """Back up and clear the local database. Returns the backup path, or `None` if there
    was no database to back up.

    Never deletes: the existing file is renamed to a `.bak` sibling. Refuses to touch a
    database that lacks the `.demo-seed` marker unless `force` is set, so aiming this at a
    real family database fails loudly instead of quietly destroying memories.
    """
    settings = get_settings()
    data_dir = settings.data_dir
    db_path = data_dir / "evertold.db"

    if db_path.exists() and not demo_marker_path().exists() and not force:
        raise RefusedToResetError(
            f"{db_path} doesn't look like a demo database (no .demo-seed marker). "
            "Pass --force if you really mean to reset it."
        )

    db.reset_engine()

    backup: Path | None = None
    if db_path.exists():
        backup = db_path.with_name(db_path.name + BACKUP_SUFFIX)
        backup.unlink(missing_ok=True)
        db_path.replace(backup)
        logger.warning("Backed up %s to %s", db_path, backup)

    for suffix in ("-wal", "-shm"):
        db_path.with_name(db_path.name + suffix).unlink(missing_ok=True)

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
