"""`client_ip` / `client_bucket`: who the app believes a request came from.

Pure cells run on a hand-built `Request` with no app fixture. Only the login-limit test
needs the app, to prove the resolved address actually keys the rate-limit bucket.
"""

import time
from typing import Any

import pytest
from factories import make_steward
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from starlette.requests import Request

from evertold.auth.ratelimit import client_bucket, client_ip
from evertold.config import get_settings

_LOGIN = "/api/auth/login"
_PEER = "10.0.0.9"


def _make_request(*, client_host: str | None, headers: dict[str, str]) -> Request:
    """A bare Request with a constructed transport client and headers."""
    encoded_headers = [
        (key.lower().encode("latin-1"), value.encode("latin-1")) for key, value in headers.items()
    ]
    scope: dict[str, Any] = {
        "type": "http",
        "client": (client_host, 12345) if client_host is not None else None,
        "headers": encoded_headers,
    }
    return Request(scope)


def _resolve(
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    headers: dict[str, str],
    *,
    hops: int = 1,
    peer: str | None = _PEER,
) -> str:
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", mode)
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY_HOPS", str(hops))
    get_settings.cache_clear()
    return client_ip(_make_request(client_host=peer, headers=headers))


def test_off_ignores_every_header(monkeypatch: pytest.MonkeyPatch) -> None:
    headers = {"CF-Connecting-IP": "9.9.9.9", "X-Forwarded-For": "1.1.1.1"}

    assert _resolve(monkeypatch, "off", headers) == _PEER


def test_cloudflare_takes_cf_connecting_ip(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _resolve(monkeypatch, "cloudflare", {"CF-Connecting-IP": "203.0.113.5"}) == "203.0.113.5"


def test_cloudflare_never_reads_forwarded_for(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _resolve(monkeypatch, "cloudflare", {"X-Forwarded-For": "198.51.100.7"}) == _PEER


@pytest.mark.parametrize("value", ["not-an-ip", "203.0.113.5:443", "", "   "])
def test_cloudflare_garbage_header_falls_back_to_direct(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    headers = {"CF-Connecting-IP": value, "X-Forwarded-For": "1.1.1.1"}

    assert _resolve(monkeypatch, "cloudflare", headers) == _PEER


def test_forwarded_takes_rightmost_hop(monkeypatch: pytest.MonkeyPatch) -> None:
    headers = {"X-Forwarded-For": "6.6.6.6, 203.0.113.5"}

    assert _resolve(monkeypatch, "forwarded", headers) == "203.0.113.5"


def test_forwarded_strips_whitespace(monkeypatch: pytest.MonkeyPatch) -> None:
    headers = {"X-Forwarded-For": "6.6.6.6 ,   203.0.113.5  "}

    assert _resolve(monkeypatch, "forwarded", headers) == "203.0.113.5"


def test_forwarded_two_hops(monkeypatch: pytest.MonkeyPatch) -> None:
    headers = {"X-Forwarded-For": "6.6.6.6, 203.0.113.5, 10.0.0.2"}

    assert _resolve(monkeypatch, "forwarded", headers, hops=2) == "203.0.113.5"


def test_forwarded_too_few_hops_uses_direct(monkeypatch: pytest.MonkeyPatch) -> None:
    headers = {"X-Forwarded-For": "203.0.113.5"}

    assert _resolve(monkeypatch, "forwarded", headers, hops=2) == _PEER


def test_forwarded_empty_header_uses_direct(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _resolve(monkeypatch, "forwarded", {"X-Forwarded-For": ""}) == _PEER


def test_forwarded_ignores_cf_header(monkeypatch: pytest.MonkeyPatch) -> None:
    headers = {"CF-Connecting-IP": "6.6.6.6", "X-Forwarded-For": "203.0.113.5"}

    assert _resolve(monkeypatch, "forwarded", headers) == "203.0.113.5"


def test_forwarded_ipv6_hop(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _resolve(monkeypatch, "forwarded", {"X-Forwarded-For": "2001:db8::1"}) == "2001:db8::1"


def test_forwarded_long_forged_chain(monkeypatch: pytest.MonkeyPatch) -> None:
    forged = ", ".join(f"10.{i // 65536}.{(i // 256) % 256}.{i % 256}" for i in range(10_000))
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "forwarded")
    get_settings.cache_clear()
    request = _make_request(
        client_host=_PEER, headers={"X-Forwarded-For": f"{forged}, 203.0.113.5"}
    )

    started = time.perf_counter()
    resolved = client_ip(request)
    elapsed = time.perf_counter() - started

    assert resolved == "203.0.113.5"
    assert elapsed < 0.05


@pytest.mark.parametrize("mode", ["off", "cloudflare", "forwarded"])
def test_missing_transport_client_any_mode(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    assert _resolve(monkeypatch, mode, {}, peer=None) == "unknown"


def test_client_bucket_prefixes_the_resolved_ip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "off")
    get_settings.cache_clear()
    request = _make_request(client_host="203.0.113.5", headers={})

    assert client_bucket(request, "login") == "login:203.0.113.5"


def test_login_limit_is_per_forwarded_client(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Behind your own proxy, two different forwarded addresses must not share one bucket."""
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "forwarded")
    get_settings.cache_clear()
    make_steward(app_db, name="Sam", password="correct-horse-battery")
    attempts = get_settings().login_attempts_per_hour
    body = {"display_name": "Sam", "password": "nope-nope-nope"}

    for _ in range(attempts):
        response = client.post(_LOGIN, json=body, headers={"X-Forwarded-For": "1.1.1.1"})
    assert response.status_code == 401
    exhausted = client.post(_LOGIN, json=body, headers={"X-Forwarded-For": "1.1.1.1"})
    assert exhausted.status_code == 429

    other_client = client.post(_LOGIN, json=body, headers={"X-Forwarded-For": "2.2.2.2"})
    assert other_client.status_code == 401
