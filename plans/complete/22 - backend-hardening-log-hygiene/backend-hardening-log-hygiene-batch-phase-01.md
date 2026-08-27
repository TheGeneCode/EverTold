# Plan: Backend Hardening & Log-Hygiene Batch — Phase 1: Log Hygiene, No-Store, Warning Pin

## Phase Context

Phase 1 of 2. Nothing precedes it. This phase lands items 1, 3, 4 and 5 of
`docs/ENGINEERING-IMPROVEMENTS.md` §6: the auth log demotion, the `/api/*`
`Cache-Control: no-store` header, the `sqlite3` datetime-adapter `DeprecationWarning`, and
the `X-Frame-Options` sweep result. No schema changes, no migration. Item 2 (hashing
`person.unsubscribe_token`) is Phase 2.

See `plans/strategy-backend-hardening-log-hygiene-batch.md` for the stack decisions and the
architecture overview; do not restate them here.

Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

`resolve_current_person` writes an `info` line on every signed-out SPA boot, so the auth log
is mostly noise about anonymous visitors — which trains an operator to ignore it. Separately,
authenticated JSON bodies go out with no `Cache-Control` at all, the test suite emits six
copies of a `DeprecationWarning` that becomes a hard break on a future Python bump, and the
`X-Frame-Options` question in the improvement note has never been written down. All four are
small, independent, and belong in one pass.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The two logs to demote | `backend/src/evertold/auth/deps.py::resolve_current_person` (lines 55, 65) |
| API-path normalisation (`//api/x`, `/API/x`) | `backend/src/evertold/main.py::_is_api_path` (line 238) — moved, not reimplemented |
| Header injection point | `backend/src/evertold/middleware/security_headers.py::SecurityHeadersMiddleware.send_wrapper` |
| Existing explicit `no-store` that must not be overwritten | `backend/src/evertold/api/admin.py:540`, asserted by `backend/tests/test_admin_api.py:213` |
| The datetime type to pin bindparams to | `backend/src/evertold/models/base.py::UTCDateTime` |
| The only site emitting the warning | `backend/tests/test_ops_manifest.py::test_reordered_rows_verify_clean` (the `sa.text(...)` INSERT at lines 156-164) |
| Bare-`Starlette` middleware test harness | `backend/tests/test_security_headers.py` (already imports `Starlette`, `Route`, `PlainTextResponse`) |
| Fixtures | `backend/tests/conftest.py::client`, `::spa_client` |
| Header documentation | `docs/ops/SECURITY.md` §"Response headers: who sets what", §"What is deliberately not done" |

## Approach

Three of the four items are one-file edits. The only design choice is where the API-path
test lives: the middleware needs the same `//api/x` / `/API/x` normalisation `main.py`
already has, and `middleware/security_headers.py` cannot import `main.py` (main imports the
middleware), so `_is_api_path` moves to a new neutral module `evertold/http_paths.py` and
both import it. `Cache-Control` is set with `headers.setdefault`, matching every other
header in that middleware, so `api/admin.py`'s explicit value keeps winning. The
`DeprecationWarning` is fixed at its single source — a raw `sa.text()` INSERT binding aware
datetimes straight to the sqlite3 driver — by pinning those two bindparams to `UTCDateTime`,
and then locked shut with a message-scoped `filterwarnings` entry so a future untyped raw
INSERT fails the suite instead of re-introducing it silently. The `X-Frame-Options` sweep
found nothing to remove (the header is absent everywhere), so its deliverable is a written
decision rather than a code change.

## Implementation Steps

**Model profile:** 0 opus · 5 sonnet · 0 haiku — assumes `/implement-plan` runs on Sonnet.
No escalation needed.

### Step 1 — Demote the anonymous-visitor auth logs

**Model:** sonnet — two-line change plus a docstring correction that must stay accurate.

In `backend/src/evertold/auth/deps.py::resolve_current_person`:

- Line 55: `logger.info("Rejected request with no session cookie")` →
  `logger.debug("Rejected request with no session cookie")`
- Line 65: `logger.info("Rejected request with an unknown or revoked session cookie")` →
  `logger.debug("Rejected request with an unknown or revoked session cookie")`

Leave the other three rejection logs alone: `logger.error` for the dangling-person case,
`logger.info` for "Rejected a session for removed person %s", and `logger.info` for
"Rejected an expired session %s". Those are rare and each one is a real event.

Update the function docstring's third sentence, which currently reads "Every rejection is
logged here and rendered identically by `get_current_person`." Replace that sentence with:

```
    Every rejection is logged here and rendered identically by `get_current_person`. The
    two anonymous cases — no cookie at all, and a cookie matching no live session — log at
    `debug`, not `info`: every signed-out SPA boot hits the first one, and an auth log that
    writes a line for each anonymous visit is an auth log nobody reads. The three that
    survive at `info`/`error` each describe a *specific* session that was refused, which is
    worth an operator's attention.
```

### Step 2 — Extract `is_api_path` into a shared module

**Model:** sonnet — a move plus two call-site rewires; `main.py` is the app entry point.

Create `backend/src/evertold/http_paths.py`:

