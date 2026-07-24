from datetime import timedelta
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
    # Session lifetime is computed as last_seen_at + this window; there is no expires_at
    # column. 396 days ~= 13 months (ARCHITECTURE.md §Auth flows). Bounded like
    # purge_retention_days: 0 would expire every session the instant it was created.
    session_ttl_days: int = Field(default=396, ge=1, le=3650)
    # A Steward can always re-enter a password, so their session window is far shorter
    # than an elder's. Elder devices must never see a login screen (UX-PRINCIPLES §15).
    steward_session_ttl_days: int = Field(default=30, ge=1, le=3650)
    # last_seen_at is only rewritten once it is older than this, so renewal costs at most
    # one write per device per interval instead of one per authenticated request.
    session_touch_interval_minutes: int = Field(default=60, ge=1, le=10_080)
    link_token_ttl_days: int = Field(default=14, ge=1, le=365)
    # Off only for plain-http local development; the container always serves via the
    # Cloudflare Tunnel over https.
    cookie_secure: bool = True
    # Absolute origin used to build claim URLs the Steward copies or renders as a QR.
    public_base_url: str = "http://localhost:8000"
    login_attempts_per_hour: int = Field(default=10, ge=1, le=1000)
    claim_attempts_per_hour: int = Field(default=10, ge=1, le=1000)
    # The cadence scheduler surfaces "Today's question" without the elder asking. Off in
    # the test suite so no real background thread spins during a TestClient lifespan; the
    # tick is exercised by calling run_cadence_tick directly.
    cadence_enabled: bool = True
    # How often the BackgroundScheduler sweeps journals for a due question. Bounded 1 min
    # .. 1 day; the sweep is idempotent, so a tighter interval only costs a cheap query.
    cadence_tick_minutes: int = Field(default=15, ge=1, le=1440)

    def session_window(self, *, is_steward: bool) -> timedelta:
        """How long a session stays live past its last_seen_at."""
        days = self.steward_session_ttl_days if is_steward else self.session_ttl_days
        return timedelta(days=days)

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
