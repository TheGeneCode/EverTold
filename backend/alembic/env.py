from logging.config import fileConfig

from sqlalchemy.engine import Connection

from alembic import context
from evertold.config import get_settings
from evertold.db import build_engine
from evertold.models import Base

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# The application settings own the database URL, so migrations always target the
# same SQLite file the app does (dev, tests, and the container's EVERTOLD_DATA_DIR).
config.set_main_option("sqlalchemy.url", get_settings().database_url)

# Interpret the config file for Python logging.
# `disable_existing_loggers=False` is load-bearing: the default (True) switches off every
# logger that already exists, so any `evertold.*` logger created before a migration runs
# goes silent for the rest of the process. That is invisible in production (the entrypoint
# migrates in its own process) but it silently emptied the test suite's log capture.
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Model metadata drives autogenerate and the model<->migration parity test in
# tests/test_migrations.py.
target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def _assert_no_fk_violations(connection: Connection) -> None:
    """Fail the run if migrations (or anything before them) left an orphaned row behind.

    Migrations run with `PRAGMA foreign_keys=OFF` (see `run_migrations_online`), so SQLite
    enforces nothing while they execute. This is the compensating check: `PRAGMA
    foreign_key_check` reports every row whose foreign key has no parent, as
    `(table, rowid, parent_table, fkid)` tuples.

    Raising here is deliberate. `evertold.ops.migrate` has already taken a *verified*
    pre-migration backup and exits non-zero on any failure, and `scripts/entrypoint.sh` runs
    under `set -e`, so a raise means the container refuses to boot rather than serving a
    database with dangling references. That is the same choice
    `f3a9c1d84b27_add_prompt_fanout_provenance.py`'s downgrade makes when it refuses rather
    than mutating a Journaler's prompts. It also fires on violations that *predate* this run,
    which is intended: the backup makes that recoverable, silence would not.
    """
    rows = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    if not rows:
        return
    detail = "; ".join(f"{row[0]}(rowid={row[1]}) -> {row[2]}" for row in rows[:10])
    suffix = f" (and {len(rows) - 10} more)" if len(rows) > 10 else ""
    raise RuntimeError(
        f"REFUSING TO FINISH MIGRATING: {len(rows)} foreign-key violation(s) present after "
        f"migrating: {detail}{suffix}. The pre-migration backup taken by "
        "`python -m evertold.ops.migrate` is the recovery point."
    )


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        # Same self-referencing-FK hazard as the online path (see `run_migrations_online`),
        # emitted into the generated script so `sqlite3 db.sqlite < script.sql` gets the same
        # protection. `foreign_key_check` is emitted informationally -- offline mode cannot
        # read results back, so unlike the online path it cannot refuse; running the script
        # prints any violation rows to the operator instead.
        context.execute("PRAGMA foreign_keys=OFF")
        context.run_migrations()
        context.execute("PRAGMA foreign_key_check")
        context.execute("PRAGMA foreign_keys=ON")


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    # build_engine() creates the data dir and attaches the WAL/foreign-keys pragma
    # listener, so migrations run under the same connection settings as the app. Disposed in
    # a finally: an undisposed engine keeps a pooled connection (and, on Windows, an OS-level
    # lock on the `-wal` file) alive for the rest of the process, long past this function.
    connectable = build_engine()
    try:
        with connectable.connect() as connection:
            # `prompt` is a foreign-key *parent of itself* (`parent_prompt_id -> prompt.id`,
            # for fan-out children), and `db.py::build_engine` pins `PRAGMA foreign_keys=ON`
            # on every connection, migrations included. Alembic's SQLite batch mode ends a
            # table-altering `op.batch_alter_table("prompt")` with a bare `DROP TABLE prompt`,
            # and SQLite answers a DROP of an FK-enabled parent table by implicitly running
            # `DELETE FROM prompt` first -- row by row, still enforcing FKs -- so deleting a
            # parent before its still-present child raises "FOREIGN KEY constraint failed" and
            # aborts the migration. The guard lives here, once, rather than in each migration:
            # any future `batch_alter_table` on a self-referencing or FK-parent table is
            # covered without its author having to remember (BACKLOG #8).
            #
            # Placement is load-bearing. SQLite: "foreign key constraint enforcement may only
            # be enabled or disabled when there is no pending BEGIN" -- inside a transaction
            # the pragma is a silent no-op. This is issued on a freshly opened connection,
            # before `context.configure()`, which is the one point in the run guaranteed to
            # have nothing pending. Alembic's SQLite impl sets `transactional_ddl = False`, so
            # `context.begin_transaction()` below opens no transaction of its own.
            #
            # Individual migrations must NOT re-bracket this themselves: an inner
            # `finally: PRAGMA foreign_keys=ON` would re-enable enforcement for every migration
            # that follows it in the same `alembic upgrade`/`downgrade` invocation and defeat
            # this guard.
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            context.configure(connection=connection, target_metadata=target_metadata)

            with context.begin_transaction():
                context.run_migrations()

            # Close any transaction pysqlite opened implicitly for a migration's DML, so the
            # pragma below is not a no-op against a pending BEGIN.
            connection.commit()
            _assert_no_fk_violations(connection)
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
