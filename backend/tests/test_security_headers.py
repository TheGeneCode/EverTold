"""Edge security: response headers, the split CSP, tunnel-aware client IP, and body caps.

See docs/ops/SECURITY.md for the reasoning behind the CSP split and the trusted-proxy
contract this module pins in tests.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from factories import make_journal, make_link, make_person, make_steward
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from evertold.auth.ratelimit import client_bucket, client_ip
from evertold.config import get_settings
from evertold.middleware.security_headers import SecurityHeadersMiddleware

_HEALTH = "/api/health"
_CLAIM = "/api/auth/claim"
_LOGIN = "/api/auth/login"
_UPLOAD_PATH = "/api/admin/import/preview"


def _make_request(*, client_host: str | None, headers: dict[str, str]) -> Request:
    """A bare Request with a constructed transport client and headers, mirroring
    test_auth_sessions.py's `_make_request` but extended with headers for `client_ip`."""
    encoded_headers = [
        (key.lower().encode("latin-1"), value.encode("latin-1")) for key, value in headers.items()
    ]
    scope: dict[str, Any] = {
        "type": "http",
        "client": (client_host, 12345) if client_host is not None else None,
        "headers": encoded_headers,
    }
    return Request(scope)


# --- static headers -----------------------------------------------------------------


def test_security_headers_present_on_api_response(client: TestClient) -> None:
    response = client.get(_HEALTH)

    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert "Permissions-Policy" in response.headers


def test_csp_header_omits_default_and_script_src(client: TestClient) -> None:
    response = client.get(_HEALTH)

    csp = response.headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in csp
    assert "default-src" not in csp
    assert "script-src" not in csp


# --- HSTS ----------------------------------------------------------------------------


