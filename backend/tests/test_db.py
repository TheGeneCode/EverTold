import sqlite3
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import text

from evertold import db
from evertold.config import get_settings


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Point EVERTOLD_DATA_DIR at a fresh tmp dir; mirrors conftest's client fixture
    but without spinning up the FastAPI app, for tests that talk to db.py directly."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()
    db.reset_engine()
    yield data_dir
    db.reset_engine()
    get_settings.cache_clear()


def test_get_engine_returns_singleton_across_calls(isolated_env: Path) -> None:
    first = db.get_engine()
    second = db.get_engine()

    assert first is second


def test_reset_engine_forces_rebuild_on_next_get(isolated_env: Path) -> None:
    first = db.get_engine()
    db.reset_engine()
    second = db.get_engine()

    assert first is not second


def test_reset_engine_is_idempotent_when_never_built(isolated_env: Path) -> None:
    """Calling reset_engine() before any engine exists must not raise."""
    db.reset_engine()
    db.reset_engine()


def test_reset_engine_is_idempotent_when_called_twice(isolated_env: Path) -> None:
    db.get_engine()
    db.reset_engine()
    db.reset_engine()


def test_build_engine_creates_deeply_nested_missing_data_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nested = tmp_path / "a" / "b" / "c"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(nested))
    get_settings.cache_clear()
    db.reset_engine()

    try:
        engine = db.build_engine()
        assert nested.is_dir()
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT 1").scalar() == 1
        engine.dispose()
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_pragmas_applied_to_every_new_connection(isolated_env: Path) -> None:
    engine = db.get_engine()

    for _ in range(2):
        with engine.connect() as conn:
            assert conn.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
            assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
            assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar() == 5000
            # 1 == NORMAL. Asserted by number because that is what the pragma returns.
            assert conn.exec_driver_sql("PRAGMA synchronous").scalar() == 1
            # Negative == KiB. A positive value here would silently mean "pages" instead.
            assert conn.exec_driver_sql("PRAGMA cache_size").scalar() == -16384
            # 2 == MEMORY.
            assert conn.exec_driver_sql("PRAGMA temp_store").scalar() == 2


def test_pragma_optimize_first_connection_form_runs_on_connect(isolated_env: Path) -> None:
    """`PRAGMA optimize=0x10002` has no readable return value, so the property under test
    is that it does not break a plain connect -- not that its effect can be observed here.
    `test_run_optimize_tick_populates_planner_statistics` (test_db_optimize.py) is what
    proves the pragma actually does something."""
    engine = db.get_engine()

    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT 1").scalar() == 1


def test_get_session_yields_working_session_and_closes_after(isolated_env: Path) -> None:
    gen = db.get_session()
    session = next(gen)

    assert session.execute(text("SELECT 1")).scalar() == 1

    with pytest.raises(StopIteration):
        next(gen)


def test_get_session_assert_guard_fires_when_factory_missing(isolated_env: Path) -> None:
    """Simulates the race the handoff flags: an engine reference survives but the
    session factory has been cleared out from under it (e.g. by a concurrent
    reset_engine()). The defensive assert must fire rather than silently using a
    stale/None factory.

    Sets module globals directly (not via monkeypatch) and restores them manually:
    the sentinel engine has no .dispose(), so it must be gone before the
    isolated_env fixture's teardown calls reset_engine()."""
    original_engine, original_factory = db._engine, db._session_factory
    db._engine, db._session_factory = object(), None
    try:
        gen = db.get_session()
        with pytest.raises(AssertionError):
            next(gen)
    finally:
        db._engine, db._session_factory = original_engine, original_factory


def test_session_outlives_reset_engine(isolated_env: Path) -> None:
    """A session created before reset_engine() keeps its own bound Engine and stays
    usable even after the module-level engine reference is torn down.

    reset_engine() disposes the engine, but `Engine.dispose()` does not close a
    connection that is checked out at the time: closing the session only checks it
    back into the pool dispose() orphaned, where nothing else will ever close it.
    This test holds the session across the reset on purpose, so it owns that pool."""
    gen = db.get_session()
    session = next(gen)
    orphaned_pool = db.get_engine().pool
    try:
        assert session.execute(text("SELECT 1")).scalar() == 1

        db.reset_engine()

        assert session.execute(text("SELECT 1")).scalar() == 1
    finally:
        gen.close()
        orphaned_pool.dispose()


def test_concurrent_get_session_calls_all_succeed(isolated_env: Path) -> None:
    db.get_engine()

    def run_query() -> int:
        gen = db.get_session()
        session = next(gen)
        try:
            return session.execute(text("SELECT 1")).scalar()
        finally:
            gen.close()

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(lambda _: run_query(), range(20)))

    assert results == [1] * 20


