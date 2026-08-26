"""`jobs/maintenance.py::run_optimize_tick` and its `main.py::_optimize_job` wrapper."""

import pytest
import sqlalchemy as sa
from factories import make_entry, make_journal, make_person
from sqlalchemy.orm import Session

from evertold import main as main_module
from evertold.jobs.maintenance import run_optimize_tick


def test_run_optimize_tick_completes_on_a_migrated_database(db_session: Session) -> None:
    assert run_optimize_tick(db_session) is None


def test_run_optimize_tick_is_idempotent(db_session: Session) -> None:
    """Safe to run twice or six hours late after a restart -- see the docstring."""
    run_optimize_tick(db_session)
    run_optimize_tick(db_session)
    run_optimize_tick(db_session)


def test_run_optimize_tick_populates_planner_statistics(db_session: Session) -> None:
    """Proves the pragma actually did something rather than silently no-op'ing."""
    journaler = make_person(db_session, name="Ruth")
    journal = make_journal(db_session, journaler)
    for _ in range(30):
        make_entry(db_session, journal)

    run_optimize_tick(db_session)

    row_count = db_session.execute(sa.text("SELECT count(*) FROM sqlite_stat1")).scalar_one()
    assert row_count > 0


def test_run_optimize_tick_on_freshly_migrated_empty_database_still_analyzes_bookkeeping(
    db_session: Session,
) -> None:
    """Handoff's open question: does an empty, freshly-migrated DB (no domain rows in any
    journal/entry/person table) still count as a successful tick, and what does that leave
    behind in `sqlite_stat1`?

    The naive assumption -- "nothing to analyze, so `sqlite_stat1` stays empty" -- is wrong
    and was caught by actually running this: `db_session` (migrated, never seeded) already
    has non-domain bookkeeping rows (`alembic_version`, `sync/rev_counter`, the FTS5
    shadow tables), and `PRAGMA optimize` analyzes those unconditionally. So "empty" from
    the product's point of view (no journals yet) is never truly empty at the SQLite level,
    and this tick already has real, if small, work to do on turn one. This pins that
    baseline explicitly and proves adding domain data (the same fixture path as
    `test_run_optimize_tick_populates_planner_statistics`) analyzes strictly more, not the
    same set re-written.
    """
    run_optimize_tick(db_session)
    baseline_count = db_session.execute(sa.text("SELECT count(*) FROM sqlite_stat1")).scalar_one()
    assert baseline_count > 0

    journaler = make_person(db_session, name="Ruth")
    journal = make_journal(db_session, journaler)
    for _ in range(30):
        make_entry(db_session, journal)
    run_optimize_tick(db_session)

    row_count = db_session.execute(sa.text("SELECT count(*) FROM sqlite_stat1")).scalar_one()
    assert row_count > baseline_count


def test_optimize_job_swallows_a_crashing_tick(
    monkeypatch: pytest.MonkeyPatch, db_session: Session
) -> None:
    """Mirrors the equivalent guard the other job wrappers rely on: no exception escapes
    and kills the background scheduler thread.

    `db_session` is requested here purely for its isolation side effects (sets
    EVERTOLD_DATA_DIR to a fresh tmp dir, clears the settings cache, resets and rebuilds
    `db.get_engine()`'s module-level singleton) -- NOT because the test needs a session of
    its own. Without it, `_optimize_job()`'s own internal `db.session_scope()` call falls
    back to whatever engine happens to already be live in this process: if no earlier test
    in the run built one yet, that is `Settings().data_dir` = the *relative* default
    `Path("data")`, i.e. this developer's real `backend/data/evertold.db` on disk --
    confirmed by running this test alone before this fixture was added, which opened a
    live WAL connection against that real file. The mocked `run_optimize_tick` raises
    before touching the session, so nothing was written, but a future version of this test
    (or a copy-pasted sibling) that exercises the real code path would silently run
    `PRAGMA optimize` against a developer's live database, or, in a container/CI $PWD with
    no pre-existing `data/`, silently create and leave one behind.
    """

    def _boom(_session: Session) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(main_module, "run_optimize_tick", _boom)

    main_module._optimize_job()
