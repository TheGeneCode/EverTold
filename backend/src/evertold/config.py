from datetime import timedelta
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Any, Self
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Dev-session token values that shipped as defaults (config, `.env.example`, docs/API.md curl
# examples). A developer `.env` copied before dev-only surfaces were refused in production
# still carries one, so it is refused by value rather than only by absence.
_PUBLIC_DEV_TOKENS = frozenset({"dev-steward-token"})


SETUP_CODE_MIN_CHARS = 12


def normalise_setup_code(code: str) -> str:
    """Upper-case and drop spaces and hyphens, so a hand-typed code still matches."""
    return code.upper().replace(" ", "").replace("-", "")


class ProxyTrust(StrEnum):
    """Which upstream header, if any, names the real client (docs/ops/HARDENING.md)."""

    off = "off"
    cloudflare = "cloudflare"
    forwarded = "forwarded"


_PROXY_TRUST_ALIASES = {
    "": "off",
    "0": "off",
    "false": "off",
    "no": "off",
    "1": "cloudflare",
    "true": "cloudflare",
    "yes": "cloudflare",
}

_PLACEHOLDER_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "example.com"})


def _is_placeholder_host(url: str) -> bool:
    """True when `url` points at a host no outside recipient could reach."""
    host = urlsplit(url).hostname or ""
    return host in _PLACEHOLDER_HOSTS or host.endswith(".example.com")


