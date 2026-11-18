"""Limiter internals: per-bucket windows, failure-only counting, IPv6 /64 bucketing."""

from datetime import timedelta

import pytest
from starlette.requests import Request

from evertold.auth import ratelimit
from evertold.auth.ratelimit import (
    RateLimit,
    RateLimiter,
    _bucket_address,
    client_bucket,
    session_bucket,
)
from evertold.models.base import utcnow

_HOUR = RateLimit(max_attempts=5, window=timedelta(hours=1))
_MINUTE = RateLimit(max_attempts=5, window=timedelta(minutes=1))


def test_prune_keeps_long_window_buckets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ratelimit, "_PRUNE_THRESHOLD", 3)
    limiter = RateLimiter()
    t0 = utcnow()
    limiter.check("login:a", _HOUR, now=t0)
    limiter.check("login:a", _HOUR, now=t0)
    limiter.check("sync:1", _MINUTE, now=t0)
    limiter.check("sync:2", _MINUTE, now=t0)

    limiter.check("sync:3", _MINUTE, now=t0 + timedelta(minutes=2))

    assert "login:a" in limiter._buckets
    assert limiter._buckets["login:a"].attempts == 2
    assert "sync:1" not in limiter._buckets


def test_blocked_and_record() -> None:
    limiter = RateLimiter()
    t0 = utcnow()
    for _ in range(_MINUTE.max_attempts - 1):
        limiter.record("b", _MINUTE, now=t0)
    assert limiter.blocked("b", _MINUTE, now=t0) is False

    limiter.record("b", _MINUTE, now=t0)

    assert limiter.blocked("b", _MINUTE, now=t0) is True
    assert limiter.blocked("b", _MINUTE, now=t0 + timedelta(minutes=1)) is False


def test_blocked_records_nothing() -> None:
    limiter = RateLimiter()

    assert limiter.blocked("never", _MINUTE) is False
    assert "never" not in limiter._buckets


def test_bucket_address_ipv6_collapses_to_64() -> None:
    assert _bucket_address("2001:db8::1") == _bucket_address("2001:db8::ffff:1")
    assert _bucket_address("2001:db8:0:1::1") != _bucket_address("2001:db8::1")


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("203.0.113.5", "203.0.113.5"),
        ("unknown", "unknown"),
        ("::ffff:203.0.113.5", "203.0.113.5"),
    ],
)
def test_bucket_address_ipv4_and_unknown_unchanged(address: str, expected: str) -> None:
    assert _bucket_address(address) == expected


def _request(host: str) -> Request:
    return Request({"type": "http", "client": (host, 12345), "headers": []})


def test_bucket_builders_collapse_ipv6_to_64() -> None:
    first, second = _request("2001:db8::1"), _request("2001:db8::abcd")

    assert client_bucket(first, "login") == client_bucket(second, "login")
    assert session_bucket(first, "sync", session_id=None) == session_bucket(
        second, "sync", session_id=None
    )
