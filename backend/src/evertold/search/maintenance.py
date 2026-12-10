"""Putting the search indexes back in step with the rows they describe.

`entry_fts` and `attachment_fts` are external-content: each keeps its own copy of the text it
indexes (every title and body; every attachment's transcript and caption), and three triggers per
table (`entry_fts_ai`/`_ad`/`_au`, phase 2; `attachment_fts_ai`/`_ad`/`_au`, migration
`5d8a3f2e9c71`, rebuilt over two columns by `f8ba13a686c8`)
keep that copy current. Drift is silent by construction — a stale index does
not error, it just stops finding a memory that is sitting right there. So this module exists
for the two moments when the triggers cannot have run: a restore from a Litestream/restic
snapshot, and any future migration that rewrites `entry` or `attachment`.

Nothing schedules this. It is called by the phase-12 restore drill and by `just rebuild-index`,
which is the same deliberate-ops-decision posture `jobs/purge.py` takes.
"""

import logging
import sys

import sqlalchemy as sa
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session

from evertold.models import Attachment, Base, Entry

logger = logging.getLogger(__name__)

#: Every FTS5 index this module maintains, with the content table it mirrors. The names are
#: interpolated into SQL below — they are these constants, never input.
FTS_INDEXES: tuple[tuple[str, type[Base]], ...] = (
    ("entry_fts", Entry),
    ("attachment_fts", Attachment),
)


def check_integrity(session: Session) -> bool:
    """Whether every FTS index still agrees with its content table. True is healthy.

    Every index is checked even after one fails, so the log names each broken one.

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
    healthy = True
    for name, _model in FTS_INDEXES:
        try:
            session.execute(
                sa.text(f"INSERT INTO {name}({name}, rank) VALUES('integrity-check', 1)")
            )
        except DatabaseError:
            logger.warning("%s failed its integrity check", name, exc_info=True)
            healthy = False
    return healthy


def rebuild_index(session: Session) -> int:
    """Discard and re-derive every index from its content table. Returns the entry count.

    `'rebuild'` is FTS5's own command for exactly this and is the only correct way to do it:
    deleting and re-inserting by hand would have to reproduce the tokenizer configuration
    (`porter unicode61`) from the migration, and a rebuild that quietly used the default
    tokenizer would leave an index that works for exact words and fails for every stem.

    Safe to run at any time and safe to run twice — it reads `entry` and `attachment` and
    writes only `entry_fts` and `attachment_fts`, so a memory cannot be lost by running it.
    Commits, matching every other service in this codebase. The return value stays the entry
    count (what callers have always read); the attachment count is logged alongside it.
    """
    for name, _model in FTS_INDEXES:
        session.execute(sa.text(f"INSERT INTO {name}({name}) VALUES('rebuild')"))
    session.commit()
    for name, model in FTS_INDEXES:
        logger.info("Rebuilt %s over %d rows", name, row_count(session, model))
    return row_count(session, Entry)


def row_count(session: Session, model: type[Base]) -> int:
    """Every row in `model`'s table, trash included — what its FTS index covers."""
    return session.execute(sa.select(sa.func.count()).select_from(model)).scalar_one()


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
        print(f"Rebuilt attachment_fts over {row_count(session, Attachment)} attachments")

        after = check_integrity(session)
        print(f"Integrity check after rebuild: {'OK' if after else 'FAILED'}")

    if not after:
        sys.exit(1)


if __name__ == "__main__":
    main()
