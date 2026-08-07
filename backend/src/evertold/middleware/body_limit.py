"""Reject oversized request bodies before a route ever sees them.

Two ceilings: a tight default, and a much higher one for the import archive upload, which
is a whole family's export coming back in. Both are checked twice — once against the
declared `Content-Length` (cheap, catches everything a normal client sends) and once while
the body streams (a chunked request declares no length at all, and skipping that case is
how a "limit" ends up limiting nothing).
"""

import logging

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from evertold.config import get_settings

logger = logging.getLogger(__name__)

#: Paths under this prefix get `max_upload_bytes` instead of `max_request_bytes`. Must match
#: the mounted prefix of `evertold.api.imports.router` (`/admin/import`, under `/api`) —
#: not the module's filename.
_UPLOAD_PREFIX = "/api/admin/import"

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
                    # An HTTPException, not a plain exception: FastAPI's own body-parsing
                    # code (`fastapi.routing`) wraps `request.body()`/`request.form()` in a
                    # broad `except Exception` that would otherwise flatten this into a
                    # generic 400 "There was an error parsing the body" — it explicitly
                    # re-raises HTTPException unchanged, so Starlette's ExceptionMiddleware
                    # (which always wraps the router, below this middleware) answers with
                    # the real 413 instead.
                    raise HTTPException(status_code=413, detail=_TOO_LARGE)
            return message

        await self.app(scope, guarded_receive, send)
