import logging
import mimetypes
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from genekit.same_origin import SameOriginWriteGuard
from sqlalchemy.exc import OperationalError

from evertold import __version__, db
from evertold.api import api_router
from evertold.attachments.blobs import BlobError, BlobTooLargeError
from evertold.attachments.mime import UnsupportedMediaError
from evertold.attachments.service import InvalidAttachmentIdError, TooManyAttachmentsError
from evertold.attachments.transcriber_presence import warn_if_missing
from evertold.attachments.transcripts import (
    LeaseLostError,
    NotARecordingError,
    TranscriptionOffError,
)
from evertold.auth.setup_code import announce_setup_code
from evertold.config import get_settings
from evertold.dev_seed import ensure_dev_fixture
from evertold.http_paths import is_api_path
from evertold.importer.apply import ImportApplyError
from evertold.importer.people import ImportPlanError
from evertold.importer.reader import ArchiveError
from evertold.jobs.cadence import run_cadence_tick
from evertold.jobs.digest import run_digest_tick
from evertold.jobs.maintenance import run_optimize_tick
from evertold.journals.service import (
    ConflictStateError,
    ForbiddenError,
    InvalidShareTargetError,
    NotFoundError,
)
from evertold.logging_config import configure_logging
from evertold.mail.worker import run_email_tick
from evertold.middleware.body_limit import BodyLimitMiddleware
from evertold.middleware.security_headers import SecurityHeadersMiddleware
from evertold.models import utcnow
from evertold.people.service import (
    AlreadyWritesError,
    DefaultAudienceInUseError,
    DeviceRevokedError,
    InvalidAudienceError,
    LastStewardError,
    PersonNotFoundError,
    SelfGrantError,
    SelfRemovalError,
    UnknownSurfaceError,
)
from evertold.prompts.reservoir import load_reservoir
from evertold.reactions.service import InvalidEmojiError, TooManyReactionsError

logger = logging.getLogger(__name__)

_CROSS_SITE_REFUSED = "That request came from another website, so we did not carry it out."

# Python's mimetypes registry does not know `.webmanifest`, so `FileResponse` would guess and
# serve the web manifest as text/plain — which Chrome rejects, leaving the app uninstallable.
mimetypes.add_type("application/manifest+json", ".webmanifest")

# Domain exception -> (status, fallback copy). The service raises plain exceptions so the
# sync push path can reuse it without importing HTTP; the mapping lives here instead.
# Fallback copy is plain-language per the elder-first error rule (docs/UX-PRINCIPLES.md).
_ERROR_MAP: list[tuple[type[Exception], int, str]] = [
    (AlreadyWritesError, 409, "They already have a journal."),
    (ArchiveError, 400, "We couldn't read that file."),
    (ImportPlanError, 400, "We couldn't work out what that import would change."),
    (ImportApplyError, 409, "We couldn't finish that import."),
    (UnsupportedMediaError, 415, "We can take photos and voice recordings, but not that."),
    (TooManyAttachmentsError, 409, "That's plenty of files for one memory."),
    # BlobTooLargeError before BlobError: it subclasses BlobError, and Starlette's handler
    # lookup walks the MRO, so registering the base class first would swallow the more
    # specific 413 and answer every oversize blob with the generic 400 instead.
    (BlobTooLargeError, 413, "That file is too big for us to take."),
    (BlobError, 400, "We couldn't read that file."),
    # 409, not 404, for the Journaler route; the worker router 404s before the domain runs.
    (TranscriptionOffError, 409, "Writing down recordings isn't turned on here."),
    (LeaseLostError, 409, "Someone else already finished that one."),
    (NotARecordingError, 422, "Only voice recordings have words to write down."),
    (InvalidAttachmentIdError, 422, "We couldn't read that file."),
    (NotFoundError, 404, "We couldn't find that."),
    (ForbiddenError, 403, "Only the journal's writer can change entries."),
    (InvalidEmojiError, 422, "Please pick an emoji."),
    (TooManyReactionsError, 409, "That's plenty of reactions for one memory."),
    (ConflictStateError, 409, "This entry is in the trash — restore it first."),
    (InvalidShareTargetError, 400, "We couldn't share it with those people."),
    (PersonNotFoundError, 404, "We couldn't find that person."),
    (InvalidAudienceError, 400, "That group doesn't belong to this journal."),
    (LastStewardError, 409, "There has to be at least one helper."),
    (SelfRemovalError, 409, "You can't remove yourself."),
    (DeviceRevokedError, 409, "That device is already signed out, so its name can't be changed."),
    (SelfGrantError, 409, "They already write this journal."),
    (UnknownSurfaceError, 400, "We don't know that screen."),
    (
        DefaultAudienceInUseError,
        409,
        "This group is the standing default — choose a different one first.",
    ),
]


