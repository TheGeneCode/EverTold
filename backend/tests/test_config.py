from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from evertold.config import ProxyTrust, Settings, get_settings


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> Iterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_get_settings_default_data_dir_is_relative(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVERTOLD_DATA_DIR", raising=False)

    settings = get_settings()

    assert settings.data_dir == Path("data")
    assert settings.static_dir is None


def test_get_settings_is_memoized_across_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """lru_cache means a later env change is NOT picked up without cache_clear()."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", "first")

    first = get_settings()
    monkeypatch.setenv("EVERTOLD_DATA_DIR", "second")
    second = get_settings()

    assert first is second
    assert second.data_dir == Path("first")


def test_get_settings_cache_clear_picks_up_new_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", "first")
    get_settings()

    monkeypatch.setenv("EVERTOLD_DATA_DIR", "second")
    get_settings.cache_clear()
    refreshed = get_settings()

    assert refreshed.data_dir == Path("second")


def test_data_dir_empty_string_resolves_to_current_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", "")

    settings = get_settings()

    assert settings.data_dir == Path()
    assert settings.database_url == "sqlite:///evertold.db"


@pytest.mark.parametrize(
    "raw_dir",
    [
        "nested/two/three",
        "dir with spaces",
        "dir-with-üñïçødé",
    ],
    ids=["nested-path", "path-with-space", "unicode-path"],
)
def test_database_url_embeds_data_dir_variants(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, raw_dir: str
) -> None:
    target = tmp_path / raw_dir
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(target))

    settings = get_settings()

    assert settings.data_dir == target
    assert settings.database_url == f"sqlite:///{target / 'evertold.db'}"


def test_static_dir_defaults_to_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVERTOLD_STATIC_DIR", raising=False)

    settings = Settings()

    assert settings.static_dir is None


def test_static_dir_reads_from_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("EVERTOLD_STATIC_DIR", str(tmp_path / "static"))

    settings = get_settings()

    assert settings.static_dir == tmp_path / "static"


def test_purge_defaults_are_off_and_thirty_days(monkeypatch: pytest.MonkeyPatch) -> None:
    """The only hard-delete path in v1 must be inert unless explicitly turned on."""
    monkeypatch.delenv("EVERTOLD_PURGE_ENABLED", raising=False)
    monkeypatch.delenv("EVERTOLD_PURGE_RETENTION_DAYS", raising=False)

    settings = Settings()

    assert settings.purge_enabled is False
    assert settings.purge_retention_days == 30


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("true", True), ("1", True), ("false", False), ("0", False)],
)
def test_purge_enabled_env_var_bool_coercion(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: bool
) -> None:
    monkeypatch.setenv("EVERTOLD_PURGE_ENABLED", raw)

    assert Settings().purge_enabled is expected


def test_purge_retention_days_non_numeric_string_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """No silent fallback: a typo'd env var must fail loudly at settings construction,
    not surface later as a confusing `TypeError`/`OverflowError` inside the purge job."""
    monkeypatch.setenv("EVERTOLD_PURGE_RETENTION_DAYS", "not-a-number")

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize("bad_value", ["0", "-5", "1000000000"])
def test_purge_retention_days_out_of_range_is_rejected(
    monkeypatch: pytest.MonkeyPatch, bad_value: str
) -> None:
    """The retention window is bounded, for the same reason `EVERTOLD_STATIC_DIR=""` is.

    0 or negative would make the cutoff land on or after "now", deleting trash the moment
    the job ran and voiding the 30-day promise on a typo. A value past `timedelta`'s
    ~999,999,999-day ceiling used to surface as an uncaught OverflowError inside the purge
    job. Both now fail loudly at settings construction.
    """
    monkeypatch.setenv("EVERTOLD_PURGE_RETENTION_DAYS", bad_value)

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize("good_value", ["1", "30", "36500"])
def test_purge_retention_days_accepts_the_supported_range(
    monkeypatch: pytest.MonkeyPatch, good_value: str
) -> None:
    monkeypatch.setenv("EVERTOLD_PURGE_RETENTION_DAYS", good_value)

    assert Settings().purge_retention_days == int(good_value)


def test_ssl_and_starttls_together_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_SMTP_USE_SSL", "true")
    monkeypatch.setenv("EVERTOLD_SMTP_USE_TLS", "true")

    with pytest.raises(ValidationError):
        Settings()


def test_dev_mailbox_dir_follows_data_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", "/tmp/x")

    settings = get_settings()

    assert settings.dev_mailbox_dir == Path("/tmp/x/dev-mail")


def test_instance_timezone_defaults_to_utc(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVERTOLD_INSTANCE_TIMEZONE", raising=False)

    assert Settings().instance_timezone == "UTC"


def test_bad_instance_timezone_is_refused_at_boot(monkeypatch: pytest.MonkeyPatch) -> None:
    """A typo'd zone must fail at boot, not at 8am on Sunday inside a background thread."""
    monkeypatch.setenv("EVERTOLD_INSTANCE_TIMEZONE", "Mars/Olympus")

    with pytest.raises(ValidationError):
        Settings()


def test_log_level_defaults_to_info(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVERTOLD_LOG_LEVEL", raising=False)

    assert Settings().log_level == "INFO"


@pytest.mark.parametrize("code", ["ABC", "ABCD-EFGH-JKL"])
def test_setup_code_floor(code: str) -> None:
    with pytest.raises(ValidationError) as excinfo:
        Settings(setup_code=code)

    assert code not in str(excinfo.value)
    assert "at least 12" in str(excinfo.value)


@pytest.mark.parametrize("code", ["ABCD-EFGH-JKLM", " abcd efgh jklm "])
def test_setup_code_floor_accepts_twelve(code: str) -> None:
    assert Settings(setup_code=code).setup_code == code


@pytest.mark.parametrize("code", ["---", " - "])
def test_setup_code_all_separators_is_unset(code: str) -> None:
    assert Settings(setup_code=code).setup_code is None


def test_invalid_log_level_is_refused_at_boot(monkeypatch: pytest.MonkeyPatch) -> None:
    """A typo'd level must fail at boot, not silently disable logging."""
    monkeypatch.setenv("EVERTOLD_LOG_LEVEL", "verbose")

    with pytest.raises(ValidationError):
        Settings()


def test_log_level_is_case_insensitive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_LOG_LEVEL", "debug")

    assert Settings().log_level == "DEBUG"


@pytest.mark.parametrize(
    ("field", "env_var", "bad_value"),
    [
        ("digest_weekday", "EVERTOLD_DIGEST_WEEKDAY", "7"),
        ("digest_hour", "EVERTOLD_DIGEST_HOUR", "24"),
        ("digest_max_items", "EVERTOLD_DIGEST_MAX_ITEMS", "0"),
        ("digest_tick_minutes", "EVERTOLD_DIGEST_TICK_MINUTES", "0"),
    ],
)
def test_digest_settings_are_bounded(
    monkeypatch: pytest.MonkeyPatch, field: str, env_var: str, bad_value: str
) -> None:
    monkeypatch.setenv(env_var, bad_value)

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize(
    ("field", "env_var", "good_value"),
    [
        ("digest_weekday", "EVERTOLD_DIGEST_WEEKDAY", "0"),
        ("digest_weekday", "EVERTOLD_DIGEST_WEEKDAY", "6"),
        ("digest_hour", "EVERTOLD_DIGEST_HOUR", "0"),
        ("digest_hour", "EVERTOLD_DIGEST_HOUR", "23"),
        ("digest_max_items", "EVERTOLD_DIGEST_MAX_ITEMS", "1"),
        ("digest_max_items", "EVERTOLD_DIGEST_MAX_ITEMS", "200"),
        ("digest_tick_minutes", "EVERTOLD_DIGEST_TICK_MINUTES", "1"),
        ("digest_tick_minutes", "EVERTOLD_DIGEST_TICK_MINUTES", "1440"),
    ],
)
def test_digest_settings_accept_the_supported_range(
    monkeypatch: pytest.MonkeyPatch, field: str, env_var: str, good_value: str
) -> None:
    """The floor and ceiling `config.py` declares (`ge`/`le`) for each digest field must both
    still be accepted — `test_digest_settings_are_bounded` above only proves one step past
    each edge is rejected, not that the edge itself is not an off-by-one."""
    monkeypatch.setenv(env_var, good_value)

    assert getattr(Settings(), field) == int(good_value)


# --- ops-backups-deploy phase 2: edge trust & security header settings -------------------
# None of these had a bounds test before this phase's QA pass — the fields themselves
# (config.py) already declare `ge`/`le`, but nothing pinned the edges or the off-by-one.


@pytest.mark.parametrize(
    ("field", "env_var", "bad_value"),
    [
        ("hsts_max_age_seconds", "EVERTOLD_HSTS_MAX_AGE_SECONDS", "-1"),
        ("hsts_max_age_seconds", "EVERTOLD_HSTS_MAX_AGE_SECONDS", "63072001"),
        ("max_request_bytes", "EVERTOLD_MAX_REQUEST_BYTES", "1023"),
        ("max_request_bytes", "EVERTOLD_MAX_REQUEST_BYTES", "1073741825"),
        ("max_upload_bytes", "EVERTOLD_MAX_UPLOAD_BYTES", "1023"),
        ("max_upload_bytes", "EVERTOLD_MAX_UPLOAD_BYTES", "4294967297"),
        ("max_attachment_bytes", "EVERTOLD_MAX_ATTACHMENT_BYTES", "1023"),
        ("max_attachment_bytes", "EVERTOLD_MAX_ATTACHMENT_BYTES", "1073741825"),
    ],
)
def test_edge_security_settings_are_bounded(
    monkeypatch: pytest.MonkeyPatch, field: str, env_var: str, bad_value: str
) -> None:
    monkeypatch.setenv(env_var, bad_value)

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize(
    ("field", "env_var", "good_value"),
    [
        ("hsts_max_age_seconds", "EVERTOLD_HSTS_MAX_AGE_SECONDS", "0"),
        ("hsts_max_age_seconds", "EVERTOLD_HSTS_MAX_AGE_SECONDS", "63072000"),
        ("max_request_bytes", "EVERTOLD_MAX_REQUEST_BYTES", "1024"),
        ("max_request_bytes", "EVERTOLD_MAX_REQUEST_BYTES", "1073741824"),
        ("max_upload_bytes", "EVERTOLD_MAX_UPLOAD_BYTES", "1024"),
        ("max_upload_bytes", "EVERTOLD_MAX_UPLOAD_BYTES", "4294967296"),
        ("max_attachment_bytes", "EVERTOLD_MAX_ATTACHMENT_BYTES", "1024"),
        ("max_attachment_bytes", "EVERTOLD_MAX_ATTACHMENT_BYTES", "1073741824"),
    ],
)
def test_edge_security_settings_accept_the_supported_range(
    monkeypatch: pytest.MonkeyPatch, field: str, env_var: str, good_value: str
) -> None:
    """Same complement as `test_digest_settings_accept_the_supported_range`: proves the
    edge itself is accepted, not just that one step past it is rejected."""
    monkeypatch.setenv(env_var, good_value)

    assert getattr(Settings(), field) == int(good_value)


# --- sqlite-pragma-tuning phase 2: db_optimize_* settings --------------------------------
# Handoff's own named gap: config.py declares ge=1, le=168 on db_optimize_tick_hours but
# nothing pinned the edges or the off-by-one before this pass.


def test_db_optimize_defaults_are_on_and_daily(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVERTOLD_DB_OPTIMIZE_ENABLED", raising=False)
    monkeypatch.delenv("EVERTOLD_DB_OPTIMIZE_TICK_HOURS", raising=False)

    settings = Settings()

    assert settings.db_optimize_enabled is True
    assert settings.db_optimize_tick_hours == 24


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("true", True), ("1", True), ("false", False), ("0", False)],
)
def test_db_optimize_enabled_env_var_bool_coercion(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: bool
) -> None:
    monkeypatch.setenv("EVERTOLD_DB_OPTIMIZE_ENABLED", raw)

    assert Settings().db_optimize_enabled is expected


@pytest.mark.parametrize("bad_value", ["0", "-5", "169", "not-a-number"])
def test_db_optimize_tick_hours_out_of_range_is_rejected(
    monkeypatch: pytest.MonkeyPatch, bad_value: str
) -> None:
    """0 or negative would fire the tick in a hot loop; SQLite documents "once per day or
    once per hour" as the sane range for a long-lived connection, so 168 (one week) is
    already a generous ceiling -- one step past it (169) must still be refused, not
    silently accepted as "less often than recommended but not wrong"."""
    monkeypatch.setenv("EVERTOLD_DB_OPTIMIZE_TICK_HOURS", bad_value)

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize("good_value", ["1", "24", "168"])
def test_db_optimize_tick_hours_accepts_the_supported_range(
    monkeypatch: pytest.MonkeyPatch, good_value: str
) -> None:
    """Complements `test_db_optimize_tick_hours_out_of_range_is_rejected`: proves the edge
    itself (1 and 168) is accepted, not just that one step past it is rejected."""
    monkeypatch.setenv("EVERTOLD_DB_OPTIMIZE_TICK_HOURS", good_value)

    assert Settings().db_optimize_tick_hours == int(good_value)


@pytest.mark.parametrize(
    ("field", "env_var", "raw", "expected"),
    [
        ("csp_report_only", "EVERTOLD_CSP_REPORT_ONLY", "true", True),
        ("csp_report_only", "EVERTOLD_CSP_REPORT_ONLY", "0", False),
    ],
)
def test_edge_security_bool_settings_env_coercion(
    monkeypatch: pytest.MonkeyPatch, field: str, env_var: str, raw: str, expected: bool
) -> None:
    monkeypatch.setenv(env_var, raw)

    assert getattr(Settings(), field) is expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1", ProxyTrust.cloudflare),
        ("true", ProxyTrust.cloudflare),
        ("0", ProxyTrust.off),
        ("false", ProxyTrust.off),
        ("", ProxyTrust.off),
        ("forwarded", ProxyTrust.forwarded),
        ("Cloudflare", ProxyTrust.cloudflare),
    ],
)
def test_trusted_proxy_aliases(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: ProxyTrust
) -> None:
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", raw)

    assert Settings().trusted_proxy is expected


