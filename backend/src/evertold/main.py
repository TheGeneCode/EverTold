import logging
import mimetypes
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.exc import OperationalError

from evertold import __version__, db
from evertold.api import api_router
from evertold.config import get_settings
from evertold.dev_seed import ensure_dev_fixture
from evertold.journals.service import (
    ConflictStateError,
    ForbiddenError,
    InvalidShareTargetError,
    NotFoundError,
)
from evertold.people.service import (
    InvalidAudienceError,
    LastStewardError,
    PersonNotFoundError,
)
from evertold.prompts.reservoir import load_reservoir

logger = logging.getLogger(__name__)

# Python's mimetypes registry does not know `.webmanifest`, so `FileResponse` would guess and
# serve the web manifest as text/plain — which Chrome rejects, leaving the app uninstallable.
mimetypes.add_type("application/manifest+json", ".webmanifest")

# Domain exception -> (status, fallback copy). The service raises plain exceptions so the
# sync push path can reuse it without importing HTTP; the mapping lives here instead.
# Fallback copy is plain-language per the elder-first error rule (docs/UX-PRINCIPLES.md).
_ERROR_MAP: list[tuple[type[Exception], int, str]] = [
    (NotFoundError, 404, "We couldn't find that."),
    (ForbiddenError, 403, "Only the journal's writer can change entries."),
    (ConflictStateError, 409, "This entry is in the trash — restore it first."),
    (InvalidShareTargetError, 400, "We couldn't share it with those people."),
    (PersonNotFoundError, 404, "We couldn't find that person."),
    (InvalidAudienceError, 400, "That group doesn't belong to this journal."),
    (LastStewardError, 409, "There has to be at least one helper."),
]


def _register_error_handlers(app: FastAPI) -> None:
    def make_handler(status_code: int, fallback: str):  # noqa: ANN202 — local factory
        def handler(_request: Request, exc: Exception) -> JSONResponse:
            logger.info("%s -> %s", type(exc).__name__, status_code)
            return JSONResponse(status_code=status_code, content={"detail": str(exc) or fallback})

        return handler

    for exc_type, status_code, fallback in _ERROR_MAP:
        app.add_exception_handler(exc_type, make_handler(status_code, fallback))


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Startup work: seed the reservoir (always), then the flag-gated dev fixture."""
    # The reservoir is product content, not a dev convenience — load it on every boot so a
    # fresh instance always has curated questions to draw from. The upsert is idempotent.
    # An unmigrated database (no reservoir_prompt table) is a degraded-health signal, not a
    # boot crash: prod always migrates before boot, so skip-and-warn is the safe path here.
    try:
        with db.session_scope() as session:
            count = load_reservoir(session)
        logger.info("Reservoir loaded (%d prompts)", count)
    except OperationalError:
        logger.warning("Reservoir not loaded: database is not migrated yet")
    if get_settings().dev_seed:
        logger.warning("EVERTOLD_DEV_SEED is on — dev Steward session active")
        with db.session_scope() as session:
            ensure_dev_fixture(session)
    yield


def _is_api_path(requested: str) -> bool:
    """Whether a catch-all path is really an API route the SPA must not swallow.

    Leading slashes are stripped and the comparison is case-insensitive so `//api/x`
    and `/API/x` cannot slip past the guard and get answered with the SPA shell.
    """
    normalized = requested.lstrip("/").lower()
    return normalized == "api" or normalized.startswith("api/")


def _spa_response(static_dir: Path, requested: str) -> FileResponse:
    """Serve a file from the SPA build, falling back to the shell for client-side routes.

    The `is_relative_to` check on the *resolved* path is the traversal guard: anything
    that escapes `static_dir` (encoded `..`, absolute paths, symlinks) resolves outside
    the root and is answered with `index.html` instead of the file it asked for.
    """
    root = static_dir.resolve()
    index = root / "index.html"
    candidate = (root / requested).resolve()
    if candidate != index and candidate.is_relative_to(root) and candidate.is_file():
        return FileResponse(candidate)
    if not index.is_file():
        # A broken or half-copied frontend build: fail cleanly instead of letting
        # FileResponse raise from inside the response cycle.
        logger.error("SPA shell missing at %s", index)
        raise HTTPException(status_code=404)
    return FileResponse(index)


def create_app() -> FastAPI:
    app = FastAPI(title="Evertold", version=__version__, lifespan=_lifespan)
    app.include_router(api_router)
    _register_error_handlers(app)

    settings = get_settings()
    static_dir = settings.static_dir
    if static_dir is not None and not static_dir.is_dir():
        # Misconfigured EVERTOLD_STATIC_DIR (missing, or pointing at a file) would
        # otherwise serve that file's bytes as the shell. Refuse to mount instead.
        logger.error("EVERTOLD_STATIC_DIR is not a directory: %s; serving the API only", static_dir)
        static_dir = None

    if static_dir is not None:
        mounted_dir = static_dir
        logger.info("Serving the SPA from %s", mounted_dir)

        # Registered after the API router, so real /api/* routes always win.
        @app.get("/{requested:path}", include_in_schema=False)
        def spa(requested: str) -> FileResponse:
            if _is_api_path(requested):
                # Unknown API paths stay JSON 404s rather than returning the SPA shell.
                raise HTTPException(status_code=404)
            return _spa_response(mounted_dir, requested)
    else:
        logger.info("No static dir configured; serving the API only")

    logger.info("Evertold app created (version=%s)", __version__)
    return app


app = create_app()
