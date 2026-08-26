# Plan: Security Headers Middleware — Pure ASGI Rewrite

## Context
`SecurityHeadersMiddleware` currently subclasses Starlette's `BaseHTTPMiddleware`, which
forces `main.py::create_app` to carry a long comment explaining an `ExceptionGroup`/anyio
task-group hazard: `BaseHTTPMiddleware` runs the downstream app inside a nested
`anyio.create_task_group()`, so an `HTTPException` raised by `BodyLimitMiddleware`'s
streaming guard gets wrapped in an `ExceptionGroup` that FastAPI's body-parsing
`except HTTPException: raise` passthrough does not match, turning the intended 413 into a
generic 400. `BodyLimitMiddleware` already sidesteps this by being a raw ASGI middleware.
Rewriting `SecurityHeadersMiddleware` the same way removes the hazard at its source, so the
comment in `create_app` can shrink to just the ordering rationale that still applies
(headers must land on the body-cap's own 413).

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Pure-ASGI middleware pattern to mirror exactly | `backend/src/evertold/middleware/body_limit.py` (`BodyLimitMiddleware`) |
| File being rewritten | `backend/src/evertold/middleware/security_headers.py` |
| Middleware registration + comment to simplify | `backend/src/evertold/main.py::create_app` (lines 303–315) |
| Header-mutation helper for raw ASGI messages | `starlette.datastructures.MutableHeaders` (construct via `MutableHeaders(scope=message)` on an `http.response.start` message; has `.setdefault(name, value)` — same semantics as `Response.headers.setdefault` used today) |
| Existing test suite (must keep passing unchanged) | `backend/tests/test_security_headers.py` |
| Export route that proves the no-buffering requirement matters | `backend/src/evertold/api/export.py::_archive_response` (`FileResponse`, chunked, `BackgroundTask` cleanup) |

## Approach
Replace the `BaseHTTPMiddleware` subclass with a plain `class SecurityHeadersMiddleware`
implementing `__init__(self, app: ASGIApp)` and `async def __call__(self, scope, receive,
send)`, following `BodyLimitMiddleware`'s exact shape: pass non-`http` scopes straight
through, otherwise wrap `send` so that only the `http.response.start` message gets the
headers appended (via `MutableHeaders(scope=message).setdefault(...)`, preserving today's
"a handler-set header wins" behavior), and forward every other message — including every
`http.response.body` chunk — to the real `send` untouched. This is a pure pass-through: no
message is buffered, delayed, or re-assembled, so `FileResponse`'s chunked export archive
streams exactly as before. `_CSP_DIRECTIVES` and `_STATIC_HEADERS` module-level constants
are unchanged. Considered keeping `BaseHTTPMiddleware` and just trimming the comment, but
that leaves the actual hazard (and the extra task group / response buffering overhead) in
place — the user's request is to remove it, not just stop describing it.

## Implementation Steps

**Model profile:** 0 opus · 2 sonnet · 1 haiku — assumes `/implement-plan` runs on Sonnet.
No escalation needed.

### Step 1 — Rewrite `security_headers.py` as pure ASGI middleware
**Model:** sonnet — direct mirror of an existing in-repo pattern (`body_limit.py`), fully specified below.

File: `backend/src/evertold/middleware/security_headers.py`

Keep the module docstring (lines 1–11) unchanged. Replace everything from the imports
through the end of the class with:

```python
import logging

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from evertold.config import get_settings

logger = logging.getLogger(__name__)

#: Directives owned by this header. `default-src` and `script-src`/`style-src` are
#: intentionally absent — see the module docstring.
_CSP_DIRECTIVES = (
    "frame-ancestors 'none'",  # ignored inside <meta>, so it can only live here
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
)

_STATIC_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    # The tunnel hostname must never leak into a third party's logs via a referrer, and
    # nothing in this app links off-site anyway.
    "Referrer-Policy": "no-referrer",
    # Nothing here uses a camera, microphone, or geolocation. Denying them outright means a
    # future dependency cannot quietly start asking.
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), interest-cohort=()",
}


class SecurityHeadersMiddleware:
    """Raw ASGI middleware, not BaseHTTPMiddleware: header injection only ever needs to
    touch the single `http.response.start` message, so there is no reason to pay for
    BaseHTTPMiddleware's extra task group (and the ExceptionGroup hazard that comes with
    it — see main.py::create_app) or its response buffering. Every other message,
    including each `http.response.body` chunk of a streamed export archive, passes
    through untouched."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                settings = get_settings()
                headers = MutableHeaders(scope=message)

                for name, value in _STATIC_HEADERS.items():
                    headers.setdefault(name, value)

                csp_header = (
                    "Content-Security-Policy-Report-Only"
                    if settings.csp_report_only
                    else "Content-Security-Policy"
                )
                headers.setdefault(csp_header, "; ".join(_CSP_DIRECTIVES))

                # HSTS only over https. Sending it from a plain-http dev server would pin
                # the developer's browser to https on localhost for a year, which is
                # unrecoverable without clearing browser state — hence the cookie_secure
                # gate rather than a scheme sniff, which a proxy can get wrong.
                if settings.cookie_secure and settings.hsts_max_age_seconds > 0:
                    headers.setdefault(
                        "Strict-Transport-Security",
                        f"max-age={settings.hsts_max_age_seconds}; includeSubDomains",
                    )
            await send(message)

        await self.app(scope, receive, send_wrapper)
```

Note `MutableHeaders(scope=message)` mutates `message["headers"]` in place (it replaces it
with a fresh `list` on construction, per `starlette/datastructures.py`), so no reassignment
of `message["headers"]` is needed after calling `.setdefault`.

### Step 2 — Simplify the middleware-ordering comment in `main.py::create_app`
**Model:** sonnet — deletion/trim of an existing comment, no logic change.

File: `backend/src/evertold/main.py`, lines 303–315 (the comment immediately above
`app.add_middleware(BodyLimitMiddleware)`).

Replace:
```python
    # `add_middleware` inserts at the front of Starlette's list, so the LAST call here ends
    # up OUTERMOST. BodyLimitMiddleware must be added first (innermost) for two reasons: (1)
    # SecurityHeadersMiddleware then wraps it, so its headers land on the 413 the cap
    # returns too; (2) with nothing else in between, the body cap sits directly against
    # Starlette's ExceptionMiddleware/router. If SecurityHeadersMiddleware (a
    # BaseHTTPMiddleware) sat between them instead, its internal receive-wrapping runs the
    # downstream app inside a nested `anyio.create_task_group()`, which wraps even a lone
    # HTTPException raised from the streaming body guard in an ExceptionGroup — and
    # FastAPI's `except HTTPException: raise` passthrough in its body-parsing code does not
    # match an ExceptionGroup, so it falls through to the generic "There was an error
    # parsing the body" 400 instead of the intended 413.
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
```

With:
```python
    # `add_middleware` inserts at the front of Starlette's list, so the LAST call here ends
    # up OUTERMOST. BodyLimitMiddleware is added first (innermost) so SecurityHeadersMiddleware
    # wraps it and its headers land on the 413 the cap returns too. (Both are raw ASGI
    # middleware now, so there is no BaseHTTPMiddleware task group to worry about here.)
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
```

No other lines in `create_app` change.

### Step 3 — Add regression tests pinning the verify criteria
**Model:** haiku — fully specified test code below, batchable, failures are caught by pytest itself.

File: `backend/tests/test_security_headers.py`. Add the following three tests. Place the
first two in the `# --- static headers` section (after `test_csp_header_omits_default_and_script_src`,
before the `# --- HSTS` section), and the third as a new section at the end of the file.

```python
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
```

```python
# --- pure-ASGI pass-through (no buffering) ---------------------------------------------


async def test_response_body_chunks_pass_through_without_buffering() -> None:
    """The rewrite must forward each `http.response.body` message to the real `send`
    as it arrives, not collect them and re-emit one merged message — the guarantee that
    keeps a streamed export archive (api/export.py) from being buffered into memory."""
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

    await middleware({"type": "http", "headers": []}, receive, send)

    body_messages = [m for m in sent if m["type"] == "http.response.body"]
    assert [m["body"] for m in body_messages] == chunks
    assert body_messages[-1]["more_body"] is False
```

The third test needs `SecurityHeadersMiddleware` already imported (it is, at the top of the
file) and uses `Any` which is already imported at the top of the file.

## Tests
| Test | Setup | Expected result |
|---|---|---|
| `test_security_headers_present_on_spa_file_response` | `spa_client` fixture (real static dir) | `X-Content-Type-Options` and `Content-Security-Policy` present on the `FileResponse` for `/` |
| `test_security_headers_present_on_body_limit_413` | `client` fixture, `EVERTOLD_MAX_REQUEST_BYTES=1024`, oversized body | 413 status, `X-Content-Type-Options: nosniff` still present |
| `test_response_body_chunks_pass_through_without_buffering` | Bare ASGI app emitting 3 body chunks, `SecurityHeadersMiddleware` driven directly with a capturing `send` | Each chunk forwarded individually, in order, unmodified — no merging/buffering |
| All existing tests in `test_security_headers.py` (25 tests, incl. `test_security_headers_do_not_override_a_handler_set_header`) | unchanged | still pass — `setdefault` semantics preserved |

## Verification
```
uv run --package evertold-backend pytest backend/tests/test_security_headers.py -x -q
uv run --package evertold-backend pytest backend/tests -x -q
uv run ruff check backend/src/evertold/middleware/security_headers.py backend/src/evertold/main.py backend/tests/test_security_headers.py
```
Manual smoke check (optional, confirms real chunked streaming end-to-end): run the app,
call `GET /api/journals/{id}/export` for a journal with content, and confirm the response
has both `Content-Security-Policy` and a `Content-Disposition` attachment header, and that
the download is not delayed relative to the pre-rewrite behavior.
