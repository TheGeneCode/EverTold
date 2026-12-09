"""Edge security: response headers, the split CSP, tunnel-aware client IP, and body caps.

See docs/ops/SECURITY.md for the reasoning behind the CSP split and the trusted-proxy
contract this module pins in tests.
"""

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from factories import make_journal, make_link, make_person, make_steward
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse, StreamingResponse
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
    policy = response.headers["Permissions-Policy"]
    assert "microphone=(self)" in policy
    assert "camera=()" in policy
    assert "geolocation=()" in policy


def test_csp_header_omits_default_and_script_src(client: TestClient) -> None:
    response = client.get(_HEALTH)

    csp = response.headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in csp
    assert "default-src" not in csp
    assert "script-src" not in csp


def test_security_headers_present_on_spa_file_response(spa_client: TestClient) -> None:
    """Headers must land on FileResponse too, not just JSON API responses — the pure-ASGI
    rewrite wraps `send` regardless of which response class produced it."""
    response = spa_client.get("/")

    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "Content-Security-Policy" in response.headers


def test_security_headers_present_on_body_limit_413(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pins the reason BodyLimitMiddleware is added first in create_app: its 413 must still
    carry these headers, same as any other response."""
    monkeypatch.setenv("EVERTOLD_MAX_REQUEST_BYTES", "1024")
    get_settings.cache_clear()

    response = client.post(_CLAIM, json={"token": "x" * 2048})

    assert response.status_code == 413
    assert response.headers["X-Content-Type-Options"] == "nosniff"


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


def test_security_headers_do_not_override_a_streaming_response_header() -> None:
    """The `setdefault` precedence pinned above for PlainTextResponse must hold for any
    ASGI response class, not just the simplest one — StreamingResponse builds its
    `http.response.start` message on a different code path."""
    get_settings.cache_clear()

    async def handler(_request: Request) -> StreamingResponse:
        async def body() -> Any:
            yield b"chunk"

        return StreamingResponse(body(), headers={"Referrer-Policy": "handler-set-referrer"})

    app = Starlette(routes=[Route("/", handler)])
    app.add_middleware(SecurityHeadersMiddleware)

    with TestClient(app, base_url="https://testserver") as local_client:
        response = local_client.get("/")

    assert response.headers["Referrer-Policy"] == "handler-set-referrer"


def test_security_headers_do_not_override_a_file_response_header(tmp_path: Path) -> None:
    """Same precedence guarantee for FileResponse, the class the real SPA path uses
    (see test_security_headers_present_on_spa_file_response)."""
    get_settings.cache_clear()
    served = tmp_path / "index.html"
    served.write_text("<html></html>")

    async def handler(_request: Request) -> FileResponse:
        return FileResponse(served, headers={"X-Content-Type-Options": "file-response-value"})

    app = Starlette(routes=[Route("/", handler)])
    app.add_middleware(SecurityHeadersMiddleware)

    with TestClient(app, base_url="https://testserver") as local_client:
        response = local_client.get("/")

    assert response.headers["X-Content-Type-Options"] == "file-response-value"


def test_security_headers_recognize_a_differently_cased_handler_header() -> None:
    """HTTP headers are case-insensitive but ASGI headers are raw byte pairs; `setdefault`
    lowercases both sides before comparing (see MutableHeaders source), so a handler that
    sets the header in a different case must still be detected as already-present rather
    than getting a second, conflicting value appended."""
    get_settings.cache_clear()

    async def handler(_request: Request) -> PlainTextResponse:
        response = PlainTextResponse("ok")
        response.headers["x-content-type-options"] = "lower-case-value"
        return response

    app = Starlette(routes=[Route("/", handler)])
    app.add_middleware(SecurityHeadersMiddleware)

    with TestClient(app, base_url="https://testserver") as local_client:
        response = local_client.get("/")

    values = [v for k, v in response.headers.multi_items() if k.lower() == "x-content-type-options"]
    assert values == ["lower-case-value"]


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


# --- cache control ---------------------------------------------------------------------


def test_api_responses_carry_no_store(client: TestClient) -> None:
    response = client.get(_HEALTH)

    assert response.headers["Cache-Control"] == "no-store"


def test_unauthenticated_api_error_also_carries_no_store(client: TestClient) -> None:
    """The header is set on `http.response.start`, so an error body is covered too."""
    response = client.get("/api/auth/me")

    assert response.status_code == 401
    assert response.headers["Cache-Control"] == "no-store"


def test_spa_shell_is_not_marked_no_store(spa_client: TestClient) -> None:
    response = spa_client.get("/")

    assert "no-store" not in response.headers.get("Cache-Control", "")


def test_spa_asset_is_not_marked_no_store(spa_client: TestClient) -> None:
    response = spa_client.get("/_app/immutable/app.js")

    assert response.status_code == 200
    assert "no-store" not in response.headers.get("Cache-Control", "")


def test_route_supplied_cache_control_is_not_overwritten() -> None:
    """Proves `setdefault`, which is what keeps `api/admin/links.py::link_qr` and
    `test_admin_api.py:213` green."""
    get_settings.cache_clear()

    async def handler(_request: Request) -> PlainTextResponse:
        return PlainTextResponse("ok", headers={"Cache-Control": "max-age=60"})

    app = Starlette(routes=[Route("/api/thing", handler)])
    app.add_middleware(SecurityHeadersMiddleware)

    with TestClient(app, base_url="https://testserver") as local_client:
        response = local_client.get("/api/thing")

    assert response.headers["Cache-Control"] == "max-age=60"


@pytest.mark.parametrize("raw_path", ["//api/health", "/API/health"])
def test_double_slash_and_uppercase_api_paths_still_get_no_store(raw_path: str) -> None:
    """The normalisation in `is_api_path` is load-bearing here, not cosmetic. Driven via
    a raw ASGI scope (as in the pass-through tests below) rather than TestClient: httpx
    treats a leading `//` as scheme-relative, so it can never construct this request."""
    get_settings.cache_clear()

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"", "more_body": False})

    middleware = SecurityHeadersMiddleware(app)
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        raise AssertionError("not used")

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(middleware({"type": "http", "path": raw_path, "headers": []}, receive, send))

    start = next(m for m in sent if m["type"] == "http.response.start")
    header_values = {
        name.decode("latin-1").lower(): value.decode("latin-1") for name, value in start["headers"]
    }
    assert header_values["cache-control"] == "no-store"


def test_non_api_path_gets_no_cache_control() -> None:
    """`/apiary` must not match the `api/` prefix."""
    get_settings.cache_clear()

    async def handler(_request: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")

    app = Starlette(routes=[Route("/apiary", handler)])
    app.add_middleware(SecurityHeadersMiddleware)

    with TestClient(app, base_url="https://testserver") as local_client:
        response = local_client.get("/apiary")

    assert "Cache-Control" not in response.headers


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


# --- pure-ASGI pass-through (no buffering) ---------------------------------------------


def test_response_body_chunks_pass_through_without_buffering() -> None:
    """The rewrite must forward each `http.response.body` message to the real `send`
    as it arrives, not collect them and re-emit one merged message — the guarantee that
    keeps a streamed export archive (api/export.py) from being buffered into memory.

    Driven via `asyncio.run` rather than an `async def` test: this suite has no
    pytest-asyncio/anyio pytest plugin installed, so an unmarked coroutine test function
    would silently never execute instead of failing."""
    get_settings.cache_clear()
    chunks = [b"first-chunk-", b"second-chunk-", b"third-chunk"]

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        for i, chunk in enumerate(chunks):
            await send(
                {
                    "type": "http.response.body",
                    "body": chunk,
                    "more_body": i < len(chunks) - 1,
                }
            )

    middleware = SecurityHeadersMiddleware(app)
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        raise AssertionError("not used")

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(middleware({"type": "http", "path": "/", "headers": []}, receive, send))

    body_messages = [m for m in sent if m["type"] == "http.response.body"]
    assert [m["body"] for m in body_messages] == chunks
    assert body_messages[-1]["more_body"] is False


def test_response_body_many_chunks_including_an_empty_one_pass_through_unmodified() -> None:
    """More than the trivial 3-chunk case, plus an empty `more_body=True` chunk (a zero-byte
    keepalive some streaming producers emit) ahead of the real final chunk — neither should
    be dropped, merged, or reordered. Also pins that `http.response.start` is forwarded as
    the very first message, before any body chunk, i.e. promptly and not delayed."""
    get_settings.cache_clear()
    chunks = [b"a", b"b", b"c", b"d", b"e", b""]  # trailing "" precedes the real final chunk
    final = b"end"

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        for chunk in chunks:
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
        await send({"type": "http.response.body", "body": final, "more_body": False})

    middleware = SecurityHeadersMiddleware(app)
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        raise AssertionError("not used")

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(middleware({"type": "http", "path": "/", "headers": []}, receive, send))

    assert sent[0]["type"] == "http.response.start"
    body_messages = [m for m in sent if m["type"] == "http.response.body"]
    assert [m["body"] for m in body_messages] == [*chunks, final]
    assert [m["more_body"] for m in body_messages] == [True] * len(chunks) + [False]


def test_lifespan_scope_bypasses_send_wrapper_entirely(monkeypatch: pytest.MonkeyPatch) -> None:
    """Non-`http` scopes must skip `send_wrapper` completely: `get_settings()` should never
    even be called, and the raw `send` receives the message untouched."""
    import evertold.middleware.security_headers as security_headers_module

    def _fail_if_called() -> Any:
        raise AssertionError("get_settings() must not be called for a lifespan scope")

    monkeypatch.setattr(security_headers_module, "get_settings", _fail_if_called)

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await receive()
        await send({"type": "lifespan.startup.complete"})

    middleware = SecurityHeadersMiddleware(app)
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "lifespan.startup"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(middleware({"type": "lifespan"}, receive, send))

    assert sent == [{"type": "lifespan.startup.complete"}]


def test_websocket_scope_bypasses_send_wrapper_entirely(monkeypatch: pytest.MonkeyPatch) -> None:
    """Same bypass guarantee for `websocket` scopes. The app has no websocket routes today,
    so this is the only way to exercise the branch — a bare ASGI app under a websocket
    scope, driving the middleware directly."""
    import evertold.middleware.security_headers as security_headers_module

    def _fail_if_called() -> Any:
        raise AssertionError("get_settings() must not be called for a websocket scope")

    monkeypatch.setattr(security_headers_module, "get_settings", _fail_if_called)

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "websocket.accept"})

    middleware = SecurityHeadersMiddleware(app)
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        raise AssertionError("not used")

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(middleware({"type": "websocket", "headers": []}, receive, send))

    assert sent == [{"type": "websocket.accept"}]


def test_multiple_response_start_messages_each_get_headers_applied_independently() -> None:
    """A malformed/unusual ASGI app that sends `http.response.start` twice: `send_wrapper`
    carries no state between calls, so each message must get the security headers applied
    to its own headers list rather than crashing or skipping the second one because
    headers were "already sent"."""
    get_settings.cache_clear()

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.start", "status": 200, "headers": []})

    middleware = SecurityHeadersMiddleware(app)
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        raise AssertionError("not used")

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(middleware({"type": "http", "path": "/", "headers": []}, receive, send))

    start_messages = [m for m in sent if m["type"] == "http.response.start"]
    assert len(start_messages) == 2
    for message in start_messages:
        header_names = {name.decode("latin-1").lower() for name, _ in message["headers"]}
        assert "x-content-type-options" in header_names


def test_response_start_missing_headers_key_raises_instead_of_silently_dropping_headers() -> None:
    """ASGI's own spec requires `headers` on `http.response.start`, but a noncompliant app
    could omit the key entirely (as opposed to sending `[]`). `MutableHeaders(scope=message)`
    does `list(scope["headers"])`, which raises `KeyError` rather than defaulting to empty —
    pin that this propagates out of `send_wrapper` (fails loudly) instead of being swallowed
    and silently shipping a response with no security headers at all."""
    get_settings.cache_clear()

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200})

    middleware = SecurityHeadersMiddleware(app)

    async def receive() -> dict[str, Any]:
        raise AssertionError("not used")

    async def send(message: dict[str, Any]) -> None:
        pass

    with pytest.raises(KeyError):
        asyncio.run(middleware({"type": "http", "headers": []}, receive, send))


def test_response_start_headers_as_tuple_is_still_handled() -> None:
    """Some raw ASGI apps hand back `headers` as a tuple of tuples rather than a list —
    `Headers.__init__` copies via `list(scope["headers"])`, so this should work exactly
    like the list case rather than raising or silently discarding the handler's header."""
    get_settings.cache_clear()

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": ((b"content-type", b"text/plain"),),
            }
        )

    middleware = SecurityHeadersMiddleware(app)
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        raise AssertionError("not used")

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(middleware({"type": "http", "path": "/", "headers": []}, receive, send))

    header_names = {name.decode("latin-1").lower() for name, _ in sent[0]["headers"]}
    assert "content-type" in header_names
    assert "x-content-type-options" in header_names
