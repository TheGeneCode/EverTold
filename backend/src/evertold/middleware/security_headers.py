"""Response headers that make the tunnel-served SPA safe to leave on the public internet.

The Content-Security-Policy here is deliberately partial. SvelteKit's build-time `kit.csp`
emits a `<meta http-equiv="Content-Security-Policy">` into `index.html` carrying
`default-src`, `script-src` and `style-src` with per-build hashes for its own inline
bootstrap. Browsers enforce every policy they are given as an *intersection*, so a
`default-src 'self'` in this header would block that inline script no matter what the meta
policy allows — the SPA would render a blank page. So this header carries only the
directives `<meta>` cannot express (`frame-ancestors`) plus ones that cannot conflict.
Change one without the other and the app breaks: see docs/ops/HARDENING.md.
"""

import logging

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from evertold.config import get_settings
from evertold.http_paths import is_api_path

logger = logging.getLogger(__name__)

#: Directives owned by this header. `default-src` and `script-src`/`style-src` are
#: intentionally absent — see the module docstring.
_CSP_DIRECTIVES = (
    "frame-ancestors 'none'",  # ignored inside <meta>, so it can only live here
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
)

#: The policy for an attachment blob response (`api/attachments.py`). A route-set header wins
#: over the middleware's `setdefault`, so this must restate `_CSP_DIRECTIVES` itself.
#: `sandbox` + `default-src 'none'` mean that even a mislabelled document opened by top-level
#: navigation cannot run script or reach the origin; img/media/style allowances let a photo
#: or recording opened directly still display. BACKLOG #28.
ATTACHMENT_CSP = "; ".join(
    (
        *_CSP_DIRECTIVES,
        "sandbox",
        "default-src 'none'",
        "img-src 'self'",
        "media-src 'self'",
        "style-src 'unsafe-inline'",
    )
)

_STATIC_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    # The tunnel hostname must never leak into a third party's logs via a referrer, and
    # nothing in this app links off-site anyway.
    "Referrer-Policy": "no-referrer",
    # Recording a voice answer needs the microphone, on this origin only. Camera and
    # geolocation stay denied so a future dependency cannot quietly start asking.
    "Permissions-Policy": "camera=(), microphone=(self), geolocation=(), interest-cohort=()",
}

# `X-Frame-Options` is deliberately NOT set. `frame-ancestors 'none'` above supersedes it
# in every browser that can run the SvelteKit ES2020 bundle this app ships, so adding it
# would only create a second place to keep in sync. See docs/ops/HARDENING.md.

#: Set on API responses only. An authenticated JSON body must never sit in a shared proxy
#: cache or a browser's back/forward cache — `no-store` is the only directive that forbids
#: writing it to disk at all, and unlike `no-cache` it needs no revalidation round-trip.
#: The SPA shell and its hashed `_app/immutable/` assets are deliberately excluded: those
#: are public, content-addressed, and *should* cache.
_API_CACHE_CONTROL = "no-store"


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

                if is_api_path(scope["path"]):
                    # setdefault, so a route that set its own value keeps it — see
                    # `api/admin/links.py`'s claim-link fragment response.
                    headers.setdefault("Cache-Control", _API_CACHE_CONTROL)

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
