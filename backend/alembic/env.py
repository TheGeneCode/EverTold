from logging.config import fileConfig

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
        context.run_migrations()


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
            context.configure(connection=connection, target_metadata=target_metadata)

            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
