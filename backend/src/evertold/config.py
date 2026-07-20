from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EVERTOLD_")

    data_dir: Path = Path("data")
    static_dir: Path | None = None
    session_cookie_name: str = "evertold_session"
    # The only hard-delete path for entries. Off in v1; nothing schedules it.
    purge_enabled: bool = False
    # Bounded deliberately: 0 or a negative value would make "trash" mean "delete now",
    # silently voiding the 30-day promise on a typo, and an unbounded value overflows
    # timedelta. The ceiling is 100 years — far past any real retention policy.
    purge_retention_days: int = Field(default=30, ge=1, le=36_500)
    # Dev convenience only: real session and link-token creation is MVP phase 3.
    dev_seed: bool = False
    dev_session_token: str = "dev-steward-token"

    @field_validator("static_dir", mode="before")
    @classmethod
    def _blank_static_dir_is_unset(cls, value: Any) -> Any:
        """Treat `EVERTOLD_STATIC_DIR=""` as unset rather than as `Path(".")`.

        Without this, an empty env var would mount the SPA catch-all against the
        backend's own working directory and serve the source tree.
        """
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.data_dir / 'evertold.db'}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
