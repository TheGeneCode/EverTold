from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EVERTOLD_")

    data_dir: Path = Path("data")
    static_dir: Path | None = None
    session_cookie_name: str = "evertold_session"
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
