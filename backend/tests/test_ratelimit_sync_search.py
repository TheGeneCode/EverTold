"""Sync and search rate limits: per-device-session bucketing, with an address fallback for
the unauthenticated case that `session_bucket` itself still has to guard against.

`sync_attempts_per_minute` and `search_attempts_per_minute` both floor at 10 (`ge=10` on the
`Field`), so every limit here is set to that floor rather than the smaller numbers a looser
setting would allow — the point of each test is the boundary behaviour, not the specific
count.
"""

from datetime import timedelta
from typing import Any

import pytest
from factories import login_as, make_journal, make_person
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.auth.ratelimit import RateLimit, RateLimiter, session_bucket
from evertold.config import get_settings
from evertold.models.base import utcnow

_PULL = "/api/sync/pull"
_SEARCH = "/api/search"


def _make_request(*, client_host: str | None) -> Request:
    """Mirrors test_security_headers.py's `_make_request`; no headers needed here since
    `session_bucket`'s fallback only ever consults `client_ip`'s untrusted-proxy branch."""
    scope: dict[str, Any] = {
        "type": "http",
        "client": (client_host, 12345) if client_host is not None else None,
        "headers": [],
    }
    return Request(scope)


_PUSH = "/api/sync/push"


def _pull(client: TestClient) -> int:
    return client.post(_PULL, json={"cursor": 0}).status_code


def _push(client: TestClient) -> int:
    return client.post(_PUSH, json={"ops": []}).status_code


def _search(client: TestClient) -> int:
    return client.get(_SEARCH, params={"q": "memory"}).status_code


# --------------------------------------------------------------------------- sync