def test_hsts_sent_when_cookie_secure(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_COOKIE_SECURE", "1")
    get_settings.cache_clear()

    response = client.get(_HEALTH)

    assert response.headers["Strict-Transport-Security"] == "max-age=31536000; includeSubDomains"


def test_hsts_absent_when_cookie_insecure(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_COOKIE_SECURE", "0")
    get_settings.cache_clear()

    response = client.get(_HEALTH)

    assert "Strict-Transport-Security" not in response.headers


def test_hsts_absent_when_max_age_zero(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_COOKIE_SECURE", "1")
    monkeypatch.setenv("EVERTOLD_HSTS_MAX_AGE_SECONDS", "0")
    get_settings.cache_clear()

    response = client.get(_HEALTH)

    assert "Strict-Transport-Security" not in response.headers


def test_csp_report_only_switches_header_name(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_CSP_REPORT_ONLY", "1")
    get_settings.cache_clear()

    response = client.get(_HEALTH)

    assert "Content-Security-Policy-Report-Only" in response.headers
    assert "Content-Security-Policy" not in response.headers


def test_hsts_sent_when_max_age_is_exactly_one(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Boundary the handoff flagged as untested: 0 (off) and the default are covered above,
    but not the smallest value that still turns the header on."""
    monkeypatch.setenv("EVERTOLD_COOKIE_SECURE", "1")
    monkeypatch.setenv("EVERTOLD_HSTS_MAX_AGE_SECONDS", "1")
    get_settings.cache_clear()

    response = client.get(_HEALTH)

    assert response.headers["Strict-Transport-Security"] == "max-age=1; includeSubDomains"


def test_security_headers_do_not_override_a_handler_set_header() -> None:
    """`setdefault` means a route or exception handler that sets one of these headers
    itself silently wins over the middleware's value. This pins that as the documented
    behavior (docs/ops/SECURITY.md's ownership table) rather than an accident, so a future
    edit to `[]=` (unconditional overwrite) fails a test instead of silently changing who
    wins."""
    get_settings.cache_clear()

    async def handler(_request: Request) -> PlainTextResponse:
        response = PlainTextResponse("ok")
        response.headers["X-Content-Type-Options"] = "handler-set-value"
        return response

    app = Starlette(routes=[Route("/", handler)])
    app.add_middleware(SecurityHeadersMiddleware)

    with TestClient(app, base_url="https://testserver") as local_client:
        response = local_client.get("/")

    assert response.headers["X-Content-Type-Options"] == "handler-set-value"


# --- client_ip -------------------------------------------------------------------------


def test_client_ip_ignores_forwarded_header_when_untrusted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "0")
    get_settings.cache_clear()
    request = _make_request(client_host="203.0.113.5", headers={"CF-Connecting-IP": "9.9.9.9"})

    assert client_ip(request) == "203.0.113.5"


def test_client_ip_prefers_cf_connecting_ip_when_trusted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "1")
    get_settings.cache_clear()
    request = _make_request(
        client_host="203.0.113.5",
        headers={"CF-Connecting-IP": "9.9.9.9", "X-Forwarded-For": "1.1.1.1"},
    )

    assert client_ip(request) == "9.9.9.9"


def test_client_ip_falls_back_to_first_forwarded_hop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "1")
    get_settings.cache_clear()
    request = _make_request(
        client_host="203.0.113.5", headers={"X-Forwarded-For": "1.1.1.1, 2.2.2.2"}
    )

    assert client_ip(request) == "1.1.1.1"


def test_client_ip_handles_missing_transport_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "1")
    get_settings.cache_clear()
    request = _make_request(client_host=None, headers={})

    assert client_ip(request) == "unknown"


def test_client_ip_handles_missing_transport_client_when_untrusted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The untrusted branch has its own `direct or _UNKNOWN_CLIENT` fallback, separate
    from the trusted one above — both need covering."""
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "0")
    get_settings.cache_clear()
    request = _make_request(client_host=None, headers={"CF-Connecting-IP": "9.9.9.9"})

    assert client_ip(request) == "unknown"


def test_client_ip_empty_cf_header_skips_forwarded_for_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A present-but-empty CF-Connecting-IP is a different code path than an absent one:
    `if forwarded is None` only catches absence, so an empty string short-circuits the
    X-Forwarded-For fallback entirely and falls straight to `direct`, rather than trying
    X-Forwarded-For next."""
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "1")
    get_settings.cache_clear()
    request = _make_request(
        client_host="203.0.113.5",
        headers={"CF-Connecting-IP": "", "X-Forwarded-For": "1.1.1.1"},
    )

    assert client_ip(request) == "203.0.113.5"


def test_client_ip_whitespace_only_cf_header_falls_back_to_direct(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "1")
    get_settings.cache_clear()
    request = _make_request(
        client_host="203.0.113.5",
        headers={"CF-Connecting-IP": "   ", "X-Forwarded-For": "1.1.1.1"},
    )

    assert client_ip(request) == "203.0.113.5"


def test_client_ip_empty_forwarded_for_falls_back_to_direct(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "1")
    get_settings.cache_clear()
    request = _make_request(client_host="203.0.113.5", headers={"X-Forwarded-For": ""})

    assert client_ip(request) == "203.0.113.5"


def test_client_ip_strips_whitespace_around_first_forwarded_hop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "1")
    get_settings.cache_clear()
    request = _make_request(
        client_host="203.0.113.5", headers={"X-Forwarded-For": "  1.1.1.1  , 2.2.2.2"}
    )

    assert client_ip(request) == "1.1.1.1"


def test_client_ip_handles_an_extremely_long_forged_chain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hostile client can pad X-Forwarded-For with thousands of hops; only the first
    matters and resolution must not choke on the length."""
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "1")
    get_settings.cache_clear()
    forged_chain = ", ".join(f"10.0.{i // 256}.{i % 256}" for i in range(5000))
    request = _make_request(
        client_host="203.0.113.5", headers={"X-Forwarded-For": f"1.1.1.1, {forged_chain}"}
    )

    assert client_ip(request) == "1.1.1.1"


def test_client_bucket_prefixes_the_resolved_ip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "0")
    get_settings.cache_clear()
    request = _make_request(client_host="203.0.113.5", headers={})

    assert client_bucket(request, "login") == "login:203.0.113.5"


def test_login_limit_is_per_forwarded_client(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The regression this phase exists to prevent: behind the tunnel, two different
    forwarded addresses must not share one rate-limit bucket."""
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "1")
    get_settings.cache_clear()
    make_steward(app_db, name="Sam", password="correct-horse-battery")
    attempts = get_settings().login_attempts_per_hour

    for _ in range(attempts):
        response = client.post(
            _LOGIN,
            json={"display_name": "Sam", "password": "nope-nope-nope"},
            headers={"CF-Connecting-IP": "1.1.1.1"},
        )
    assert response.status_code == 401
    exhausted = client.post(
        _LOGIN,
        json={"display_name": "Sam", "password": "nope-nope-nope"},
        headers={"CF-Connecting-IP": "1.1.1.1"},
    )
    assert exhausted.status_code == 429

    other_client = client.post(
        _LOGIN,
        json={"display_name": "Sam", "password": "nope-nope-nope"},
        headers={"CF-Connecting-IP": "2.2.2.2"},
    )
    assert other_client.status_code == 401


# --- body limit ------------------------------------------------------------------------


def test_oversized_body_is_refused_with_413(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_MAX_REQUEST_BYTES", "1024")
    get_settings.cache_clear()

    response = client.post(_CLAIM, json={"token": "x" * 2048})

    assert response.status_code == 413
    assert response.json()["detail"] == "That file is too big for us to take."


def test_body_at_exactly_the_limit_is_accepted(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_MAX_REQUEST_BYTES", "1024")
    get_settings.cache_clear()
    body = b"x" * 1024

    response = client.post(_CLAIM, content=body, headers={"content-type": "application/json"})

    assert response.status_code != 413


def test_upload_path_gets_the_higher_ceiling(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_MAX_REQUEST_BYTES", "1024")
    monkeypatch.setenv("EVERTOLD_MAX_UPLOAD_BYTES", "1048576")
    get_settings.cache_clear()

    response = client.post(
        _UPLOAD_PATH, files={"file": ("archive.zip", b"x" * 4096, "application/zip")}
    )

    assert response.status_code != 413


def test_streamed_body_without_content_length_is_capped(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_MAX_REQUEST_BYTES", "1024")
    get_settings.cache_clear()

    def _chunks() -> Iterator[bytes]:
        yield b"x" * 4096

    response = client.post(_CLAIM, content=_chunks())

    assert response.status_code == 413


def test_malformed_content_length_is_refused(client: TestClient) -> None:
    response = client.post(_CLAIM, content=b"{}", headers={"content-length": "abc"})

    assert response.status_code == 400


def test_declared_content_length_one_byte_over_limit_is_refused(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nails the `> limit` off-by-one precisely: 1024 is accepted (the "at exactly the
    limit" test above), 1025 must not be."""
    monkeypatch.setenv("EVERTOLD_MAX_REQUEST_BYTES", "1024")
    get_settings.cache_clear()

    response = client.post(
        _CLAIM, content=b"x" * 1025, headers={"content-type": "application/json"}
    )

    assert response.status_code == 413


def test_content_length_underreport_is_still_caught_by_the_streaming_guard(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A declared Content-Length that lies low must not let an actually-larger body
    through undetected: the streaming guard counts real bytes received and ignores what
    the header claimed, so this must still 413 even though the declared-length check (10
    is not > 1024) waves it through."""
    monkeypatch.setenv("EVERTOLD_MAX_REQUEST_BYTES", "1024")
    get_settings.cache_clear()

    response = client.post(_CLAIM, content=b"x" * 4096, headers={"content-length": "10"})

    assert response.status_code == 413


def test_negative_content_length_is_not_treated_as_a_rejection(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`int("-1") > limit` is False, so a negative declared Content-Length slips past the
    early guard rather than 400ing on the malformed-looking sign; documents the actual
    boundary rather than assuming one. The (small, real) body is within limit, so the
    request reaches the route and 422s on its own missing-field validation, not on the
    body limit."""
    monkeypatch.setenv("EVERTOLD_MAX_REQUEST_BYTES", "1024")
    get_settings.cache_clear()

    response = client.post(_CLAIM, content=b"{}", headers={"content-length": "-1"})

    assert response.status_code == 422


def test_empty_body_is_not_rejected_by_the_body_limit(client: TestClient) -> None:
    response = client.post(_CLAIM, content=b"", headers={"content-type": "application/json"})

    assert response.status_code != 413


# --- session cookie flags behind the tunnel ---------------------------------------------


def test_session_cookie_is_httponly_samesite_lax_secure(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_COOKIE_SECURE", "1")
    get_settings.cache_clear()
    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma)
    _, raw = make_link(app_db, grandma)

    response = client.post(_CLAIM, json={"token": raw})

    name = get_settings().session_cookie_name
    header = next(
        value
        for key, value in response.headers.multi_items()
        if key.lower() == "set-cookie" and value.startswith(f"{name}=")
    )
    assert "HttpOnly" in header
    assert "SameSite=lax" in header
    assert "Secure" in header
    assert "Path=/" in header


def test_session_cookie_drops_secure_only_in_insecure_mode(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_COOKIE_SECURE", "0")
    get_settings.cache_clear()
    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma)
    _, raw = make_link(app_db, grandma)

    response = client.post(_CLAIM, json={"token": raw})

    name = get_settings().session_cookie_name
    header = next(
        value
        for key, value in response.headers.multi_items()
        if key.lower() == "set-cookie" and value.startswith(f"{name}=")
    )
    assert "HttpOnly" in header
    assert "SameSite=lax" in header
    assert "Secure" not in header
