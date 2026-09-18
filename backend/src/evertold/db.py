import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import ConnectionPoolEntry

from evertold.config import get_settings
from evertold.sync.revision import stamp_sync_columns

logger = logging.getLogger(__name__)


def _set_sqlite_pragmas(
    dbapi_connection: DBAPIConnection, _connection_record: ConnectionPoolEntry
) -> None:
    cursor = dbapi_connection.cursor()
    # busy_timeout MUST be set first: it governs how long SQLite waits on a lock
    # held by another connection. journal_mode=WAL itself needs a lock, and under
    # concurrent first-connections (e.g. simultaneous requests racing to create
    # the WAL files) that pragma can otherwise raise "database is locked" instead
    # of waiting, before this connection has any busy handler installed.
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    # synchronous=NORMAL is the documented setting for a WAL deployment, and specifically
    # the one Litestream recommends (ops/litestream.yml replicates this database). Under
    # WAL the file can never be corrupted by this: NORMAL keeps every write ordered and
    # atomic, it only stops fsync()-ing on each commit, deferring the sync to the point
    # where the WAL is checkpointed back into the main file. The tradeoff it buys and the
    # tradeoff it costs:
    #   costs -- a power loss or kernel panic can roll back the last few committed
    #            transactions. An *application* crash cannot: the OS still owns those
    #            pages and flushes them. The exposure is bounded by Litestream's own
    #            replication interval (~1s) regardless of this setting, and the nightly
    #            restic snapshot owns the off-site story (docs/ops/BACKUPS.md).
    #   buys  -- one fsync per commit disappears. sync/service.py::push commits once per
    #            op on purpose, so a week-offline outbox flush was paying one fsync per
    #            edit on NAS-grade disks; autosave PATCHes and session touches paid it too.
    # This is a per-connection setting (unlike journal_mode, which persists in the file
    # header), so it has to be re-applied on every pooled connection -- i.e. right here.
    cursor.execute("PRAGMA synchronous=NORMAL")
    # A negative cache_size is a size in KiB rather than a count of pages, so this is
    # 16 MiB of page cache. Per-connection, and that is what bounds the number: the
    # default QueuePool for a file-backed SQLite URL allows pool_size=5 + max_overflow=10
    # = 15 connections, against a 1 GiB container limit (docker-compose.prod.yml). 16 MiB
    # holds a 240 MiB ceiling; 64 MiB would hold a 960 MiB one. SQLite allocates the cache
    # lazily, so at family scale the real figure stays far below either.
    cursor.execute("PRAGMA cache_size=-16384")
    # Keep temp b-trees (ORDER BY spills, the export walk's sorts) in memory instead of
    # writing them to the filesystem. Bounded by the same per-connection reasoning as
    # cache_size, and at family scale a temp result never approaches it.
    cursor.execute("PRAGMA temp_store=MEMORY")
    # The first half of SQLite's documented recipe for long-lived connections: run
    # `PRAGMA optimize=0x10002` when a connection is first opened, then `PRAGMA optimize`
    # periodically (jobs/maintenance.py). The mask is 0x00002 (analyse tables that would
    # benefit) + 0x00010 (bound the work with a temporary analysis limit; on by default)
    # + 0x10000 (consider every table, not only recently-used ones) -- the last bit is
    # what makes this the *first-connection* form rather than the periodic one.
    # Deliberately last, and specifically after busy_timeout: this pragma can write, so on
    # a cold database several pool connections opening at once can contend for the write
    # lock, and without a busy handler already installed that contention raises "database
    # is locked" instead of waiting (see test_concurrent_cold_start_first_connection_race).
    cursor.execute("PRAGMA optimize=0x10002")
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
                # Registering on the factory propagates to every session it creates, so
                # rev/updated_at stamping cannot be forgotten by any write path. The
                # factory is rebuilt after each reset_engine(), so this re-registers on a
                # fresh object rather than stacking duplicate listeners.
                event.listen(_session_factory, "before_flush", stamp_sync_columns)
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


@contextmanager
def session_scope() -> Iterator[Session]:
    """A session outside the request cycle (jobs, scripts, tests).

    Same factory as `get_session`, so the flush listener applies here too.
    """
    yield from get_session()
