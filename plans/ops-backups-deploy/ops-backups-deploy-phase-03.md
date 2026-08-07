# Plan: Ops, backups & NAS deployment — Phase 3: Rate limits, log hygiene & dependency audit

## Notes for future plans (from Phase 2)

- New sync/search rate limits should bucket via `client_bucket(request, prefix)` in
  `backend/src/evertold/auth/ratelimit.py` — it now resolves through `client_ip()`, which
  is tunnel-aware (`EVERTOLD_TRUSTED_PROXY`). Do not read `request.client.host` directly for
  any new rate-limited route, or it will collapse to one shared bucket behind the tunnel
  again, exactly the phase-2 regression.
- If this phase registers any new ASGI middleware (e.g. for log redaction), remember
  Starlette's `add_middleware` inserts at the front of its list, so the **last**
  `add_middleware` call ends up **outermost**. `main.py`'s existing order is
  `BodyLimitMiddleware` (added first → innermost) then `SecurityHeadersMiddleware` (added
  second → outermost) — deliberately swapped from a naive reading, because a
  `BaseHTTPMiddleware` (which `SecurityHeadersMiddleware` is) sitting between
  `BodyLimitMiddleware` and the router wraps the downstream app in a nested
  `anyio.create_task_group()`, and an `HTTPException` raised from inside
  `BodyLimitMiddleware`'s streaming guard gets flattened into an `ExceptionGroup` there —
  which FastAPI's `except HTTPException: raise` passthrough in `fastapi/routing.py` does
  **not** match, so it falls through to a generic 400 instead of the intended status code.
  Any new raw-ASGI middleware that raises `HTTPException` from inside a wrapped `receive`
  or `send` callback should stay adjacent to `ExceptionMiddleware` (i.e. added before any
  `BaseHTTPMiddleware`-based middleware), not have one sandwiched in between.
- The import archive upload lives at `/api/admin/import/{preview,apply}` (router prefix is
  `/admin/import`, not `/imports` — the module filename is misleading). Any new path-prefix
  logic (rate limits, logging exemptions, etc.) should match the real mounted prefix; grep
  `backend/src/evertold/api/__init__.py` for the authoritative prefix list rather than
  guessing from filenames.

## Phase Context