def test_trusted_proxy_unknown_value_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "caddy")

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize("bad", ["0", "6"])
def test_trusted_proxy_hops_out_of_range_refused(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY_HOPS", bad)

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize("good", ["1", "5"])
def test_trusted_proxy_hops_edges_accepted(monkeypatch: pytest.MonkeyPatch, good: str) -> None:
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY_HOPS", good)

    assert Settings().trusted_proxy_hops == int(good)


@pytest.mark.parametrize("bad", ["ftp://x", "evertold.example.org", "https://"])
def test_public_base_url_must_be_absolute_http(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    monkeypatch.setenv("EVERTOLD_PUBLIC_BASE_URL", bad)

    with pytest.raises(ValidationError):
        Settings()


def test_public_base_url_accepts_lan_http(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_PUBLIC_BASE_URL", "http://192.168.1.5:8081")

    assert Settings().public_base_url == "http://192.168.1.5:8081"


def test_insecure_setting_warnings_default_is_empty() -> None:
    assert Settings().insecure_setting_warnings() == []


@pytest.mark.parametrize(
    ("env", "needle"),
    [
        (
            {
                "EVERTOLD_DEV_SEED": "1",
                "EVERTOLD_COOKIE_SECURE": "0",
                "EVERTOLD_DEV_SESSION_TOKEN": "a-private-token",
            },
            "EVERTOLD_DEV_SEED is on",
        ),
        ({"EVERTOLD_DEV_MAILBOX": "1"}, "EVERTOLD_DEV_MAILBOX is on"),
        (
            {"EVERTOLD_DEV_MAILBOX_API": "1", "EVERTOLD_COOKIE_SECURE": "0"},
            "EVERTOLD_DEV_MAILBOX_API is on",
        ),
        (
            {"EVERTOLD_DEV_SEED_API": "1", "EVERTOLD_COOKIE_SECURE": "0"},
            "EVERTOLD_DEV_SEED_API is on",
        ),
        ({"EVERTOLD_CSP_REPORT_ONLY": "1"}, "EVERTOLD_CSP_REPORT_ONLY is on"),
        ({"EVERTOLD_COOKIE_SECURE": "0"}, "EVERTOLD_COOKIE_SECURE=0"),
        ({"EVERTOLD_SMTP_HOST": "mail.test"}, "EVERTOLD_PUBLIC_BASE_URL is still a placeholder"),
    ],
)
def test_insecure_setting_warnings_each_flag(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], needle: str
) -> None:
    """Each condition alone yields one message naming its env var. Dev flags that the
    production validator refuses need cookie_secure off, which adds its own warning, so
    those cases are filtered to the message under test."""
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    warnings = Settings().insecure_setting_warnings()

    assert [w for w in warnings if needle in w] != []
    if "EVERTOLD_COOKIE_SECURE" not in env:
        assert len(warnings) == 1


def test_trusted_proxy_and_csp_report_only_default_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both must default to the safe-closed position: an operator who never touches these
    env vars must not accidentally trust forged proxy headers or silently soften the CSP."""
    monkeypatch.delenv("EVERTOLD_TRUSTED_PROXY", raising=False)
    monkeypatch.delenv("EVERTOLD_CSP_REPORT_ONLY", raising=False)

    settings = Settings()

    assert settings.trusted_proxy is ProxyTrust.off
    assert settings.csp_report_only is False


# --- device-session-per-browser phase 3: device_key_ttl_days ------------------------------
# Same `ge=1, le=3650` shape as `session_ttl_days`/`steward_session_ttl_days`, and the same
# gap the db_optimize precedent above closed: nothing pinned the edges, the off-by-one past
# them, or the default before this pass.


def test_device_key_ttl_days_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVERTOLD_DEVICE_KEY_TTL_DAYS", raising=False)

    assert Settings().device_key_ttl_days == 730


@pytest.mark.parametrize("bad_value", ["0", "-1", "3651", "not-a-number"])
def test_device_key_ttl_days_out_of_range_is_rejected(
    monkeypatch: pytest.MonkeyPatch, bad_value: str
) -> None:
    """0 or negative would forget every browser instantly (same reasoning the field's own
    comment gives for `session_ttl_days`); one step past the 3650-day ceiling must still be
    refused, not silently accepted."""
    monkeypatch.setenv("EVERTOLD_DEVICE_KEY_TTL_DAYS", bad_value)

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize("good_value", ["1", "730", "3650"])
def test_device_key_ttl_days_accepts_the_supported_range(
    monkeypatch: pytest.MonkeyPatch, good_value: str
) -> None:
    """Complements the rejection test: proves the edges themselves (1 and 3650) are
    accepted, not just that one step past each is rejected."""
    monkeypatch.setenv("EVERTOLD_DEVICE_KEY_TTL_DAYS", good_value)

    assert Settings().device_key_ttl_days == int(good_value)


def test_device_cookie_name_defaults_and_is_distinct_from_the_session_cookie(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("EVERTOLD_DEVICE_COOKIE_NAME", raising=False)

    settings = Settings()

    assert settings.device_cookie_name == "evertold_device"
    assert settings.device_cookie_name != settings.session_cookie_name


# --- ops-backups-deploy phase 3: log_level and per-minute rate-limit bounds --------------


@pytest.mark.parametrize(
    "raw",
    [" INFO ", "", "WARN"],
    ids=["whitespace-padded", "empty-string", "valid-looking-but-wrong-name"],
)
def test_log_level_rejects_near_miss_strings(monkeypatch: pytest.MonkeyPatch, raw: str) -> None:
    """Equivalence-partition near-misses: none of these are silently accepted, coerced, or
    left to fall through to a default — each must fail loudly at boot, same as `verbose`."""
    monkeypatch.setenv("EVERTOLD_LOG_LEVEL", raw)

    with pytest.raises(ValidationError):
        Settings()


def test_log_level_mixed_case_is_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_LOG_LEVEL", "WaRnInG")

    assert Settings().log_level == "WARNING"


@pytest.mark.parametrize("bad_value", [None, 123], ids=["none", "non-string-type"])
def test_log_level_rejects_non_string_types(bad_value: object) -> None:
    """Env vars are always strings, so these can only be reached via direct construction —
    still worth pinning, since `field_validator` calls `.upper()` unconditionally and would
    raise `AttributeError` instead of `ValidationError` if pydantic's own type check ever
    stopped running first."""
    with pytest.raises(ValidationError):
        Settings(log_level=bad_value)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("field", "env_var"),
    [
        ("sync_attempts_per_minute", "EVERTOLD_SYNC_ATTEMPTS_PER_MINUTE"),
        ("search_attempts_per_minute", "EVERTOLD_SEARCH_ATTEMPTS_PER_MINUTE"),
    ],
)
@pytest.mark.parametrize("bad_value", ["9", "10001"], ids=["one-below-floor", "one-above-ceiling"])
def test_per_minute_rate_limits_are_bounded(
    monkeypatch: pytest.MonkeyPatch, field: str, env_var: str, bad_value: str
) -> None:
    monkeypatch.setenv(env_var, bad_value)

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize(
    ("field", "env_var"),
    [
        ("sync_attempts_per_minute", "EVERTOLD_SYNC_ATTEMPTS_PER_MINUTE"),
        ("search_attempts_per_minute", "EVERTOLD_SEARCH_ATTEMPTS_PER_MINUTE"),
    ],
)
@pytest.mark.parametrize("good_value", ["10", "120", "10000"], ids=["floor", "nominal", "ceiling"])
def test_per_minute_rate_limits_accept_the_supported_range(
    monkeypatch: pytest.MonkeyPatch, field: str, env_var: str, good_value: str
) -> None:
    monkeypatch.setenv(env_var, good_value)

    assert getattr(Settings(), field) == int(good_value)


@pytest.mark.parametrize(
    ("field", "env_var"),
    [
        ("sync_attempts_per_minute", "EVERTOLD_SYNC_ATTEMPTS_PER_MINUTE"),
        ("search_attempts_per_minute", "EVERTOLD_SEARCH_ATTEMPTS_PER_MINUTE"),
    ],
)
@pytest.mark.parametrize("bad_value", ["abc", "10.5"], ids=["non-numeric", "float-string"])
def test_per_minute_rate_limits_reject_non_integer_strings(
    monkeypatch: pytest.MonkeyPatch, field: str, env_var: str, bad_value: str
) -> None:
    monkeypatch.setenv(env_var, bad_value)

    with pytest.raises(ValidationError):
        Settings()


def test_per_minute_rate_limit_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVERTOLD_SYNC_ATTEMPTS_PER_MINUTE", raising=False)
    monkeypatch.delenv("EVERTOLD_SEARCH_ATTEMPTS_PER_MINUTE", raising=False)

    settings = Settings()

    assert settings.sync_attempts_per_minute == 120
    assert settings.search_attempts_per_minute == 60


# --- ops-backups-deploy phase 5: backup staleness threshold bounds -----------------------
# Like the digest/rate-limit fields above, `backup_status.py`'s two thresholds declare
# `ge`/`le` in config.py but had no test pinning the edge or the off-by-one.


@pytest.mark.parametrize(
    ("field", "env_var", "bad_value"),
    [
        ("backup_litestream_stale_minutes", "EVERTOLD_BACKUP_LITESTREAM_STALE_MINUTES", "4"),
        ("backup_litestream_stale_minutes", "EVERTOLD_BACKUP_LITESTREAM_STALE_MINUTES", "10081"),
        ("backup_restic_stale_hours", "EVERTOLD_BACKUP_RESTIC_STALE_HOURS", "0"),
        ("backup_restic_stale_hours", "EVERTOLD_BACKUP_RESTIC_STALE_HOURS", "721"),
    ],
)
def test_backup_staleness_thresholds_are_bounded(
    monkeypatch: pytest.MonkeyPatch, field: str, env_var: str, bad_value: str
) -> None:
    monkeypatch.setenv(env_var, bad_value)

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize(
    ("field", "env_var", "good_value"),
    [
        ("backup_litestream_stale_minutes", "EVERTOLD_BACKUP_LITESTREAM_STALE_MINUTES", "5"),
        ("backup_litestream_stale_minutes", "EVERTOLD_BACKUP_LITESTREAM_STALE_MINUTES", "10080"),
        ("backup_restic_stale_hours", "EVERTOLD_BACKUP_RESTIC_STALE_HOURS", "1"),
        ("backup_restic_stale_hours", "EVERTOLD_BACKUP_RESTIC_STALE_HOURS", "720"),
    ],
)
def test_backup_staleness_thresholds_accept_the_supported_range(
    monkeypatch: pytest.MonkeyPatch, field: str, env_var: str, good_value: str
) -> None:
    monkeypatch.setenv(env_var, good_value)

    assert getattr(Settings(), field) == int(good_value)


def test_backup_staleness_threshold_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVERTOLD_BACKUP_LITESTREAM_STALE_MINUTES", raising=False)
    monkeypatch.delenv("EVERTOLD_BACKUP_RESTIC_STALE_HOURS", raising=False)

    settings = Settings()

    assert settings.backup_litestream_stale_minutes == 60
    assert settings.backup_restic_stale_hours == 36


# --- ops-backups-deploy phase 6: pre-migration backup retention bound ---------------------
# Same gap as the staleness thresholds above: `ops/migrate.py`'s prune() count comes from a
# `ge`/`le`-bounded field with no test pinning the edge or the off-by-one.


@pytest.mark.parametrize(
    "bad_value",
    ["0", "101"],
)
def test_pre_migration_keep_is_bounded(monkeypatch: pytest.MonkeyPatch, bad_value: str) -> None:
    monkeypatch.setenv("EVERTOLD_PRE_MIGRATION_KEEP", bad_value)

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize(
    "good_value",
    ["1", "100"],
)
def test_pre_migration_keep_accepts_the_supported_range(
    monkeypatch: pytest.MonkeyPatch, good_value: str
) -> None:
    monkeypatch.setenv("EVERTOLD_PRE_MIGRATION_KEEP", good_value)

    assert Settings().pre_migration_keep == int(good_value)


def test_pre_migration_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVERTOLD_PRE_MIGRATION_KEEP", raising=False)
    monkeypatch.delenv("EVERTOLD_PRE_MIGRATION_DIRNAME", raising=False)

    settings = Settings()

    assert settings.pre_migration_keep == 10
    assert settings.pre_migration_dirname == "pre-migration"


# --- Dev-only surfaces refused on https deployments ----------------------------------------


@pytest.mark.parametrize("flag", ["dev_seed", "dev_mailbox_api", "dev_seed_api"])
def test_each_dev_surface_is_refused_when_cookie_secure_is_on(flag: str) -> None:
    enabled: dict[str, Any] = {flag: True}
    with pytest.raises(ValidationError, match=f"EVERTOLD_{flag.upper()}"):
        Settings(cookie_secure=True, dev_session_token="private-token", **enabled)


@pytest.mark.parametrize("flag", ["dev_seed", "dev_mailbox_api", "dev_seed_api"])
def test_each_dev_surface_is_allowed_on_plain_http(flag: str) -> None:
    enabled: dict[str, Any] = {flag: True}
    settings = Settings(cookie_secure=False, dev_session_token="private-token", **enabled)

    assert getattr(settings, flag) is True


@pytest.mark.parametrize("token", [None, "", "   ", "dev-steward-token"])
def test_dev_seed_refuses_a_missing_blank_or_public_token(token: str | None) -> None:
    with pytest.raises(ValidationError, match="EVERTOLD_DEV_SESSION_TOKEN"):
        Settings(cookie_secure=False, dev_seed=True, dev_session_token=token)


def test_boot_refusal_never_echoes_secret_settings() -> None:
    """A model-validator error would otherwise print its whole input dict into the log."""
    with pytest.raises(ValidationError) as excinfo:
        Settings(
            cookie_secure=True,
            dev_seed=True,
            dev_session_token="private-token-xyz",
            smtp_password="relay-password-xyz",
        )

    message = str(excinfo.value)
    assert "private-token-xyz" not in message
    assert "relay-password-xyz" not in message


def test_blank_env_token_with_dev_seed_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """`EVERTOLD_DEV_SESSION_TOKEN=` (as left by .env.example) must read as unset, not ''."""
    monkeypatch.setenv("EVERTOLD_COOKIE_SECURE", "0")
    monkeypatch.setenv("EVERTOLD_DEV_SEED", "1")
    monkeypatch.setenv("EVERTOLD_DEV_SESSION_TOKEN", "")

    with pytest.raises(ValidationError, match="EVERTOLD_DEV_SESSION_TOKEN"):
        Settings()


def test_env_sourced_secrets_are_not_echoed_in_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_COOKIE_SECURE", "1")
    monkeypatch.setenv("EVERTOLD_DEV_SEED_API", "1")
    monkeypatch.setenv("EVERTOLD_DEV_SESSION_TOKEN", "env-token-xyz")
    monkeypatch.setenv("EVERTOLD_SMTP_PASSWORD", "env-password-xyz")

    with pytest.raises(ValidationError) as excinfo:
        Settings()

    message = str(excinfo.value)
    assert "EVERTOLD_DEV_SEED_API" in message
    assert "env-token-xyz" not in message
    assert "env-password-xyz" not in message


def test_dev_session_token_is_ignored_while_dev_seed_is_off() -> None:
    """A leftover public token in .env is harmless while nothing mints a session from it."""
    settings = Settings(cookie_secure=True, dev_seed=False, dev_session_token="dev-steward-token")

    assert settings.dev_seed is False


def test_dev_session_token_defaults_to_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVERTOLD_DEV_SESSION_TOKEN", raising=False)

    assert Settings().dev_session_token is None
