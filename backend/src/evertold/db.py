import logging
import threading
from collections.abc import Iterator
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from evertold.config import get_settings

logger = logging.getLogger(__name__)


def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
    cursor = dbapi_connection.cursor()
    # busy_timeout MUST be set first: it governs how long SQLite waits on a lock
    # held by another connection. journal_mode=WAL itself needs a lock, and under
    # concurrent first-connections (e.g. simultaneous requests racing to create
    # the WAL files) that pragma can otherwise raise "database is locked" instead
    # of waiting, before this connection has any busy handler installed.
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def build_engine() -> Engine:
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    logger.info("Creating SQLite engine at %s", settings.database_url)
    engine = create_engine(
        settings.database_url,
        connect_args={"check_same_thread": False},
    )
    event.listen(engine, "connect", _set_sqlite_pragmas)
    # Force the journal_mode=WAL conversion to happen once, synchronously, right
    # here. Converting a SQLite file to WAL needs a brief exclusive lock; once
    # converted it's persisted in the file header, so later connections merely
    # confirm it (cheap, no contention). Without this warm-up, concurrent callers
    # racing to open the pool's first few connections on a cold database can each
    # try to perform the conversion at once and raise "database is locked".
    with engine.connect():
        pass
    return engine


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None
_engine_lock = threading.Lock()


def get_engine() -> Engine:
    global _engine, _session_factory
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                _engine = build_engine()
                _session_factory = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def reset_engine() -> None:
    global _engine, _session_factory
    if _engine is not None:
        logger.info("Disposing SQLite engine")
        _engine.dispose()
    _engine = None
    _session_factory = None


def get_session() -> Iterator[Session]:
    get_engine()
    assert _session_factory is not None
    with _session_factory() as session:
        yield session