Phase 3 of 7. Phase 2 fixed client-IP resolution behind the tunnel and added security
headers and body caps.
This phase finishes the security pass: rate limits on the sync and search paths (today only
login, claim and unsubscribe are limited), a logging setup that redacts tokens and never
records request bodies, on-disk log rotation, and a `just audit` step wired into `just check`.
Run this after `ops-backups-deploy-phase-02.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

Stack decisions live in `plans/ops-backups-deploy/strategy-ops-backups-deploy.md`.

## Context

Two gaps remain after phase 2. First, `/api/sync/*` and `/api/search` are unlimited — sync
is called on every reconnect by every device and search runs FTS5 queries, so both are the
natural targets once the app is on the public internet. Second, there is no logging
configuration at all: the app relies on uvicorn's defaults, which write an access line for
every request including its **query string**. The claim flow's URL is
`/join?token=<single-use-secret>`, and that path is served by the SPA catch-all — so today,
turning the app on in production writes every family member's claim token into the container
log in plaintext.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Limiter to extend (module-level singleton, fixed window, injectable `now`) | `backend/src/evertold/auth/ratelimit.py` — `RateLimiter`, `RateLimit`, `client_bucket`, `client_ip` (added in phase 2) |
| Existing limit call pattern (build `RateLimit`, `limiter.check`, raise 429) | `backend/src/evertold/api/auth.py` L66-70, L255-259 |
| Routes to protect | `backend/src/evertold/api/sync.py`, `backend/src/evertold/api/search.py` |
| Authenticated caller (for per-session buckets) | `backend/src/evertold/auth/deps.py` — the current-person dependency used by sync/search |
| Where logging would be configured | `backend/src/evertold/main.py` — `create_app()` (L220); `logger = logging.getLogger(__name__)` at L36 |
| Data dir for the log file | `backend/src/evertold/config.py` — `data_dir` (L14) |
| Docker-level log rotation (already set in phase 1) | `docker-compose.prod.yml` — `logging.options.max-size` |
| Alembic's logging caveat (`disable_existing_loggers=False` is load-bearing) | `backend/alembic/env.py` |
| Check recipe to extend | `justfile` — `check:` (last recipe) |

## Approach

Rate limits for sync and search bucket by **device-session id** rather than IP: a whole
household behind one NAT address must not throttle itself, and both routes are already
authenticated so a stable per-caller identity is available. IP remains the fallback for the
unauthenticated case. Limits are generous — the point is a ceiling on abuse, not a quota.

Logging gets one `configure_logging()` function called at the top of `create_app()`,
installing a `dictConfig` with a `RedactingFilter` on every handler. The filter does two
things: rewrites token-shaped substrings in any formatted message, and **drops uvicorn
access-log records whose path carries a query string at all**. Dropping rather than
rewriting is the right call for access logs specifically — the only query strings this app
uses are `?token=` and search terms (which are family content), so neither belongs in a log
file, and a redaction regex that misses one new parameter name fails silently.

Considered and rejected: `--no-access-log`. That loses the ability to see traffic at all,
which matters when debugging a tunnel. Filtering keeps the line and drops the query.

## Implementation Steps

### Step 1 — Rate-limit settings
**Model:** haiku — four bounded `Field` declarations in an established style.

Modify `backend/src/evertold/config.py`. Add after `claim_attempts_per_hour` (L43):

```python
    # Sync is called on every reconnect by every device, so this is a ceiling on abuse, not a
    # quota: a normal phone coming back online makes a handful of calls, and an elder's
    # offline draft flushing after a week makes a few more. Per device session, not per
    # address — a whole household behind one NAT must never throttle itself.
    sync_attempts_per_minute: int = Field(default=120, ge=10, le=10_000)
    # Search runs an FTS5 query per call. Generous enough that type-ahead would survive it,
    # tight enough that a scripted crawl of the index does not.
    search_attempts_per_minute: int = Field(default=60, ge=10, le=10_000)
```

### Step 2 — Per-session bucketing
**Model:** opus — the fallback path (unauthenticated caller) is where a bypass hides.

Modify `backend/src/evertold/auth/ratelimit.py`. Add after `client_bucket`:

```python
def session_bucket(request: Request, prefix: str, *, session_id: str | None) -> str:
    """A per-device-session bucket, falling back to the client address.

    Used for authenticated, high-frequency routes (sync, search): a family sharing one home
    address would otherwise share one bucket and throttle itself, while a device that has
    genuinely gone haywire would be indistinguishable from its siblings. The address
    fallback exists so an unauthenticated caller can never escape the limit merely by
    omitting a session.
    """
    if session_id:
        return f"{prefix}:session:{session_id}"
    return f"{prefix}:addr:{client_ip(request)}"
```

### Step 3 — Apply the limits
**Model:** opus — must not change the sync contract; a 429 on a push must be retryable, not a data-loss path.

Modify `backend/src/evertold/api/sync.py` and `backend/src/evertold/api/search.py`.

For each rate-limited route, add `request: Request` to the signature (if absent) and insert
the guard as the **first** statement in the handler, mirroring `api/auth.py`:

```python
    limit = RateLimit(
        max_attempts=get_settings().sync_attempts_per_minute, window=timedelta(minutes=1)
    )
    if not limiter.check(session_bucket(request, "sync", session_id=current.device_session_id), limit):
        logger.warning("Rate-limited a sync call")
        raise HTTPException(status_code=429, detail=_TOO_MANY_ATTEMPTS)
```

Use `"search"` and `search_attempts_per_minute` for the search route.

Read `backend/src/evertold/auth/deps.py` to find the exact attribute holding the device
session id on the authenticated-caller object and use that name; do not invent one.

**Critical:** the sync client must treat 429 as retryable. Check
`frontend/src/lib/sync/` for the outbox's error handling — if a non-2xx currently drops or
dead-letters an outbox item, a 429 would silently lose an elder's unsynced draft, which
violates the CLAUDE.md safety invariant. If 429 is not already retried with backoff, add it
to the retryable set in the same phase and cover it with a Vitest case. This is the one part
of this phase that can lose data.

### Step 4 — Logging configuration with token redaction
**Model:** opus — the redaction contract is the whole point; a regex that misses a case fails silently and forever.

Create `backend/src/evertold/logging_config.py`:

```python
"""One logging setup for the whole process: redaction, rotation, and a quiet access log.

Two things must never reach a log file. Claim, invite and unsubscribe tokens are single-use
secrets that arrive in a URL the browser navigates to (`/join?token=...`), and that URL is
served by the SPA catch-all — so uvicorn's default access log writes every family member's
claim token in plaintext. And entry bodies are the family's memories; nothing in this app
has any business logging one.

The access-log rule is to DROP the query string entirely rather than pattern-match secrets
out of it. The only query strings this app uses are the token links and search terms, and
neither belongs in a log; a redaction pattern that misses a parameter added next year fails
silently, whereas dropping the whole query cannot.
"""

import logging
import logging.config
import re
from pathlib import Path
from typing import Any

#: Matches `token=<value>` / `"token": "<value>"` in any formatted message, whichever
#: quoting style produced it. Deliberately broad: over-redacting a log line costs nothing.
_TOKEN_PATTERN = re.compile(
    r"""((?:token|secret|password|authorization)["']?\s*[=:]\s*["']?)([A-Za-z0-9._\-]{6,})""",
    re.IGNORECASE,
)
_REDACTED = "[redacted]"

#: uvicorn's access formatter puts the request line (with query string) in args[2].
_ACCESS_LOGGER = "uvicorn.access"


class RedactingFilter(logging.Filter):
    """Rewrites token-shaped values out of a record, and strips query strings from
    access-log records. Returns True always — the record is sanitised, never dropped, so a
    request that was rate-limited or refused is still visible in the log."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == _ACCESS_LOGGER and isinstance(record.args, tuple) and len(record.args) > 2:
            args = list(record.args)
            path = args[2]
            if isinstance(path, str) and "?" in path:
                args[2] = path.split("?", 1)[0] + "?[redacted]"
                record.args = tuple(args)
        message = record.getMessage()
        if _TOKEN_PATTERN.search(message):
            record.msg = _TOKEN_PATTERN.sub(rf"\1{_REDACTED}", message)
            record.args = ()
        return True


def logging_config(data_dir: Path, *, level: str = "INFO") -> dict[str, Any]:
    """The dictConfig. Split out from `configure_logging` so tests can assert on it
    without mutating the interpreter's global logging state."""
    log_dir = data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    return {
        "version": 1,
        # False is load-bearing, the same way it is in alembic/env.py: True switches off
        # every logger that already exists, and `evertold.*` loggers are created at import
        # time — before create_app() runs — so True would silence the whole application.
        "disable_existing_loggers": False,
        "filters": {"redact": {"()": RedactingFilter}},
        "formatters": {
            "plain": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
        },
        "handlers": {
            "console": {
                "class": "logging.StreamHandler",
                "formatter": "plain",
                "filters": ["redact"],
            },
            "file": {
                # Rotation on the data volume, independent of Docker's json-file rotation
                # (docker-compose.prod.yml). Both exist on purpose: the Docker log is what
                # `docker compose logs` shows, this one survives a container recreate.
                "class": "logging.handlers.RotatingFileHandler",
                "filename": str(log_dir / "evertold.log"),
                "maxBytes": 10 * 1024 * 1024,
                "backupCount": 5,
                "encoding": "utf-8",
                "formatter": "plain",
                "filters": ["redact"],
            },
        },
        "root": {"level": level, "handlers": ["console", "file"]},
        "loggers": {
            "uvicorn": {"level": level, "handlers": ["console", "file"], "propagate": False},
            "uvicorn.access": {
                "level": level,
                "handlers": ["console", "file"],
                "filters": ["redact"],
                "propagate": False,
            },
        },
    }


def configure_logging(data_dir: Path, *, level: str = "INFO") -> None:
    logging.config.dictConfig(logging_config(data_dir, level=level))
```

The filter is attached to **both** the handlers and the `uvicorn.access` logger: a filter on
a logger runs before propagation, a filter on a handler runs at emit time, and having both
means a record cannot reach either sink unsanitised.

### Step 5 — Wire it into app creation
**Model:** sonnet — three lines, with the ordering constraint spelled out.

Modify `backend/src/evertold/main.py` `create_app()`. Make `configure_logging(...)` the very
first statement, before `FastAPI(...)`:

```python
def create_app() -> FastAPI:
    settings = get_settings()
    # First thing in the process: everything below this line logs, and a handler installed
    # afterwards would miss the startup records that matter most when a boot goes wrong.
    configure_logging(settings.data_dir, level=settings.log_level)
    app = FastAPI(title="Evertold", version=__version__, lifespan=_lifespan)
```

Remove the now-duplicated `settings = get_settings()` later in the function. Add
`log_level: str = "INFO"` to `Settings` with a `field_validator` that refuses anything not in
`{"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}` — a typo'd level must fail at boot, not
silently disable logging, matching the `instance_timezone` validator's posture.

Also add `data/logs/` coverage to `.gitignore` — `data/` is already ignored, so verify only;
no edit expected.

### Step 6 — Dependency audit in the check task
**Model:** sonnet — small, but the failure mode (an audit that always passes) is worth care.

Add `pip-audit>=2.7` to the `dev` dependency group in `backend/pyproject.toml`.

Add to `justfile`, before `check`:

```just
# Dependency vulnerability audit, both stacks. Advisory-database-backed, so it needs network
# access and its result can change without any code changing — which is the point.
audit:
    cd backend && uv run pip-audit --strict --progress-spinner off
    cd frontend && npm audit --audit-level=high
```

Then extend the check recipe:

```just
# Pre-commit gate
check: lint-api test-api lint-web test-web test-e2e audit
```

`--strict` makes `pip-audit` exit non-zero when it cannot resolve a dependency, so a broken
audit fails loudly instead of reporting a clean bill of health. If `npm audit` reports
unfixable transitive advisories in dev-only tooling, do **not** lower the threshold — record
each one in `docs/ops/SECURITY.md` under "Accepted advisories" with the reason, and use
`--audit-level=high` unchanged.

### Step 7 — Document the security posture
**Model:** haiku — extends the doc created in phase 2 with material already decided above.

Extend `docs/ops/SECURITY.md` (created in phase 2) with:

- **Rate limits** table: route group, limit, window, bucket key (session vs address), setting name.
- **Logging** section: what is redacted, that access-log query strings are dropped wholesale
  and why pattern-matching was rejected, where the two log sinks are (Docker json-file vs
  `data/logs/evertold.log`) and both rotation policies.
- **Accepted advisories** section (may start empty, with the format shown).
- **What is deliberately not done**: no WAF, no fail2ban, no Cloudflare Access on family
  paths, no per-entry encryption at rest (the disk and the restic repo are the boundary).

## Tests

New file `backend/tests/test_logging_redaction.py` and additions to
`backend/tests/test_auth.py`-style rate-limit coverage in a new
`backend/tests/test_ratelimit_sync_search.py`. The autouse `_reset_rate_limiter` fixture in
`backend/tests/conftest.py` already clears buckets between tests.

| Test name | Setup | Expected result |
|---|---|---|
| `test_redacts_token_in_query_string` | `RedactingFilter` on a record whose message is `GET /join?token=abc123def` | Formatted output contains `[redacted]`, does not contain `abc123def` |
| `test_access_log_query_string_is_dropped` | A `uvicorn.access`-named record with `args=(..., ..., "/join?token=abc123def", ...)` | `args[2]` becomes `/join?[redacted]`; the path itself survives |
| `test_access_log_without_query_is_untouched` | Access record with path `/api/health` | `args[2]` unchanged — no stray `?` appended |
| `test_redacts_password_and_authorization_shapes` | Messages containing `password=hunter2xyz` and `"authorization": "Bearer abcdef123"` | Both redacted |
| `test_redaction_never_drops_a_record` | Any matching record | `filter()` returns `True` — a rate-limit warning must still be visible |
| `test_short_values_are_not_over_redacted` | Message `token=ab` (below the 6-char floor) | Left alone; the filter does not mangle unrelated prose |
| `test_entry_body_is_never_logged` | Create an entry via the API with a distinctive body string, with `caplog` at DEBUG | The body string appears in **no** log record — the memories-are-sacred check |
| `test_logging_config_creates_the_log_directory` | `logging_config(tmp_path)` | `tmp_path/"logs"` exists; the file handler's filename points inside it |
| `test_invalid_log_level_is_refused_at_boot` | `EVERTOLD_LOG_LEVEL=verbose` | `Settings()` raises `ValidationError`, mentioning the setting |
| `test_sync_is_rate_limited_per_session` | `EVERTOLD_SYNC_ATTEMPTS_PER_MINUTE=3`; 4 sync calls from one session | 4th returns 429 |
| `test_two_sessions_do_not_share_a_sync_bucket` | Limit 3; exhaust session A, then one call from session B | Session B succeeds — the NAT-sharing guard |
| `test_search_is_rate_limited` | `EVERTOLD_SEARCH_ATTEMPTS_PER_MINUTE=2`; 3 searches | 3rd returns 429 |
| `test_sync_limit_window_resets` | Limit 1, exhaust, advance the injected `now` past one minute | Next call succeeds |
| `test_unauthenticated_caller_falls_back_to_address_bucket` | `session_bucket(request, "sync", session_id=None)` | Key contains `addr:` and the resolved client IP — no bypass by omitting a session |
| `test_outbox_retries_on_429` (Vitest, `frontend/src/lib/sync/`) | Outbox item whose push returns 429 | Item stays queued and is retried; it is **not** dropped or dead-lettered — the unsynced-draft invariant |

## Verification

```bash
cd backend && uv run pytest tests/test_logging_redaction.py tests/test_ratelimit_sync_search.py -x -q
cd backend && uv run pytest -x -q -n auto
cd backend && uv run ruff check src tests && uv run ruff format --check src tests

cd frontend && npm run test:unit -- --run
cd frontend && npm run lint && npm run check

just audit          # both stacks; needs network

# Manual: prove the claim token really is gone from the log.
just dev-api        # in one shell
# in another: issue a claim link from /admin, open the /join?token=... URL, then:
grep -c 'token=' data/logs/evertold.log     # must be 0
grep -c '?\[redacted\]' data/logs/evertold.log   # must be > 0
```