def test_concurrent_cold_start_first_connection_race(isolated_env: Path) -> None:
    """Regression test: multiple threads racing to open the very FIRST connection
    on a brand-new engine (no warm-up get_engine() call) must not raise "database
    is locked". This requires busy_timeout to be set on each connection before
    journal_mode=WAL is applied -- reversing that pragma order in
    _set_sqlite_pragmas reproduces the failure under concurrent cold starts."""

    def run_query() -> int:
        gen = db.get_session()
        session = next(gen)
        try:
            return session.execute(text("SELECT 1")).scalar()
        finally:
            gen.close()

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(lambda _: run_query(), range(32)))

    assert results == [1] * 32


def test_new_pragmas_survive_a_pool_recycle(isolated_env: Path) -> None:
    """Returning a connection to the pool and taking it out again must not reset the
    per-connection pragmas. journal_mode persists in the file header and would pass this
    test trivially; synchronous/cache_size/temp_store do not, so a future refactor that
    drops one of them from the connect handler fails here."""
    engine = db.get_engine()

    with engine.connect() as conn:
        conn.exec_driver_sql("SELECT 1")
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA synchronous").scalar() == 1
        assert conn.exec_driver_sql("PRAGMA cache_size").scalar() == -16384
        assert conn.exec_driver_sql("PRAGMA temp_store").scalar() == 2


def test_new_pragmas_survive_a_transaction_rollback(isolated_env: Path) -> None:
    """synchronous/cache_size/temp_store are connection-level settings, not part of any
    transaction. A rollback must not silently revert them to SQLite's compiled-in defaults
    (synchronous=FULL, cache_size=-2000, temp_store=DEFAULT)."""
    engine = db.get_engine()

    with engine.connect() as conn:
        conn.exec_driver_sql("BEGIN")
        conn.exec_driver_sql("CREATE TEMP TABLE scratch (id INTEGER)")
        conn.rollback()

        assert conn.exec_driver_sql("PRAGMA synchronous").scalar() == 1
        assert conn.exec_driver_sql("PRAGMA cache_size").scalar() == -16384
        assert conn.exec_driver_sql("PRAGMA temp_store").scalar() == 2


def test_pool_ceiling_matches_cache_size_math(isolated_env: Path) -> None:
    """The `cache_size=-16384` comment's 240 MiB ceiling assumes exactly 15 connections can
    be open at once: QueuePool's default pool_size=5 + max_overflow=10, neither of which
    build_engine() overrides. If that default ever changed (a SQLAlchemy upgrade, or a future
    edit to build_engine), the 16 MiB-vs-64 MiB decision's math would go stale silently. Proves
    both halves: 15 real connections open concurrently (each still carrying the new pragmas),
    and a 16th blocks on the pool rather than opening a real 16th connection."""
    engine = db.get_engine()
    connections = [engine.connect() for _ in range(15)]
    sixteenth_done = threading.Event()

    def try_sixteenth() -> None:
        with engine.connect() as conn:
            conn.exec_driver_sql("SELECT 1")
        sixteenth_done.set()

    thread = threading.Thread(target=try_sixteenth, daemon=True)
    thread.start()
    try:
        assert not sixteenth_done.wait(timeout=0.5), (
            "a 16th connection opened while 15 were already checked out -- the pool's "
            "5 + 10 ceiling the cache_size comment relies on no longer holds"
        )
        for conn in connections:
            assert conn.exec_driver_sql("PRAGMA cache_size").scalar() == -16384
            assert conn.exec_driver_sql("PRAGMA synchronous").scalar() == 1
    finally:
        for conn in connections:
            conn.close()
        thread.join(timeout=10)
    assert sixteenth_done.is_set()


def test_set_sqlite_pragmas_leaks_cursor_when_a_pragma_call_raises() -> None:
    """`_set_sqlite_pragmas` has no try/finally around `cursor.close()`. If any PRAGMA
    statement raises (a corrupted file, a read-only mount, disk I/O error), the cursor is
    never closed. This pins the *current* behavior rather than asserting it is desirable --
    flip this assertion to `"CLOSE" in calls` if a future edit wraps the body in try/finally."""

    calls: list[str] = []

    class FakeCursor:
        def execute(self, sql: str) -> None:
            calls.append(sql)
            if sql.startswith("PRAGMA cache_size"):
                raise sqlite3.OperationalError("disk I/O error")

        def close(self) -> None:
            calls.append("CLOSE")

    class FakeConnection:
        def cursor(self) -> FakeCursor:
            return FakeCursor()

    with pytest.raises(sqlite3.OperationalError):
        db._set_sqlite_pragmas(FakeConnection(), None)

    assert calls[:4] == [
        "PRAGMA busy_timeout=5000",
        "PRAGMA journal_mode=WAL",
        "PRAGMA foreign_keys=ON",
        "PRAGMA synchronous=NORMAL",
    ]
    assert "CLOSE" not in calls