class Settings(BaseSettings):
    # hide_input_in_errors: a boot-time refusal from a model validator would otherwise print
    # every setting it received — smtp_password and dev_session_token included — into the
    # container log next to the error.
    model_config = SettingsConfigDict(env_prefix="EVERTOLD_", hide_input_in_errors=True)

    data_dir: Path = Path("data")
    static_dir: Path | None = None
    # Where named test-state checkpoints live. Defaults to a `checkpoints/` directory inside
    # data_dir, which puts it on the same volume as the database it snapshots (so the final
    # rename is atomic), inside the NAS bind mount (so scp can reach it without entering the
    # container), and already inside .gitignore's `data/`.
    checkpoint_dir: Path | None = None
    # Where attachment blobs live. Defaults to an `attachments/` directory inside data_dir,
    # which puts them on the same volume as the database (so the temp-then-rename that lands
    # a blob is atomic), inside the NAS bind mount, and — the load-bearing part — inside the
    # tree `ops/backup/restic-backup.sh` already snapshots. Litestream replicates the
    # database file ONLY and will never carry these; see docs/ops/BACKUPS.md.
    attachments_dir: Path | None = None
    # The first-run setup code `/api/auth/bootstrap` demands. Unset (or blank)
    # means one is minted into data_dir and printed in the app log until a Steward exists.
    setup_code: str | None = None
    session_cookie_name: str = "evertold_session"
    # The browser's persistent device key lives here, in its own cookie, so that signing out
    # (which clears only the session cookie) still leaves the browser recognisable when it
    # signs back in. Deliberately NOT cleared by logout.
    device_cookie_name: str = "evertold_device"
    # The only hard-delete path for entries. Off in v1; nothing schedules it.
    purge_enabled: bool = False
    # Bounded deliberately: 0 or a negative value would make "trash" mean "delete now",
    # silently voiding the 30-day promise on a typo, and an unbounded value overflows
    # timedelta. The ceiling is 100 years — far past any real retention policy.
    purge_retention_days: int = Field(default=30, ge=1, le=36_500)
    # Dev convenience only: real session and link-token creation is MVP phase 3. Both are
    # policed by `_dev_surfaces_refused_in_production` below: no default token,
    # because any default is a credential published in this source file.
    dev_seed: bool = False
    dev_session_token: str | None = None
    # Session lifetime is computed as last_seen_at + this window; there is no expires_at
    # column. 396 days ~= 13 months (ARCHITECTURE.md §Auth flows). Bounded like
    # purge_retention_days: 0 would expire every session the instant it was created.
    session_ttl_days: int = Field(default=396, ge=1, le=3650)
    # One machine credential for the pull worker; unset means this host runs no transcription
    # (recording still works).
    transcriber_token: str | None = Field(default=None, min_length=32)
    # A 20-minute recording on NAS CPU with `small` int8 can take ~20-40 min; the lease must
    # outlive one honest job.
    transcription_lease_minutes: int = Field(default=60, ge=5, le=1440)
    transcription_max_attempts: int = Field(default=3, ge=1, le=10)
    # A Steward can always re-enter a password, so their session window is far shorter
    # than an elder's. Elder devices must never see a login screen (UX-PRINCIPLES §15).
    steward_session_ttl_days: int = Field(default=30, ge=1, le=3650)
    # last_seen_at is only rewritten once it is older than this, so renewal costs at most
    # one write per device per interval instead of one per authenticated request.
    session_touch_interval_minutes: int = Field(default=60, ge=1, le=10_080)
    # How long a browser stays recognisable as itself. Refreshed on every sign-in, so an
    # actively used browser never ages out; two years is simply how long an idle one keeps
    # its row. Bounded like the session TTLs: 0 would forget every browser instantly.
    device_key_ttl_days: int = Field(default=730, ge=1, le=3650)
    link_token_ttl_days: int = Field(default=14, ge=1, le=365)
    # Off only for plain-http local development; the container always serves via the
    # Cloudflare Tunnel over https.
    cookie_secure: bool = True
    # Absolute origin used to build claim URLs the Steward copies or renders as a QR.
    public_base_url: str = "http://localhost:8000"
    # Where this instance's source code lives — the About screen's "Source code" link, which is
    # how a network user is offered the source under AGPL-3.0 §13. Running a modified copy? Point
    # this at *your* modified source. Must be an absolute http(s) URL; blank is refused at boot so
    # the offer can never silently disappear.
    source_url: str = "https://github.com/TheGeneCode/EverTold"
    login_attempts_per_hour: int = Field(default=10, ge=1, le=1000)
    # Wrong passwords for one Steward name, from any address; correct passwords never count.
    login_failures_per_account_per_hour: int = Field(default=20, ge=1, le=1000)
    claim_attempts_per_hour: int = Field(default=10, ge=1, le=1000)
    password_reset_attempts_per_hour: int = Field(default=10, ge=1, le=1000)
    # Sync is called on every reconnect by every device, so this is a ceiling on abuse, not a
    # quota: a normal phone coming back online makes a handful of calls, and an elder's
    # offline draft flushing after a week makes a few more. Per device session, not per
    # address — a whole household behind one NAT must never throttle itself.
    sync_attempts_per_minute: int = Field(default=120, ge=10, le=10_000)
    # Search runs an FTS5 query per call. Generous enough that type-ahead would survive it,
    # tight enough that a scripted crawl of the index does not.
    search_attempts_per_minute: int = Field(default=60, ge=10, le=10_000)
    # Uploading is the only route in the app that writes megabytes to disk, so this bucket is
    # a disk-fill guard rather than an abuse ceiling. Generous enough that scanning a shoebox
    # of photographs in one sitting never trips it; per device session, like sync, so a whole
    # household behind one NAT can never throttle itself.
    attachment_uploads_per_hour: int = Field(default=200, ge=1, le=10_000)
    # Whose word to take for the caller's address: `off` (default; the app is reached
    # directly), `cloudflare` (trust CF-Connecting-IP only; the ONLY route in must be the
    # Cloudflare Tunnel, which docker-compose.cloudflare.yml forces) or `forwarded` (trust the
    # Nth-from-right X-Forwarded-For hop, for your own reverse proxy; forced by the Tailscale
    # and proxy overlays). Trusting a header on a
    # directly-reachable app lets any caller forge an address and walk past the login and
    # claim rate limits. Legacy `1`/`0` still work: `1` meant `cloudflare`.
    trusted_proxy: ProxyTrust = ProxyTrust.off
    # Proxies YOU run between the internet and the app, counted from the right of
    # X-Forwarded-For. Used only in `forwarded` mode.
    trusted_proxy_hops: int = Field(default=1, ge=1, le=5)
    # HSTS max-age in seconds; 0 omits the header entirely. One year with includeSubDomains
    # is the browser-preload-list baseline. Only ever sent when cookie_secure is on, so
    # plain-http local development can never poison a developer's browser for a year.
    hsts_max_age_seconds: int = Field(default=31_536_000, ge=0, le=63_072_000)
    # Send the CSP as Content-Security-Policy-Report-Only instead of enforcing it. A debugging
    # escape hatch for the day a new page trips the policy — never the production value.
    csp_report_only: bool = False
    # Hard ceiling on a request body, in bytes. 1 MiB is ~15x the longest plausible entry;
    # anything past it is a mistake or an attack, and rejecting it before the route runs is
    # what keeps a single POST from pinning the NAS's memory limit.
    max_request_bytes: int = Field(default=1_048_576, ge=1_024, le=1_073_741_824)
    # Separate, much higher ceiling for the import archive upload, which is a whole family's
    # export coming back in. Applies only to paths under /api/imports.
    max_upload_bytes: int = Field(default=104_857_600, ge=1_024, le=4_294_967_296)
    # Per-file ceiling for one attachment upload, in bytes. Its own setting rather than a
    # reuse of either neighbour: max_request_bytes (1 MiB) cannot hold a phone photo, and
    # max_upload_bytes means "a whole family's archive coming back in" — letting that become
    # the per-photo limit would be an accident, not a decision. 32 MiB holds a high-resolution
    # scan or several minutes of compressed audio.
    max_attachment_bytes: int = Field(default=33_554_432, ge=1_024, le=1_073_741_824)
    # The cadence scheduler surfaces "Today's question" without the elder asking. Off in
    # the test suite so no real background thread spins during a TestClient lifespan; the
    # tick is exercised by calling run_cadence_tick directly.
    cadence_enabled: bool = True
    # How often the BackgroundScheduler sweeps journals for a due question. Bounded 1 min
    # .. 1 day; the sweep is idempotent, so a tighter interval only costs a cheap query.
    cadence_tick_minutes: int = Field(default=15, ge=1, le=1440)

    # --- Database maintenance -------------------------------------------------
    # SQLite's query planner reads statistics that only exist once something runs ANALYZE.
    # `PRAGMA optimize` is SQLite's own bounded form of that: it analyses only the tables
    # that would benefit, under a built-in analysis limit, so it cannot run long. Off in
    # the test suite (conftest) so no real background thread spins during a TestClient
    # lifespan; the tick is exercised by calling run_optimize_tick directly.
    db_optimize_enabled: bool = True
    # How often that tick runs, in hours (1 .. 168). SQLite suggests "once per day or once
    # per hour" for a long-lived connection; a single family's write volume makes daily
    # ample, and the pragma is idempotent so a tighter interval only costs a cheap no-op.
    db_optimize_tick_hours: int = Field(default=24, ge=1, le=168)

    # --- Email ---------------------------------------------------------------
    # Master switch. Off means nothing is ever enqueued or sent; every screen and
    # flow still works, which is the "usable with zero addresses" invariant.
    mail_enabled: bool = True
    # Provider-agnostic SMTP relay. With no host set and the dev mailbox off, there is
    # no transport and `mail.queue.enqueue` becomes a logged no-op.
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: str | None = None
    # STARTTLS on an already-open connection (587). Mutually exclusive with smtp_use_ssl.
    smtp_use_tls: bool = True
    # Implicit TLS from the first byte (465).
    smtp_use_ssl: bool = False
    smtp_timeout_seconds: int = Field(default=15, ge=1, le=300)
    mail_from: str = "evertold@localhost"
    mail_from_name: str = "Evertold"
    # Dev only: write each message to data/dev-mail/ instead of talking to a relay.
    dev_mailbox: bool = False
    # Dev only: mount GET /api/dev/mailbox so Playwright can read that directory.
    # NEVER enable in production — it exposes every link the app has ever emailed.
    dev_mailbox_api: bool = False
    # Dev only: mount POST /api/dev/bulk-entries so Playwright can provoke a large-journal
    # state without 500 sequential HTTP writes. Its own flag, separate from dev_mailbox_api,
    # so enabling one dev surface never silently enables the other. NEVER enable in
    # production — it writes arbitrary entries to any journal_id with no auth check.
    dev_seed_api: bool = False
    email_tick_minutes: int = Field(default=5, ge=1, le=1440)
    # Attempts include the first try. 5 attempts at a 5-minute base is ~2.5 hours of
    # retrying before a job dead-letters into the admin screen.
    email_max_attempts: int = Field(default=5, ge=1, le=20)
    email_backoff_base_minutes: int = Field(default=5, ge=1, le=1440)
    email_batch_size: int = Field(default=20, ge=1, le=500)
    # Higher than the login/claim limits on purpose: a mail client that prefetches links in
    # an inbox must not lock a real person out of turning their own email off.
    unsubscribe_attempts_per_hour: int = Field(default=30, ge=1, le=1000)

    # --- Digest ----------------------------------------------------------------
    # The weekly digest runs on one household clock: `Person` has no timezone, and a Viewer
    # reading two journals in two zones would otherwise get two digests on two schedules.
    instance_timezone: str = "UTC"
    digest_enabled: bool = True
    # Python's convention: Monday is 0, Sunday is 6.
    digest_weekday: int = Field(default=6, ge=0, le=6)
    digest_hour: int = Field(default=8, ge=0, le=23)
    # A digest lists at most this many, newest first. A cap, not pagination: the point is a
    # readable email, and "everything since Sunday" past 25 items is a wall, not a welcome.
    digest_max_items: int = Field(default=25, ge=1, le=200)
    # How often the digest sweep wakes. It gates itself on the instance clock and dedupes per
    # ISO week, so a tighter interval only costs a cheap query and a looser one only delays
    # a late catch-up.
    digest_tick_minutes: int = Field(default=60, ge=1, le=1440)

    # --- Backups ---------------------------------------------------------------
    # How long since the poller last confirmed the replica caught up before the Steward's
    # screen calls it late.
    # The poller runs every 15 minutes, so 60 tolerates three missed polls without noise.
    backup_litestream_stale_minutes: int = Field(default=60, ge=5, le=10_080)
    # restic is attempted hourly and succeeds at most once a day. 36 hours tolerates exactly
    # one missed day (the backup machine off all day) before warning, and no more — two missed
    # days is a real problem and must not read as normal.
    backup_restic_stale_hours: int = Field(default=36, ge=1, le=720)
    # Where pre-migration copies land. Inside the data volume so a `docker compose down -v`
    # cannot take them, and excluded from restic (ops/backup/restic-backup.sh) because the
    # daily snapshot already contains the migrated database.
    pre_migration_dirname: str = "pre-migration"
    # How many pre-migration copies to keep. Each is a full copy of the database, so this is
    # a disk-space bound, not a retention policy — restic owns real history.
    pre_migration_keep: int = Field(default=10, ge=1, le=100)

    # --- Logging ---------------------------------------------------------------
    # A typo'd level must fail at boot, not silently disable logging — see the validator
    # below, matching the instance_timezone validator's posture.
    log_level: str = "INFO"

    @property
    def dev_mailbox_dir(self) -> Path:
        return self.data_dir / "dev-mail"

    @property
    def checkpoint_root(self) -> Path:
        if self.checkpoint_dir is not None:
            return self.checkpoint_dir
        return self.data_dir / "checkpoints"

    @property
    def attachment_root(self) -> Path:
        if self.attachments_dir is not None:
            return self.attachments_dir
        return self.data_dir / "attachments"

    def session_window(self, *, is_steward: bool) -> timedelta:
        """How long a session stays live past its last_seen_at."""
        days = self.steward_session_ttl_days if is_steward else self.session_ttl_days
        return timedelta(days=days)

    @field_validator("setup_code", mode="before")
    @classmethod
    def _blank_setup_code_is_unset(cls, value: Any) -> Any:  # noqa: ANN401 -- pydantic before-validator: raw pre-validation input, type unconstrained by design
        """Treat `EVERTOLD_SETUP_CODE=""` (the `.env.example` default) as unset."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("setup_code")
    @classmethod
    def _setup_code_is_long_enough(cls, value: str | None) -> str | None:
        """A chosen setup code guards a public route, so a short one fails at boot."""
        if value is None:
            return None
        length = len(normalise_setup_code(value))
        if length == 0:
            return None
        if length < SETUP_CODE_MIN_CHARS:
            raise ValueError(
                "EVERTOLD_SETUP_CODE needs at least 12 letters or digits (spaces and hyphens "
                "do not count). Leave it blank and one is minted for you."
            )
        return value

    @field_validator("static_dir", mode="before")
    @classmethod
    def _blank_static_dir_is_unset(cls, value: Any) -> Any:  # noqa: ANN401 -- pydantic before-validator: raw pre-validation input, type unconstrained by design
        """Treat `EVERTOLD_STATIC_DIR=""` as unset rather than as `Path(".")`.

        Without this, an empty env var would mount the SPA catch-all against the
        backend's own working directory and serve the source tree.
        """
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("checkpoint_dir", mode="before")
    @classmethod
    def _blank_checkpoint_dir_is_unset(cls, value: Any) -> Any:  # noqa: ANN401 -- pydantic before-validator: raw pre-validation input, type unconstrained by design
        """Treat `EVERTOLD_CHECKPOINT_DIR=""` as unset rather than as `Path(".")`.

        Without this, an empty env var would point checkpoints at the backend's own
        working directory and snapshot the source tree.
        """
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("attachments_dir", mode="before")
    @classmethod
    def _blank_attachments_dir_is_unset(cls, value: Any) -> Any:  # noqa: ANN401 -- pydantic before-validator: raw pre-validation input, type unconstrained by design
        """Treat `EVERTOLD_ATTACHMENTS_DIR=""` as unset rather than as `Path(".")`.

        Without this, an empty env var would point attachments at the backend's own
        working directory and write blobs into the source tree.
        """
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("trusted_proxy", mode="before")
    @classmethod
    def _legacy_trusted_proxy_values(cls, value: Any) -> Any:  # noqa: ANN401 -- pydantic before-validator: raw pre-validation input, type unconstrained by design
        """Map the old boolean spellings onto the enum; unknown strings fail at boot."""
        if isinstance(value, bool):
            return "cloudflare" if value else "off"
        if isinstance(value, str):
            cleaned = value.strip().lower()
            return _PROXY_TRUST_ALIASES.get(cleaned, cleaned)
        return value

    @field_validator("public_base_url", "source_url")
    @classmethod
    def _url_is_absolute_http(cls, value: str, info: ValidationInfo) -> str:
        """Claim links are built from `public_base_url`; the About screen links `source_url`."""
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError(
                f"EVERTOLD_{(info.field_name or '').upper()} must be an absolute http(s) URL, "
                "e.g. https://evertold.example.org."
            )
        return value

    @field_validator("dev_session_token", mode="before")
    @classmethod
    def _blank_dev_session_token_is_unset(cls, value: Any) -> Any:  # noqa: ANN401 -- pydantic before-validator: raw pre-validation input, type unconstrained by design
        """Treat `EVERTOLD_DEV_SESSION_TOKEN=""` (the `.env.example` default) as unset."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("transcriber_token", mode="before")
    @classmethod
    def _blank_transcriber_token_is_unset(cls, value: Any) -> Any:  # noqa: ANN401 -- pydantic before-validator: raw pre-validation input, type unconstrained by design
        """Treat `EVERTOLD_TRANSCRIBER_TOKEN=""` (the `.env.example` default) as unset."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @property
    def transcription_available(self) -> bool:
        """The *host* can accept a worker. The family's own choice is the Steward switch;
        the effective answer is `features.transcription_enabled(session)`, never this alone."""
        return self.transcriber_token is not None

    def insecure_setting_warnings(self) -> list[str]:
        """Every setting that weakens a deployment, phrased for the operator. Logged at boot
        whatever the mode, because `_dev_surfaces_refused_in_production` only guards https
        deployments."""
        checks = (
            (
                self.dev_seed,
                "EVERTOLD_DEV_SEED is on: a Steward session is seeded from "
                "EVERTOLD_DEV_SESSION_TOKEN.",
            ),
            (
                self.dev_mailbox,
                "EVERTOLD_DEV_MAILBOX is on: email is written to data/dev-mail instead of "
                "being sent.",
            ),
            (
                self.dev_mailbox_api,
                "EVERTOLD_DEV_MAILBOX_API is on: /api/dev/mailbox shows every emailed link "
                "to anyone, with no sign-in.",
            ),
            (
                self.dev_seed_api,
                "EVERTOLD_DEV_SEED_API is on: /api/dev/bulk-entries lets anyone write "
                "entries, with no sign-in.",
            ),
            (
                self.csp_report_only,
                "EVERTOLD_CSP_REPORT_ONLY is on: the Content-Security-Policy is reported, "
                "not enforced.",
            ),
            (
                not self.cookie_secure,
                "EVERTOLD_COOKIE_SECURE=0: sign-in cookies travel over plain http; anyone on "
                "the network path can copy them. Use only on a trusted LAN or for local "
                "development.",
            ),
            (
                self.smtp_host is not None and _is_placeholder_host(self.public_base_url),
                f"EVERTOLD_PUBLIC_BASE_URL is still a placeholder ({self.public_base_url}): "
                "emailed links will not reach this instance.",
            ),
        )
        return [message for condition, message in checks if condition]

    @model_validator(mode="after")
    def _dev_surfaces_refused_in_production(self) -> Self:
        """Refuse to boot with a dev-only surface where it would be reachable.

        `cookie_secure` is the production signal: it is on in every https deployment and
        only ever turned off for plain-http local work. Each dev flag below either mints a
        Steward credential or exposes an unauthenticated route, so a prod `.env` that copied
        one must fail at boot rather than serve. Separately, the seeded Steward session must
        use a token the operator chose — a fixed value in source is a public credential even
        on a LAN-bound dev server. Error messages never echo the token itself.
        """
        if self.cookie_secure:
            enabled = [
                name
                for name, on in (
                    ("EVERTOLD_DEV_SEED", self.dev_seed),
                    ("EVERTOLD_DEV_MAILBOX_API", self.dev_mailbox_api),
                    ("EVERTOLD_DEV_SEED_API", self.dev_seed_api),
                )
                if on
            ]
            if enabled:
                raise ValueError(
                    f"{', '.join(enabled)} must be off when EVERTOLD_COOKIE_SECURE=1: "
                    "dev-only surfaces are refused on an https deployment."
                )
        if self.dev_seed and (
            self.dev_session_token is None or self.dev_session_token in _PUBLIC_DEV_TOKENS
        ):
            raise ValueError(
                "EVERTOLD_DEV_SEED=1 needs EVERTOLD_DEV_SESSION_TOKEN set to a private value "
                "of your own; the old built-in default is public."
            )
        return self

    @field_validator("smtp_use_ssl")
    @classmethod
    def _ssl_and_starttls_are_exclusive(cls, value: bool, info: ValidationInfo) -> bool:
        """Refuse the one SMTP misconfiguration that fails *late*.

        Implicit TLS plus STARTTLS is not a slow path or a warning — the relay rejects the
        second handshake and every nudge dead-letters hours later. Caught at boot instead.
        """
        if value and info.data.get("smtp_use_tls", True):
            raise ValueError("Set EVERTOLD_SMTP_USE_TLS=0 when using EVERTOLD_SMTP_USE_SSL=1.")
        return value

    @field_validator("instance_timezone")
    @classmethod
    def _instance_timezone_must_be_known(cls, value: str) -> str:
        """A typo'd zone must fail at boot, not at 8am on Sunday inside a background thread."""
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("EVERTOLD_INSTANCE_TIMEZONE is not a known timezone name.") from exc
        return value

    @field_validator("log_level")
    @classmethod
    def _log_level_must_be_known(cls, value: str) -> str:
        """A typo'd level must fail at boot, not silently disable logging."""
        valid = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if value.upper() not in valid:
            raise ValueError(f"EVERTOLD_LOG_LEVEL must be one of {sorted(valid)}.")
        return value.upper()

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.data_dir / 'evertold.db'}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
