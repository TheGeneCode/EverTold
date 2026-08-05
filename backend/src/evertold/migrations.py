"""Programmatic alembic entry point, shared by the test suite and the demo seeder."""

from pathlib import Path

from alembic.config import Config

from alembic import command


def alembic_config() -> Config:
    """Config rooted at `backend/`, independent of the caller's working directory."""
    backend_dir = Path(__file__).resolve().parents[2]
    cfg = Config(backend_dir / "alembic.ini")
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    return cfg


def upgrade_to_head() -> None:
    """Upgrade the database named by the current settings, exactly as prod boot does.

    Caller must have set EVERTOLD_DATA_DIR and cleared `get_settings.cache_clear()` first:
    `alembic/env.py` reads `get_settings()` to resolve the database URL.
    """
    command.upgrade(alembic_config(), "head")
