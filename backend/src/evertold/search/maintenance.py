"""Putting the search index back in step with the entries it describes.

`entry_fts` is external-content: it keeps its own copy of every title and body, and three
triggers (`entry_fts_ai`/`_ad`/`_au`, phase 2) keep that copy current. Drift is silent by
construction — a stale index does not error, it just stops finding a memory that is sitting
right there. So this module exists for the two moments when the triggers cannot have run: a
restore from a Litestream/restic snapshot, and any future migration that rewrites `entry`.

Nothing schedules this. It is called by the phase-12 restore drill and by `just rebuild-index`,
which is the same deliberate-ops-decision posture `jobs/purge.py` takes.
"""

import logging
import sys

import sqlalchemy as sa
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session

from evertold.models import Entry

logger = logging.getLogger(__name__)


def check_integrity(session: Session) -> bool:
    """Whether `entry_fts` still agrees with `entry`. True is healthy.

    Runs FTS5's own `integrity-check` command with a non-zero second argument, which
    compares the index against the content table and raises `SQLITE_CORRUPT` through
    SQLAlchemy as a `DatabaseError` when they have diverged. A zero argument only checks
    the FTS b-tree's own internal structure — it cannot see a stale index at all, which is
    the one failure mode this module exists to catch, so it must be non-zero here.
    Catching rather than propagating: the caller is a drill or a CLI that wants an answer,
    and "the index is broken" is an answer, not an exception. `DatabaseError` rather than
    the narrower `OperationalError`: this particular failure surfaces as
    `sqlite3.DatabaseError`, which `OperationalError` does not catch (it's a sibling
    subclass, not a supertype).
    """
    try:
        session.execute(
            sa.text("INSERT INTO entry_fts(entry_fts, rank) VALUES('integrity-check', 1)")
        )
        return True
    except DatabaseError:
        logger.warning("entry_fts failed its integrity check", exc_info=True)
        return False


def rebuild_index(session: Session) -> int:
    """Discard and re-derive the whole index from `entry`. Returns how many rows it covers.

    `'rebuild'` is FTS5's own command for exactly this and is the only correct way to do it:
    deleting and re-inserting by hand would have to reproduce the tokenizer configuration
    (`porter unicode61`) from the migration, and a rebuild that quietly used the default
    tokenizer would leave an index that works for exact words and fails for every stem.

    Safe to run at any time and safe to run twice — it reads `entry` and writes only
    `entry_fts`, so a memory cannot be lost by running it. Commits, matching every other
    service in this codebase.
    """
    session.execute(sa.text("INSERT INTO entry_fts(entry_fts) VALUES('rebuild')"))
    session.commit()
    covered = session.execute(sa.select(sa.func.count()).select_from(Entry)).scalar_one()
    logger.info("Rebuilt entry_fts over %d entries", covered)
    return covered


def main() -> None:
    """`uv run python -m evertold.search.maintenance` — check, rebuild, check again.

    Rebuilding unconditionally rather than only on a failed check: the check catches
    structural divergence, not a stale row that happens to still parse, and a rebuild at
    family scale costs a fraction of a second.
    """
    from evertold.db import session_scope

    with session_scope() as session:
        before = check_integrity(session)
        print(f"Integrity check before rebuild: {'OK' if before else 'FAILED'}")

        covered = rebuild_index(session)
        print(f"Rebuilt entry_fts over {covered} entries")

        after = check_integrity(session)
        print(f"Integrity check after rebuild: {'OK' if after else 'FAILED'}")

    if not after:
        sys.exit(1)


if __name__ == "__main__":
    main()