```python
"""Request-path predicates shared by the app and its middleware.

`main.py` owns the SPA catch-all and `middleware/security_headers.py` owns response
headers, and both have to answer the same question: is this path an API route? The
middleware cannot import `main` (main imports the middleware), so the predicate lives
here rather than in either of them.
"""


def is_api_path(requested: str) -> bool:
    """Whether a path is an API route.

    Leading slashes are stripped and the comparison is case-insensitive so `//api/x`
    and `/API/x` cannot slip past the guard — for the catch-all that means getting
    answered with the SPA shell, and for the header middleware it would mean an
    authenticated JSON body going out cacheable.
    """
    normalized = requested.lstrip("/").lower()
    return normalized == "api" or normalized.startswith("api/")
```

Then in `backend/src/evertold/main.py`:

- Delete the `_is_api_path` function (lines 238-245) and its docstring.
- Add `from evertold.http_paths import is_api_path` to the import block alongside the
  existing `from evertold.middleware.body_limit import BodyLimitMiddleware` /
  `from evertold.middleware.security_headers import SecurityHeadersMiddleware` imports
  (ruff's isort rules will place it; do not hand-order).
- Replace every remaining `_is_api_path(` call site with `is_api_path(`. Grep to confirm
  none is missed: `grep -rn "_is_api_path" backend/src backend/tests`.

If `backend/tests/` references `_is_api_path` by name, update those references to
`evertold.http_paths.is_api_path` in the same step.

### Step 3 — `Cache-Control: no-store` on `/api/*`

**Model:** sonnet — a small addition inside a raw-ASGI send wrapper with an ordering constraint.

In `backend/src/evertold/middleware/security_headers.py`:

Add the import `from evertold.http_paths import is_api_path`.

Above `_STATIC_HEADERS`, add:

```python
#: Set on API responses only. An authenticated JSON body must never sit in a shared proxy
#: cache or a browser's back/forward cache — `no-store` is the only directive that forbids
#: writing it to disk at all, and unlike `no-cache` it needs no revalidation round-trip.
#: The SPA shell and its hashed `_app/immutable/` assets are deliberately excluded: those
#: are public, content-addressed, and *should* cache.
_API_CACHE_CONTROL = "no-store"
```

Inside `send_wrapper`, after the `_STATIC_HEADERS` loop and before the CSP block, add:

```python
                if is_api_path(scope["path"]):
                    # setdefault, so a route that set its own value keeps it — see
                    # `api/admin.py`'s claim-link fragment response.
                    headers.setdefault("Cache-Control", _API_CACHE_CONTROL)
```

`scope["path"]` is the raw request path, so a 404, a 401 from
`auth/deps.py::get_current_person`, and a streamed export archive all get the header —
this is a `http.response.start` hook, not a route handler, so there is no route-coverage
gap to worry about.

Also add the `X-Frame-Options` decision as a comment immediately after the closing brace of
`_STATIC_HEADERS`:

```python
# `X-Frame-Options` is deliberately NOT set. `frame-ancestors 'none'` above supersedes it
# in every browser that can run the SvelteKit ES2020 bundle this app ships, so adding it
# would only create a second place to keep in sync. See docs/ops/SECURITY.md.
```

### Step 4 — Kill and pin the datetime-adapter `DeprecationWarning`

**Model:** sonnet — the bindparam types change what is written to disk, so the fix must be
the *correct* type, not merely a silencing one.

The warning has exactly one source, confirmed by a full-suite run: the raw `sa.text()`
INSERT in `backend/tests/test_ops_manifest.py::test_reordered_rows_verify_clean` binds
`e.created_at` / `e.updated_at` (aware UTC `datetime` objects) with no SQLAlchemy type, so
they reach the sqlite3 driver and hit its deprecated default adapter. Nothing in
`backend/src/` binds a datetime that way — `models/base.py::UTCDateTime` converts before the
driver ever sees the value.

In `backend/tests/test_ops_manifest.py`:

- Add `from evertold.models.base import UTCDateTime` to the imports.
- Replace the bare `sa.text(...)` construction inside `test_reordered_rows_verify_clean`
  (lines 156-164) with a typed one. Hoist it to a module-level constant just above the
  test so it is built once:

```python
# Bindparams are typed rather than left to the driver on purpose. An untyped aware
# datetime reaches sqlite3's default adapter -- deprecated since Python 3.12, removed in a
# future one -- and it stores an offset-bearing string, which is *not* the naive-UTC shape
# every ORM write produces. `UTCDateTime` normalises it the same way the ORM does, so this
# raw INSERT lands rows that are byte-identical to the ones it replaced. That is the whole
# point of the test.
_INSERT_ENTRY = sa.text(
    "INSERT INTO entry (id, rev, created_at, updated_at, journal_id, title, body, "
    "status, visibility, occurred_precision) VALUES "
    "(:id, :rev, :created_at, :updated_at, :journal_id, :title, :body, "
    ":status, :visibility, :occurred_precision)"
).bindparams(
    sa.bindparam("created_at", type_=UTCDateTime()),
    sa.bindparam("updated_at", type_=UTCDateTime()),
)
```

and in the loop body: `session.execute(_INSERT_ENTRY, row)`.

Then add the regression pin to `backend/pyproject.toml`, replacing the existing
`[tool.pytest.ini_options]` block:

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
filterwarnings = [
    # sqlite3's default datetime adapter is deprecated as of Python 3.12 and will be
    # removed. Nothing in `src/` can trigger it -- `models/base.py::UTCDateTime` converts
    # before the driver sees a value -- so a reappearance means a raw `sa.text()` INSERT
    # somewhere lost its bindparam types and is now writing a different on-disk format
    # from every ORM write. Fail the suite rather than let that become a break on a future
    # Python bump. Scoped to this one message so unrelated third-party DeprecationWarnings
    # stay warnings.
    "error:The default datetime adapter is deprecated:DeprecationWarning",
]
```

### Step 5 — Tests and documentation

**Model:** sonnet — the middleware cases need the bare-`Starlette` harness, and the doc
rows must match what the code actually sets.

**Tests** — add to `backend/tests/test_security_headers.py`, in a new
`# --- cache control ---` section following the module's existing section-comment style.
Use the module's existing bare-`Starlette` pattern for the two cases that must not go
through the real router (an app whose route sets its own `Cache-Control`, and a path the
real router would 404 before the assertion is meaningful). Test bodies are specified in the
Tests table below.

**Docs** — `docs/ops/SECURITY.md`:

- In the §"Response headers: who sets what" table, add a row:
  `| `Cache-Control: no-store` (on `/api/*` only) | every API response | Backend |`
- In §"What is deliberately not done", add:

```
- **`X-Frame-Options`.** Not set, and that is the decision, not an oversight.
  `frame-ancestors 'none'` in the CSP above supersedes it in every browser capable of
  running the SvelteKit ES2020 bundle this app ships. Setting both would mean two places
  to keep in sync for zero additional coverage. A scanner that flags its absence is
  flagging a browser generation this app never supported.
- **`Cache-Control` on the SPA shell and its assets.** Only `/api/*` gets `no-store`.
  `index.html` and the content-hashed `_app/immutable/` bundles are public and *should*
  cache; `no-store` on them would re-download the whole app on every navigation, which on
  an elder's slow connection is exactly the wrong trade (docs/UX-PRINCIPLES.md).
```

## Tests

Shared fixtures: `backend/tests/conftest.py` (`client`, `spa_client`). No new fixtures.

| Test name | Setup | Expected result |
|---|---|---|
| `test_api_responses_carry_no_store` | `client.get("/api/health")` | `response.headers["Cache-Control"] == "no-store"` |
| `test_unauthenticated_api_error_also_carries_no_store` | `client.get("/api/me")` with no session cookie | status 401 **and** `response.headers["Cache-Control"] == "no-store"` — the header is set on `http.response.start`, so an error body is covered too |
| `test_spa_shell_is_not_marked_no_store` | `spa_client.get("/")` | `"no-store" not in response.headers.get("Cache-Control", "")` |
| `test_spa_asset_is_not_marked_no_store` | `spa_client.get("/_app/immutable/app.js")` | status 200 and `"no-store" not in response.headers.get("Cache-Control", "")` |
| `test_route_supplied_cache_control_is_not_overwritten` | Bare `Starlette` app wrapped in `SecurityHeadersMiddleware`, one `Route("/api/thing", ...)` returning `PlainTextResponse("ok", headers={"Cache-Control": "max-age=60"})` | `Cache-Control` is still `max-age=60` — proves `setdefault`, which is what keeps `api/admin.py:540` and `test_admin_api.py:213` green |
| `test_double_slash_and_uppercase_api_paths_still_get_no_store` | Bare `Starlette` app + middleware, request raw paths `//api/health` and `/API/health` | `Cache-Control` is `no-store` for both — the normalisation in `is_api_path` is load-bearing here, not cosmetic |
| `test_non_api_path_gets_no_cache_control` | Bare `Starlette` app + middleware, `Route("/apiary", ...)` | no `Cache-Control` header — `/apiary` must not match the `api/` prefix |
| `test_reordered_rows_verify_clean` (existing, `test_ops_manifest.py`) | Unchanged assertions; now runs through `_INSERT_ENTRY` | Still `verify(session, built) == []`, and the run emits **no** `DeprecationWarning` — with the new `filterwarnings` pin, a regression is a failure, not a warning |

## Verification

```
cd backend
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest tests/test_security_headers.py tests/test_ops_manifest.py tests/test_admin_api.py tests/test_auth_sessions.py -q
uv run pytest tests -q -n auto
```

The full run must end with **zero warnings** in the summary — that is the observable proof
Step 4 landed. Before this phase it reports `6 warnings`.

Log-demotion smoke check (no assertion in the suite covers log *level* directly):

```
cd backend
uv run python -c "import logging; logging.basicConfig(level=logging.INFO)" && \
  EVERTOLD_DATA_DIR=./data uv run uvicorn evertold.main:create_app --factory --port 8099
```

then `curl -i http://127.0.0.1:8099/api/auth/status` with no cookie: the response is 200,
carries `Cache-Control: no-store`, and the server log stays silent about the missing cookie.