def _register_error_handlers(app: FastAPI) -> None:
    def make_handler(status_code: int, fallback: str):  # noqa: ANN202 — local factory
        def handler(_request: Request, exc: Exception) -> JSONResponse:
            logger.info("%s -> %s", type(exc).__name__, status_code)
            return JSONResponse(status_code=status_code, content={"detail": str(exc) or fallback})

        return handler

    for exc_type, status_code, fallback in _ERROR_MAP:
        app.add_exception_handler(exc_type, make_handler(status_code, fallback))


def _cadence_job() -> None:
    """The scheduler's entry point: a module-level function (not a lifespan closure) so
    APScheduler can hold a stable reference to it. Opens its own session per run and never
    lets an exception escape — an uncaught one would kill the background thread, silently
    stopping every future tick.
    """
    try:
        with db.session_scope() as session:
            count = run_cadence_tick(session)
        logger.info("Cadence job complete: %d journal(s) newly offered", count)
    except Exception:
        logger.exception("Cadence job crashed; the scheduler thread survives for the next tick")


def _email_job() -> None:
    """The email scheduler's entry point, same shape as `_cadence_job`: its own session per
    run, and no exception is ever allowed to escape and kill the background thread."""
    try:
        with db.session_scope() as session:
            sent, failed = run_email_tick(session)
        logger.info("Email job complete: %d sent, %d failed", sent, failed)
    except Exception:
        logger.exception("Email job crashed; the scheduler thread survives for the next tick")


def _digest_job() -> None:
    """The digest scheduler's entry point, same shape as `_cadence_job`: its own session per
    run, and no exception is ever allowed to escape and kill the background thread."""
    try:
        with db.session_scope() as session:
            count = run_digest_tick(session)
        logger.info("Digest job complete: %d digest(s) queued", count)
    except Exception:
        logger.exception("Digest job crashed; the scheduler thread survives for the next tick")


def _optimize_job() -> None:
    """The database-maintenance entry point, same shape as `_cadence_job`: its own session
    per run, and no exception is ever allowed to escape and kill the background thread."""
    try:
        with db.session_scope() as session:
            run_optimize_tick(session)
    except Exception:
        logger.exception("Optimize job crashed; the scheduler thread survives for the next tick")


