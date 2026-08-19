"""`python -m evertold.ops.migrate` — the only supported way to migrate this app.

Replaces the bare `alembic upgrade head` the entrypoint used to run. The order is:

    integrity check (source) -> verified online backup -> prune -> upgrade head

and ANY failure before the upgrade exits non-zero without migrating. `scripts/entrypoint.sh`
runs under `set -e`, so a non-zero exit here stops the container from starting at all. That
is the intended outcome: a container that refuses to boot is loud and recoverable; one that
boots on a half-migrated database is neither.

The source integrity check is reported but is NOT by itself a refusal — an already-damaged
database still needs its copy taken, and refusing before making one would destroy the
evidence. The refusal comes from the copy failing verification.
"""

import logging
import sys

from evertold.config import get_settings
from evertold.logging_config import configure_logging
from evertold.migrations import upgrade_to_head
from evertold.ops.prebackup import (
    PreBackupError,
    current_revision,
    integrity_check,
    make_backup,
    prune,
)

logger = logging.getLogger(__name__)


def main() -> int:
    settings = get_settings()
    configure_logging(settings.data_dir)
    db_path = settings.data_dir / "evertold.db"

    if not db_path.exists():
        # A fresh install has nothing to back up and nothing to corrupt. Migrating straight
        # to head is correct here; refusing would make first boot impossible.
        logger.info("No database at %s yet; migrating a fresh install", db_path)
        upgrade_to_head()
        return 0

    ok, detail = integrity_check(db_path)
    if not ok:
        # Reported loudly, but we still take the copy below — that copy is the evidence.
        logger.error("The live database failed its integrity check: %s", detail)

    revision = current_revision(db_path)
    dest_dir = settings.data_dir / settings.pre_migration_dirname
    try:
        backup = make_backup(db_path, dest_dir, revision=revision)
    except PreBackupError:
        logger.exception("REFUSING TO MIGRATE: no verified pre-migration backup could be made")
        return 2
    except OSError:
        logger.exception("REFUSING TO MIGRATE: the pre-migration backup could not be written")
        return 2

    if not ok:
        logger.error(
            "REFUSING TO MIGRATE: the live database is damaged. A copy is preserved at %s. "
            "Restore from a backup (docs/ops/RESTORE-DRILL.md) rather than migrating.",
            backup,
        )
        return 3

    prune(dest_dir, settings.pre_migration_keep)
    logger.info("Migrating from revision %s (backup at %s)", revision or "none", backup)
    upgrade_to_head()
    logger.info("Migration complete")
    return 0


if __name__ == "__main__":
    sys.exit(main())