def test_sync_is_rate_limited_per_session(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_SYNC_ATTEMPTS_PER_MINUTE", "10")
    get_settings.cache_clear()
    journaler = make_person(app_db, name="J")
    make_journal(app_db, journaler)
    login_as(client, app_db, journaler)
    attempts = get_settings().sync_attempts_per_minute

    statuses = [_pull(client) for _ in range(attempts + 1)]

    assert statuses[:-1] == [200] * attempts
    assert statuses[-1] == 429


def test_two_sessions_do_not_share_a_sync_bucket(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A whole household behind one NAT shares an address, but never a device session — so
    the NAT case must not throttle a second device."""
    monkeypatch.setenv("EVERTOLD_SYNC_ATTEMPTS_PER_MINUTE", "10")
    get_settings.cache_clear()
    journaler = make_person(app_db, name="J")
    make_journal(app_db, journaler)
    attempts = get_settings().sync_attempts_per_minute
    login_as(client, app_db, journaler, token="device-a")

    for _ in range(attempts):
        assert _pull(client) == 200
    assert _pull(client) == 429

    login_as(client, app_db, journaler, token="device-b")

    assert _pull(client) == 200


def test_sync_limit_window_resets(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_SYNC_ATTEMPTS_PER_MINUTE", "10")
    get_settings.cache_clear()
    journaler = make_person(app_db, name="J")
    make_journal(app_db, journaler)
    login_as(client, app_db, journaler)
    attempts = get_settings().sync_attempts_per_minute

    frozen = utcnow()
    monkeypatch.setattr("evertold.auth.ratelimit.utcnow", lambda: frozen)
    for _ in range(attempts):
        assert _pull(client) == 200
    assert _pull(client) == 429

    monkeypatch.setattr("evertold.auth.ratelimit.utcnow", lambda: frozen + timedelta(minutes=2))

    assert _pull(client) == 200


# -------------------------------------------------------------------------- search


def test_sync_pull_and_push_share_one_combined_budget(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Behavior-pinning, not necessarily a bug per the handoff: `_enforce_sync_rate_limit`
    buckets both routes under the same `"sync"` prefix/session, so alternating pull and push
    calls trips the limit at the COMBINED count, not at `attempts` calls to each
    independently. Flagged in the findings table as a possible product-level starvation
    risk (heavy pull traffic could crowd out a device's push budget), not a code defect.
    """
    monkeypatch.setenv("EVERTOLD_SYNC_ATTEMPTS_PER_MINUTE", "10")
    get_settings.cache_clear()
    journaler = make_person(app_db, name="J")
    make_journal(app_db, journaler)
    login_as(client, app_db, journaler)
    attempts = get_settings().sync_attempts_per_minute

    statuses = []
    for i in range(attempts + 1):
        statuses.append(_pull(client) if i % 2 == 0 else _push(client))

    assert statuses[:-1] == [200] * attempts
    assert statuses[-1] == 429


def test_search_is_rate_limited(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_SEARCH_ATTEMPTS_PER_MINUTE", "10")
    get_settings.cache_clear()
    journaler = make_person(app_db, name="J")
    make_journal(app_db, journaler)
    login_as(client, app_db, journaler)
    attempts = get_settings().search_attempts_per_minute

    statuses = [_search(client) for _ in range(attempts + 1)]

    assert statuses[:-1] == [200] * attempts
    assert statuses[-1] == 429


# ------------------------------------------------------------------ session_bucket (unit)


def test_unauthenticated_caller_falls_back_to_address_bucket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No bypass by omitting a session: the address is still a valid bucket key."""
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "0")
    get_settings.cache_clear()
    request = _make_request(client_host="203.0.113.5")

    bucket = session_bucket(request, "sync", session_id=None)

    assert bucket == "sync:addr:203.0.113.5"


def test_session_bucket_prefers_the_session_id_over_the_address() -> None:
    request = _make_request(client_host="203.0.113.5")

    bucket = session_bucket(request, "sync", session_id="device-session-1")

    assert bucket == "sync:session:device-session-1"


def test_session_bucket_empty_string_session_id_falls_back_to_address() -> None:
    """`session_bucket` tests `if session_id:` (truthiness), not `is not None`. `Session.id`
    is always a `new_id()`-generated UUID today, so `""` is not reachable through any real
    caller — this pins the current fallback behavior for an empty string specifically,
    distinct from `None`, so a future caller that ever DOES pass `""` (e.g. a stripped
    header value) doesn't silently start sharing a per-address bucket instead of erroring
    or getting its own bucket."""
    request = _make_request(client_host="203.0.113.5")

    bucket = session_bucket(request, "sync", session_id="")

    assert bucket == "sync:addr:203.0.113.5"


# --------------------------------------------------------------- RateLimiter.check (unit)


def test_check_fixed_window_boundary_is_inclusive_of_reset() -> None:
    """Pins the `moment - existing.started_at >= limit.window` boundary exactly: one tick
    before the window elapses the bucket must still be counting against the old window, and
    at the exact instant the window elapses it must reset rather than off-by-one either way.
    A fresh `RateLimiter()` instance is used instead of the module singleton so this test
    cannot interact with the `_reset_rate_limiter` autouse fixture's timing.
    """
    rl = RateLimiter()
    limit = RateLimit(max_attempts=2, window=timedelta(minutes=1))
    t0 = utcnow()

    assert rl.check("b", limit, now=t0) is True  # 1st attempt, starts the window
    assert rl.check("b", limit, now=t0) is True  # 2nd attempt, at the limit
    assert rl.check("b", limit, now=t0) is False  # 3rd attempt, over the limit

    one_tick_before = t0 + timedelta(minutes=1) - timedelta(microseconds=1)
    assert rl.check("b", limit, now=one_tick_before) is False  # still the same window

    exactly_at_window = t0 + timedelta(minutes=1)
    assert rl.check("b", limit, now=exactly_at_window) is True  # resets, starts a new window


def test_check_bucket_is_independent_of_other_buckets() -> None:
    rl = RateLimiter()
    limit = RateLimit(max_attempts=1, window=timedelta(minutes=1))
    t0 = utcnow()

    assert rl.check("a", limit, now=t0) is True
    assert rl.check("a", limit, now=t0) is False
    assert rl.check("b", limit, now=t0) is True  # a different bucket has its own budget
