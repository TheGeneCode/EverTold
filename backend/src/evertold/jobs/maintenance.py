"""Keeping SQLite's query planner honest as a family's journal grows.

SQLite plans every query from `sqlite_stat1` statistics that only exist once something has
run ANALYZE. `PRAGMA optimize` is SQLite's own bounded form of that -- it analyses only the
tables whose statistics have gone stale, under a built-in analysis limit, so it cannot run
long and cannot be made to run long by a large journal.

Paired with the `PRAGMA optimize=0x10002` that `db.py::_set_sqlite_pragmas` runs when each
pooled connection is opened: that is SQLite's documented recipe for long-lived connections
(first-open form once, periodic form on a timer). `main.py::_lifespan` schedules this half
on the shared BackgroundScheduler; `run_optimize_tick` is called directly by the tests.

Unlike `search/maintenance.py::rebuild_index`, nothing here can lose or rewrite journal
content: `PRAGMA optimize` only ever writes `sqlite_stat1`.
"""

import logging

import sqlalchemy as sa
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def run_optimize_tick(session: Session) -> None:
    """One maintenance pass. Idempotent, and safe to run twice or six hours late.

    `PRAGMA optimize` is a no-op on tables whose statistics are already current, so a
    catch-up tick after a NAS restart costs a lookup rather than a full re-ANALYZE. Commits,
    matching every other service in this codebase: the pragma writes `sqlite_stat1`, and an
    uncommitted analysis would be discarded when the session closes.
    """
    session.execute(sa.text("PRAGMA optimize"))
    session.commit()
    logger.info("PRAGMA optimize complete")
