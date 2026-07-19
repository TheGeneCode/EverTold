import gc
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
    usable even after the module-level engine reference is torn down. The old
    engine is orphaned rather than disposed, so the session (and its connection)
    must be closed explicitly here or it leaks past the test."""
    gen = db.get_session()
    session = next(gen)
    try:
        assert session.execute(text("SELECT 1")).scalar() == 1

        db.reset_engine()

        assert session.execute(text("SELECT 1")).scalar() == 1
    finally:
        gen.close()
        gc.collect()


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
