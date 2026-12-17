"""Refuse state-changing API requests that a browser says came from another site.

`SameSite=Lax` on the session cookie (`auth/sessions.py`) keeps it off requests started by
*other sites*, but a sibling subdomain on the operator's domain (say a forgotten blog on
`blog.example.org` next to `memories.example.org`) counts as the *same site*. A page there can
submit a plain `multipart/form-data` POST — an attachment upload, an import — and the browser
attaches the cookie. No CORS preflight stands in the way: those are "simple" requests.

Every current browser labels each request with `Sec-Fetch-Site`, and a request this app's own
pages send is always `same-origin`. So an unsafe-method `/api/` request labelled `same-site` or
`cross-site` is refused with a 403 before a single body byte is read. Modelled on Go 1.25's
`net/http.CrossOriginProtection`, minus its Origin-header fallback.

A *missing* header must pass. The transcriber worker, Playwright's API request context, curl
and pre-2023 browsers send none; those browsers are still covered against other sites by
`SameSite=Lax`, and non-browser clients carry no ambient cookie to abuse in the first place.
`none` (a user typing a URL or following a bookmark) also passes.
"""

import logging

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from evertold.http_paths import is_api_path

logger = logging.getLogger(__name__)

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

#: `Sec-Fetch-Site` values that mean "not one of this app's own pages". Compared as bytes,
#: lower-cased, straight off the ASGI header list.
_REFUSED_SITES = frozenset({b"cross-site", b"same-site"})

_REFUSED = "That request came from another website, so we did not carry it out."


class CrossOriginGuardMiddleware:
    """Raw ASGI middleware, like `BodyLimitMiddleware`: it must answer before anything reads
    `receive`, and it has no business wrapping the response stream."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method: str = scope["method"]
        path: str = scope["path"]
        if method in _SAFE_METHODS or not is_api_path(path):
            await self.app(scope, receive, send)
            return

        site = next(
            (value.lower() for key, value in scope.get("headers", []) if key == b"sec-fetch-site"),
            None,
        )
        if site in _REFUSED_SITES:
            # Path only — never the query string, which may carry a token.
            logger.warning("Refused a %s %s from a %s page", method, path, site.decode("latin-1"))
            # Answered without touching `receive`: the body is never read.
            await JSONResponse(status_code=403, content={"detail": _REFUSED})(scope, receive, send)
            return

        # Missing header, `none` or `same-origin`: see the module docstring for why a missing
        # header must pass.
        await self.app(scope, receive, send)