def _transcriber_check_job() -> None:
    """The missing-Transcriber check's entry point, same shape as `_cadence_job`: its own
    session per run, and no exception is ever allowed to escape and kill the background thread."""
    try:
        with db.session_scope() as session:
            warn_if_missing(session)
    except Exception:
        logger.exception("Transcriber check crashed; the scheduler thread survives")


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Startup work: seed the reservoir (always), the flag-gated dev fixture, then start the
    shared cadence/email scheduler; shut the scheduler down cleanly on the way out."""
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
    try:
        with db.session_scope() as session:
            announce_setup_code(session)
    except OperationalError:
        logger.warning("Setup code not announced: database is not migrated yet")
    settings = get_settings()
    if settings.dev_seed:
        logger.warning("EVERTOLD_DEV_SEED is on — dev Steward session active")
        with db.session_scope() as session:
            ensure_dev_fixture(session)

    scheduler: BackgroundScheduler | None = None
    if settings.cadence_enabled:
        # Thread-based (sync sessions), UTC-scheduled. `next_run_time=utcnow()` runs one tick
        # at startup so a fresh boot surfaces a question without waiting a whole interval;
        # `max_instances=1` + `coalesce` mean ticks never overlap and a missed wake collapses
        # to a single catch-up run rather than a backlog.
        scheduler = BackgroundScheduler(timezone="UTC")
        scheduler.add_job(
            _cadence_job,
            "interval",
            minutes=settings.cadence_tick_minutes,
            id="cadence",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            next_run_time=utcnow(),
        )
        logger.info("Cadence job scheduled (every %d min)", settings.cadence_tick_minutes)

    if settings.mail_enabled:
        # Two differences from the cadence job: no `next_run_time=utcnow()` (a boot must not
        # fire a burst of queued mail before the operator can intervene), and the scheduler
        # object is shared rather than a second one.
        scheduler = scheduler or BackgroundScheduler(timezone="UTC")
        scheduler.add_job(
            _email_job,
            "interval",
            minutes=settings.email_tick_minutes,
            id="email",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        logger.info("Email job scheduled (every %d min)", settings.email_tick_minutes)

    if settings.mail_enabled and settings.digest_enabled:
        # No `next_run_time` — same reason as the email worker: a restart must not fire a
        # sweep before an operator can intervene.
        scheduler = scheduler or BackgroundScheduler(timezone="UTC")
        scheduler.add_job(
            _digest_job,
            "interval",
            minutes=settings.digest_tick_minutes,
            id="digest",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        logger.info("Digest job scheduled (every %d min)", settings.digest_tick_minutes)

    if settings.db_optimize_enabled:
        # No `next_run_time`: `_set_sqlite_pragmas` already runs the first-connection form
        # (`PRAGMA optimize=0x10002`) on every boot, so firing the periodic form at startup
        # too would only make a restart loop re-ANALYZE. Shares the scheduler object rather
        # than starting a second one, like the email and digest jobs.
        scheduler = scheduler or BackgroundScheduler(timezone="UTC")
        scheduler.add_job(
            _optimize_job,
            "interval",
            hours=settings.db_optimize_tick_hours,
            id="db_optimize",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        logger.info("Database optimize job scheduled (every %d h)", settings.db_optimize_tick_hours)

    if settings.transcription_available:
        # No `next_run_time`: a worker that starts together with the app needs a moment to make
        # its first call, and a check at boot would warn about it wrongly.
        scheduler = scheduler or BackgroundScheduler(timezone="UTC")
        scheduler.add_job(
            _transcriber_check_job,
            "interval",
            hours=1,
            id="transcriber_check",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        logger.info("Transcriber check scheduled (every hour)")

    if scheduler is not None:
        scheduler.start()
        logger.info("Background scheduler started")
    try:
        yield
    finally:
        if scheduler is not None:
            # wait=False: do not block shutdown on an in-flight tick. The next boot's startup
            # run catches up anyway, and a hung tick must not wedge the ASGI shutdown.
            scheduler.shutdown(wait=False)
            logger.info("Cadence scheduler stopped")


def _spa_response(static_dir: Path, requested: str) -> FileResponse:
    """Serve a file from the SPA build, falling back to the shell for client-side routes.

    The `is_relative_to` check on the *resolved* path is the traversal guard: anything
    that escapes `static_dir` (encoded `..`, absolute paths, symlinks) resolves outside
    the root and is answered with `index.html` instead of the file it asked for.
    """
    try:
        root = static_dir.resolve()
    except OSError:
        # static_dir is only checked with .is_dir() once, at startup. If it becomes
        # unresolvable afterward -- a dropped NAS mount, a permission change -- every
        # request would otherwise crash here instead of surfacing a clean error.
        logger.error("SPA static dir became unresolvable: %s", static_dir)
        raise HTTPException(status_code=503, detail="The app isn't available right now.") from None
    index = root / "index.html"
    try:
        candidate = (root / requested).resolve()
    except (ValueError, OSError):
        # A literal NUL byte (e.g. a decoded `%00`) makes os.path.realpath raise ValueError
        # instead of returning a path. A path segment past the filesystem's NAME_MAX (e.g.
        # Windows MAX_PATH, or Linux's 255-byte-per-component limit) makes the underlying
        # stat/realpath syscall raise OSError (ENAMETOOLONG) instead. Both cases mean the
        # request doesn't resolve to a real file, so fall through to the shell rather than
        # crashing the request.
        candidate = None
    is_within_root = candidate is not None and candidate != index and candidate.is_relative_to(root)
    if is_within_root:
        try:
            candidate_is_file = candidate.is_file()
        except OSError:
            # pathlib's is_file() swallows ENOENT/ENOTDIR/EBADF/ELOOP but not EACCES, so a
            # file whose permissions were revoked after deploy would otherwise crash the
            # request instead of falling back to the shell.
            candidate_is_file = False
        if candidate_is_file:
            return FileResponse(candidate)
    try:
        index_is_file = index.is_file()
    except OSError:
        index_is_file = False
    if not index_is_file:
        # A broken or half-copied frontend build (or an unreadable index.html): fail
        # cleanly instead of letting FileResponse raise from inside the response cycle.
        logger.error("SPA shell missing at %s", index)
        raise HTTPException(status_code=404)
    return FileResponse(index)


def create_app() -> FastAPI:
    settings = get_settings()
    # First thing in the process: everything below this line logs, and a handler installed
    # afterwards would miss the startup records that matter most when a boot goes wrong.
    configure_logging(settings.data_dir, level=settings.log_level)
    for warning in settings.insecure_setting_warnings():
        logger.warning("%s", warning)
    # Swagger UI and ReDoc load their assets from a CDN, which the self-contained invariant
    # forbids, and the schema map is of no use to a family. `app.openapi()` still builds the
    # schema for tests/test_schemas_package.py.
    app = FastAPI(
        title="Evertold",
        version=__version__,
        lifespan=_lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    # `add_middleware` inserts at the front of Starlette's list, so the LAST call here ends
    # up OUTERMOST. Order, innermost first: BodyLimitMiddleware, then
    # SameOriginWriteGuard (so a cross-site write is refused with a 403 before the
    # body limit reads a single byte), then SecurityHeadersMiddleware outermost (so its
    # headers land on both the guard's 403 and the cap's 413). All three are raw ASGI
    # middleware, so there is no BaseHTTPMiddleware task group to worry about here.
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(
        SameOriginWriteGuard,
        # The transcriber worker and curl send neither header, and hold no cookie to abuse.
        allow_missing=True,
        guards=is_api_path,
        refuse=JSONResponse(status_code=403, content={"detail": _CROSS_SITE_REFUSED}),
    )
    app.add_middleware(SecurityHeadersMiddleware)
    app.include_router(api_router)
    _register_error_handlers(app)

    if settings.dev_mailbox_api:
        # Dev-only and off by default: this route exposes every emailed link in plaintext.
        # Mounted here (per app instance) rather than at api/__init__.py import time, since
        # `evertold.api` is only ever imported once per process.
        from evertold.api.dev import router as dev_router

        app.include_router(dev_router, prefix="/api")

    if settings.dev_seed_api:
        # Dev-only and off by default, gated separately from dev_mailbox_api: this route
        # writes arbitrary entries to any journal_id with no auth check.
        from evertold.api.dev import seed_router

        app.include_router(seed_router, prefix="/api")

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
            if is_api_path(requested):
                # Unknown API paths stay JSON 404s rather than returning the SPA shell.
                raise HTTPException(status_code=404)
            return _spa_response(mounted_dir, requested)
    else:
        logger.info("No static dir configured; serving the API only")

    logger.info("Evertold app created (version=%s)", __version__)
    return app


app = create_app()
