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
