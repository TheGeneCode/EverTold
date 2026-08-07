# Plan: Ops, backups & NAS deployment — Phase 2: Edge trust & security headers

## Notes for future plans (from Phase 1)

- Tunnel token env var is `CLOUDFLARE_TUNNEL_TOKEN` (not `TUNNEL_TOKEN` — the old commented
  stub's name was retired). Guarded with `${CLOUDFLARE_TUNNEL_TOKEN:?...}` in
  `docker-compose.prod.yml`, so compose refuses to start rather than crash-looping.
- Tunnel-only is enforced by which `-f` flags get typed (`docker-compose.yml` +
  `docker-compose.prod.yml`), not mechanically blocked — `scripts/nas-update.sh` and the
  `just prod-*` recipes are the only sanctioned entry points and always pass both files
  explicitly. Any new script/recipe that brings the stack up on the NAS must do the same or
  it can silently republish port 8081.
- `just compose-check` exists but is deliberately **not** in the `check` recipe (Windows dev
  box has no Docker daemon running by default). Run it manually or wire it into CI instead.
- `docs/ops/UPDATE.md` is referenced by a comment in `docker-compose.prod.yml` (image-pin
  bump procedure for `cloudflared`) but does not exist yet — create it whenever that
  procedure is actually documented, not assumed to exist before then.

## Phase Context

Phase 2 of 7. Phase 1 established the tunnel-only production compose profile, so every
production request now arrives through `cloudflared` rather than directly.
This phase makes the app correct behind that proxy: it resolves the real client IP (today
every visitor shares one rate-limit bucket behind the tunnel), adds the security-header
middleware, splits the CSP correctly between SvelteKit's build-time `<meta>` policy and the
backend header, and caps request bodies.
Run this after `ops-backups-deploy-phase-01.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

Stack decisions live in `plans/ops-backups-deploy/strategy-ops-backups-deploy.md`.

## Context

The backend has **no middleware at all** today (`grep add_middleware backend/src` returns
nothing) and no security headers. Worse, `client_bucket()` in
`backend/src/evertold/auth/ratelimit.py:73` reads `request.client.host`, which behind
`cloudflared` is the **sidecar container's IP for every visitor on earth** — so the login
and claim limits collapse into a single shared bucket the moment phase 1 ships. That is a
live regression the tunnel introduces, and it is the highest-priority item here.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Rate-limit bucketing to fix | `backend/src/evertold/auth/ratelimit.py` — `client_bucket()` (L73), `RateLimiter`, `RateLimit` |
| Where the app is assembled (routers, error handlers, SPA catch-all) | `backend/src/evertold/main.py` — `create_app()` (L220) |
| Settings shape + validator style (bounded `Field`, `field_validator` that fails at boot) | `backend/src/evertold/config.py` — `cookie_secure` (L39) |
| Cookie flags to re-verify | `backend/src/evertold/auth/sessions.py` — `set_session_cookie()` (L113), `clear_session_cookie()` (L131) |
| SvelteKit config (inline in the Vite plugin, **there is no `svelte.config.js`**) | `frontend/vite.config.ts` — the `sveltekit({ compilerOptions, adapter })` call |
| Service worker that must stay loadable under CSP | `frontend/src/service-worker.ts` |
| The one large-body route (multipart archive upload) | `backend/src/evertold/api/imports.py` |
| Test client + settings-cache conventions | `backend/tests/conftest.py`, `backend/tests/test_spa_serving.py` |

## Approach

Two new middleware classes in a new `evertold.middleware` package, both registered in
`create_app()` after the routers. `SecurityHeadersMiddleware` sets a fixed set of headers on
every response, including a CSP that **deliberately omits `default-src` and `script-src`** —
SvelteKit's build-time `<meta>` CSP owns those, and because browsers enforce multiple
policies as an intersection, a backend `default-src 'self'` would block SvelteKit's own
inline bootstrap script no matter what hashes the meta policy allows. `BodyLimitMiddleware`
rejects oversized requests with 413 before the route ever sees them, with a higher ceiling
for the import upload path.

Client IP resolution moves into `ratelimit.client_ip()`, gated on a new
`EVERTOLD_TRUSTED_PROXY` setting: **off by default**, because trusting a forwarded header
from an untrusted network is a rate-limit bypass. When on, `CF-Connecting-IP` wins (the
Cloudflare edge sets it and cloudflared cannot be reached except through the edge), falling
back to the first `X-Forwarded-For` hop.

Considered and rejected: uvicorn's `--proxy-headers --forwarded-allow-ips`. It rewrites
`request.client` from `X-Forwarded-For`, but `X-Forwarded-For` is client-spoofable in a way
`CF-Connecting-IP` is not, and it gives no way to express "trust this header only when the
tunnel is the ingress." The explicit helper is testable and does not depend on an
ASGI-server flag surviving a Dockerfile edit.

## Implementation Steps

### Step 1 — Settings for the edge
**Model:** opus — the default of these flags *is* the security posture; a wrong default is silent.

Modify `backend/src/evertold/config.py`. Add after `cookie_secure` (L39), in the existing
comment-above-the-field style:

```python
    # Whether an upstream proxy's client-IP header may be believed. OFF by default: trusting
    # a forwarded header on a directly-reachable app lets any caller forge an address and
    # walk straight past the login and claim rate limits. Turn on only when the ONLY route
    # to this container is the Cloudflare Tunnel (docker-compose.prod.yml).
    trusted_proxy: bool = False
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
```

### Step 2 — Real client IP behind the tunnel
**Model:** opus — this is the rate-limit bypass; header precedence and the untrusted default must be exactly right.

Modify `backend/src/evertold/auth/ratelimit.py`. Add above `client_bucket`:

```python
#: Set by the Cloudflare edge on every request it forwards, and not forgeable by a caller
#: when the tunnel is the only ingress: cloudflared originates the connection outbound, so
#: nothing can reach this app without passing through the edge that rewrites this header.
_CF_CLIENT_IP_HEADER = "cf-connecting-ip"
_FORWARDED_FOR_HEADER = "x-forwarded-for"


def client_ip(request: Request) -> str:
    """The caller's address, believing proxy headers only when configured to.

    Behind the Cloudflare Tunnel `request.client.host` is the cloudflared sidecar's
    container address for *every* visitor, which would collapse every per-client rate limit
    into one shared bucket. With `EVERTOLD_TRUSTED_PROXY` off (the default, and correct for
    a directly-reachable app) the headers are ignored entirely, because a forged
    `CF-Connecting-IP` would otherwise be a free rate-limit bypass.
    """
    from evertold.config import get_settings

    direct = request.client.host if request.client is not None else ""
    if not get_settings().trusted_proxy:
        return direct or _UNKNOWN_CLIENT

    forwarded = request.headers.get(_CF_CLIENT_IP_HEADER)
    if forwarded is None:
        # First hop, not the last: the leftmost entry is the original client; every hop
        # after it was appended by a proxy closer to us.
        chain = request.headers.get(_FORWARDED_FOR_HEADER, "")
        forwarded = chain.split(",")[0]
    forwarded = forwarded.strip()
    return forwarded or direct or _UNKNOWN_CLIENT
```

Then rewrite `client_bucket` to use it:

```python
def client_bucket(request: Request, prefix: str) -> str:
    """A per-client bucket key. See `client_ip` for how the address is resolved."""
    return f"{prefix}:{client_ip(request)}"
```

The `get_settings` import must be function-local: `config` is imported by nearly everything
and a module-level import here creates a cycle through `auth`.

Do not change any call site — `api/auth.py` (L69, L258) and `api/unsubscribe.py` (L59) keep
calling `client_bucket` unchanged.

### Step 3 — Security-headers middleware
**Model:** opus — the CSP split is the step that bricks the SPA if it is wrong.

Create `backend/src/evertold/middleware/__init__.py` (empty) and
`backend/src/evertold/middleware/security_headers.py`:

```python
"""Response headers that make the tunnel-served SPA safe to leave on the public internet.

The Content-Security-Policy here is deliberately partial. SvelteKit's build-time `kit.csp`
emits a `<meta http-equiv="Content-Security-Policy">` into `index.html` carrying
`default-src`, `script-src` and `style-src` with per-build hashes for its own inline
bootstrap. Browsers enforce every policy they are given as an *intersection*, so a
`default-src 'self'` in this header would block that inline script no matter what the meta
policy allows — the SPA would render a blank page. So this header carries only the
directives `<meta>` cannot express (`frame-ancestors`) plus ones that cannot conflict.
Change one without the other and the app breaks: see docs/ops/SECURITY.md.
"""

import logging

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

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


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        settings = get_settings()

        for name, value in _STATIC_HEADERS.items():
            response.headers.setdefault(name, value)

        header = (
            "Content-Security-Policy-Report-Only"
            if settings.csp_report_only
            else "Content-Security-Policy"
        )
        response.headers.setdefault(header, "; ".join(_CSP_DIRECTIVES))

        # HSTS only over https. Sending it from a plain-http dev server would pin the
        # developer's browser to https on localhost for a year, which is unrecoverable
        # without clearing browser state — hence the cookie_secure gate rather than a
        # scheme sniff, which a proxy can get wrong.
        if settings.cookie_secure and settings.hsts_max_age_seconds > 0:
            response.headers.setdefault(
                "Strict-Transport-Security",
                f"max-age={settings.hsts_max_age_seconds}; includeSubDomains",
            )
        return response
```

### Step 4 — Request body cap
**Model:** opus — the streaming case (no Content-Length) is the one an implementation quietly skips.

Create `backend/src/evertold/middleware/body_limit.py`:

```python
"""Reject oversized request bodies before a route ever sees them.

Two ceilings: a tight default, and a much higher one for the import archive upload, which
is a whole family's export coming back in. Both are checked twice — once against the
declared `Content-Length` (cheap, catches everything a normal client sends) and once while
the body streams (a chunked request declares no length at all, and skipping that case is
how a "limit" ends up limiting nothing).
"""

import logging
from collections.abc import Awaitable, Callable

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from evertold.config import get_settings

logger = logging.getLogger(__name__)

#: Paths under this prefix get `max_upload_bytes` instead of `max_request_bytes`.
_UPLOAD_PREFIX = "/api/imports"

_TOO_LARGE = "That file is too big for us to take."


class BodyLimitMiddleware:
    """Raw ASGI middleware, not BaseHTTPMiddleware: the streaming guard has to wrap
    `receive` itself, which the higher-level base class does not expose."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    def _limit_for(self, path: str) -> int:
        settings = get_settings()
        if path.startswith(_UPLOAD_PREFIX):
            return settings.max_upload_bytes
        return settings.max_request_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit = self._limit_for(scope.get("path", ""))
        headers = {key.decode("latin-1").lower(): value for key, value in scope.get("headers", [])}
        declared = headers.get("content-length")
        if declared is not None:
            try:
                if int(declared) > limit:
                    logger.warning("Refused a %s-byte body (limit %d)", declared, limit)
                    await JSONResponse(status_code=413, content={"detail": _TOO_LARGE})(
                        scope, receive, send
                    )
                    return
            except ValueError:
                # A malformed Content-Length is not something to guess about.
                await JSONResponse(status_code=400, content={"detail": _TOO_LARGE})(
                    scope, receive, send
                )
                return

        received = 0

        async def guarded_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    logger.warning("Refused a streamed body past %d bytes", limit)
                    raise _BodyTooLarge
            return message

        try:
            await self.app(scope, guarded_receive, send)
        except _BodyTooLarge:
            await JSONResponse(status_code=413, content={"detail": _TOO_LARGE})(scope, receive, send)


class _BodyTooLarge(Exception):
    """Internal signal from the guarded receive back to `__call__`."""
```

Copy is plain-language per the elder-first error rule; a Steward uploading an archive is the
only person who will ever see it.

### Step 5 — Register both middleware
**Model:** opus — middleware order is load-bearing and invisible when wrong.

Modify `backend/src/evertold/main.py` `create_app()`. Add the imports at the top of the file
and insert immediately after `app = FastAPI(...)`, **before** `include_router`:

```python
    # Order matters and reads outside-in: the body cap is added last so it runs FIRST and an
    # oversized upload is refused before anything allocates for it. The headers middleware
    # wraps everything inside it, so its headers land on error responses too — including the
    # 413 the cap itself returns.
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(BodyLimitMiddleware)
```

(Starlette applies `add_middleware` in reverse registration order, so the last-added wraps
outermost. Keep the comment — this is exactly the detail a future edit gets backwards.)

### Step 6 — SvelteKit's half of the CSP
**Model:** opus — `kit.csp` lives inline in `vite.config.ts` (there is no `svelte.config.js`), and a wrong directive here is a blank page.

Modify `frontend/vite.config.ts`. Add a `csp` block inside the `sveltekit({ ... })` options
object, alongside `adapter`:

```ts
			// SvelteKit owns script-src/style-src because only the build knows the hashes of
			// its own inline bootstrap. `mode: 'hash'` is required for adapter-static — there
			// is no server to mint a nonce. The backend header carries frame-ancestors and
			// HSTS, which a <meta> policy cannot express; the two must stay disjoint, because
			// browsers enforce multiple policies as an intersection.
			// See backend/src/evertold/middleware/security_headers.py.
			csp: {
				mode: 'hash',
				directives: {
					'default-src': ['self'],
					'script-src': ['self'],
					// Svelte's runtime sets inline `style` attributes for transitions and the XL
					// type toggle, which no hash can cover. Accepted deviation from a strict
					// policy: style injection is a far weaker vector than script injection, and
					// script-src stays strict.
					'style-src': ['self', 'unsafe-inline'],
					// data: for the inlined PWA icons; blob: for the QR PNG the admin screen
					// renders from an API response.
					'img-src': ['self', 'data:', 'blob:'],
					'font-src': ['self'],
					'connect-src': ['self'],
					'worker-src': ['self'],
					'manifest-src': ['self']
				}
			},
```

After building, confirm `frontend/build/index.html` contains a
`<meta http-equiv="content-security-policy">` tag with `sha256-` hashes in `script-src`.
If it does not, `mode` or placement is wrong and the SPA will fail closed in production.

### Step 7 — Re-verify cookie flags behind the tunnel
**Model:** sonnet — no production change expected; the deliverable is a test that pins the invariant.

Read `backend/src/evertold/auth/sessions.py` `set_session_cookie` / `clear_session_cookie`.
They already set `HttpOnly`, `SameSite=Lax`, and `Secure=settings.cookie_secure` — correct
behind the tunnel, no change needed. What is missing is a test that stops a future edit from
loosening them. Add the tests named in the Tests table to
`backend/tests/test_security_headers.py`; do not modify `sessions.py`.

### Step 8 — Document the split
**Model:** haiku — a reference doc assembled entirely from decisions already made above.

Create `docs/ops/SECURITY.md` with: a table of every header, its value, and which layer sets
it (SvelteKit meta vs backend middleware); the intersection rule and why the two policies
must stay disjoint; the `EVERTOLD_TRUSTED_PROXY` contract (**on only when the tunnel is the
sole ingress**, and what breaks if it is on while a port is published); the two body
ceilings and which paths get which; and a "how to debug a CSP violation" section pointing at
`EVERTOLD_CSP_REPORT_ONLY=1`.

Also append the four new keys to `.env.example` in the comment-above-the-key style:
`EVERTOLD_TRUSTED_PROXY`, `EVERTOLD_HSTS_MAX_AGE_SECONDS`, `EVERTOLD_MAX_REQUEST_BYTES`,
`EVERTOLD_MAX_UPLOAD_BYTES`. Set `EVERTOLD_TRUSTED_PROXY=1` in the phase-1 production block
of `.env.example`, with a comment that it belongs there and only there.

## Tests

New file `backend/tests/test_security_headers.py`, using the existing `client` fixture from
`backend/tests/conftest.py`. `EVERTOLD_*` env vars are set with `monkeypatch.setenv` followed
by `get_settings.cache_clear()`, exactly as `backend/tests/test_config.py` does.

| Test name | Setup | Expected result |
|---|---|---|
| `test_security_headers_present_on_api_response` | `GET /api/health` | `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Permissions-Policy` present |
| `test_csp_header_omits_default_and_script_src` | `GET /api/health` | CSP contains `frame-ancestors 'none'`; **asserts `default-src` and `script-src` are absent** — this is the SPA-bricking guard |
| `test_hsts_sent_when_cookie_secure` | `EVERTOLD_COOKIE_SECURE=1` | `Strict-Transport-Security: max-age=31536000; includeSubDomains` |
| `test_hsts_absent_when_cookie_insecure` | `EVERTOLD_COOKIE_SECURE=0` | No `Strict-Transport-Security` header at all |
| `test_hsts_absent_when_max_age_zero` | secure on, `EVERTOLD_HSTS_MAX_AGE_SECONDS=0` | No `Strict-Transport-Security` header |
| `test_csp_report_only_switches_header_name` | `EVERTOLD_CSP_REPORT_ONLY=1` | `Content-Security-Policy-Report-Only` set, `Content-Security-Policy` absent |
| `test_client_ip_ignores_forwarded_header_when_untrusted` | `trusted_proxy=False`, request carrying `CF-Connecting-IP: 9.9.9.9` | `client_ip()` returns the transport address, not `9.9.9.9` |
| `test_client_ip_prefers_cf_connecting_ip_when_trusted` | `trusted_proxy=True`, both `CF-Connecting-IP: 9.9.9.9` and `X-Forwarded-For: 1.1.1.1` | Returns `9.9.9.9` |
| `test_client_ip_falls_back_to_first_forwarded_hop` | `trusted_proxy=True`, only `X-Forwarded-For: 1.1.1.1, 2.2.2.2` | Returns `1.1.1.1` (leftmost, the original client) |
| `test_client_ip_handles_missing_transport_client` | `trusted_proxy=True`, `request.client is None`, no headers | Returns `"unknown"`, does not raise |
| `test_login_limit_is_per_forwarded_client` | `trusted_proxy=True`; exhaust the login limit from `CF-Connecting-IP: 1.1.1.1`, then one attempt from `2.2.2.2` | The second address is **not** rate-limited — the regression this phase exists to prevent |
| `test_oversized_body_is_refused_with_413` | `EVERTOLD_MAX_REQUEST_BYTES=1024`; POST `/api/claim` with a 2 KiB JSON body | 413, `detail` is the plain-language copy, and the route handler never runs |
| `test_body_at_exactly_the_limit_is_accepted` | `max_request_bytes=1024`, body exactly 1024 bytes | Not 413 (the route's own validation may still reject it) — boundary is `>` not `>=` |
| `test_upload_path_gets_the_higher_ceiling` | `max_request_bytes=1024`, `max_upload_bytes=1_048_576`; POST a 4 KiB body to `/api/imports/plan` | Not 413 |
| `test_streamed_body_without_content_length_is_capped` | `max_request_bytes=1024`; POST with a chunked iterator yielding 4 KiB and no `Content-Length` | 413 |
| `test_malformed_content_length_is_refused` | `Content-Length: abc` | 400, not a 500 |
| `test_session_cookie_is_httponly_samesite_lax_secure` | `EVERTOLD_COOKIE_SECURE=1`; claim a valid link | `Set-Cookie` contains `HttpOnly`, `SameSite=lax`, `Secure`, `Path=/` |
| `test_session_cookie_drops_secure_only_in_insecure_mode` | `EVERTOLD_COOKIE_SECURE=0` | `Set-Cookie` has `HttpOnly` and `SameSite=lax` but no `Secure` |

Existing `backend/tests/test_spa_serving.py` must stay green — the SPA catch-all now passes
through both middleware.

## Verification

```bash
cd backend && uv run pytest tests/test_security_headers.py -x -q
cd backend && uv run pytest -x -q -n auto
cd backend && uv run ruff check src tests && uv run ruff format --check src tests

cd frontend && npm run build
# The SPA half of the CSP must actually be emitted:
grep -o 'content-security-policy[^>]*' build/index.html | head -1     # must show sha256- hashes
cd frontend && npm run lint && npm run check

# Manual, and non-negotiable — a CSP mistake only shows up in a browser:
just serve-prod
# open http://localhost:8000, sign in, write an entry, open /admin, render a QR code,
# and confirm the browser console reports ZERO "Refused to ... because it violates the
# Content Security Policy" messages. A blank page here means the meta/header split is wrong.
```
