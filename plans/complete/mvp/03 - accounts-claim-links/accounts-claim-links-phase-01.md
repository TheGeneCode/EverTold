# Plan: Accounts & claim links — Phase 1: Session core, bootstrap & login

## Phase Context

Phase 1 of 5. Phase 2 of the MVP (`plans/complete/data-model-api-core/`) landed the
`person` / `device_session` / `link_token` tables and a **lookup-only** auth dependency that
deliberately never writes.

This phase makes sessions real: argon2 Steward passwords, a `person.password_hash` column,
minting/renewing/revoking device sessions with a sliding expiry window, an in-process rate
limiter, and the `/api/auth/*` bootstrap-and-login surface. Claim links themselves are
phase 2.

Run this first. Stack decisions and the architecture tree live in
`plans/accounts-claim-links/strategy-accounts-claim-links.md` — read it, don't restate it.
Sized for one `/implement-plan` session; if a limit interrupts the run, re-run
`/implement-plan` and it resumes from its checkpoint file.

## Context

A fresh Evertold instance currently has no way to create its first account, and no code path
anywhere creates a `DeviceSession`. Until that exists, every later screen has nothing to
authenticate against. This phase gives the Steward a way in and gives every later phase a
session primitive to build on.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Token hashing (sha256, high-entropy secrets) | `from evertold.auth.tokens import hash_token` |
| Current-person dependency + uniform 401 | `backend/src/evertold/auth/deps.py` |
| Request-scoped DB session | `from evertold.db import get_session` |
| UTC-safe now / id generation | `from evertold.models.base import new_id, utcnow` |
| Person / DeviceSession models | `from evertold.models import DeviceSession, Person` |
| Domain-exception → HTTP mapping | `backend/src/evertold/main.py` `_ERROR_MAP`, `_register_error_handlers` |
| Router registration | `backend/src/evertold/api/__init__.py` |
| Settings pattern (bounded ints, blank-path validator) | `backend/src/evertold/config.py` |
| Test fixtures + session login helper | `backend/tests/conftest.py`, `backend/tests/factories.py` (`login_as`) |

## Approach

Session lifetime is **computed**, not stored: a session is live while
`last_seen_at + window > now`, where `window` is 396 days normally and 30 days for a Steward.
That keeps the sliding rule in one function and needs no `expires_at` column or backfill.
To avoid putting a write on every authenticated request — the exact hazard `deps.py`'s
docstring names — `last_seen_at` is **touched only when it is already older than
`session_touch_interval_minutes`** (default 60), and the refreshed `Set-Cookie` rides along
with that same touch. The cookie is `HttpOnly; SameSite=Lax; Secure; Path=/`, which is the
whole CSRF story for v1.

Rejected: a `slowapi` dependency for rate limiting (single container, no Redis — a ~30-line
fixed-window dict is honest and testable) and storing `expires_at` (duplicates
`last_seen_at + window`).

## Implementation Steps

### Step 1 — Dependencies and settings
**Model:** opus — dependency choice plus bounded-setting reasoning that a typo turns into a security regression.

**`backend/pyproject.toml`** — add to `[project].dependencies`:
```toml
"argon2-cffi>=25.1",
```
Then run `cd backend && uv sync` so `uv.lock` updates.

**`backend/src/evertold/config.py`** — add to `Settings`, after `dev_session_token`:

```python
    # Session lifetime is computed as last_seen_at + this window; there is no expires_at
    # column. 396 days ~= 13 months (ARCHITECTURE.md §Auth flows). Bounded like
    # purge_retention_days: 0 would expire every session the instant it was created.
    session_ttl_days: int = Field(default=396, ge=1, le=3650)
    # A Steward can always re-enter a password, so their session window is far shorter
    # than an elder's. Elder devices must never see a login screen (UX-PRINCIPLES §15).
    steward_session_ttl_days: int = Field(default=30, ge=1, le=3650)
    # last_seen_at is only rewritten once it is older than this, so renewal costs at most
    # one write per device per interval instead of one per authenticated request.
    session_touch_interval_minutes: int = Field(default=60, ge=1, le=10_080)
    link_token_ttl_days: int = Field(default=14, ge=1, le=365)
    # Off only for plain-http local development; the container always serves via the
    # Cloudflare Tunnel over https.
    cookie_secure: bool = True
    # Absolute origin used to build claim URLs the Steward copies or renders as a QR.
    public_base_url: str = "http://localhost:8000"
    login_attempts_per_hour: int = Field(default=10, ge=1, le=1000)
    claim_attempts_per_hour: int = Field(default=10, ge=1, le=1000)
```

`Field` is already imported. Add a `session_window` helper as a `Settings` method:

```python
    def session_window(self, *, is_steward: bool) -> timedelta:
        days = self.steward_session_ttl_days if is_steward else self.session_ttl_days
        return timedelta(days=days)
```
with `from datetime import timedelta` at the top.

**`.env.example`** — document each new key with the comment on the **line above** the key
(never inline — dotenv parsers swallow ` # ...` into the value):

```
# Absolute public origin, used to build claim links and their QR codes.
EVERTOLD_PUBLIC_BASE_URL=https://evertold.example.com
# Set to 0 only for plain-http local development.
EVERTOLD_COOKIE_SECURE=1
# ~13 months. Elder devices must never be asked to sign in again.
EVERTOLD_SESSION_TTL_DAYS=396
EVERTOLD_STEWARD_SESSION_TTL_DAYS=30
EVERTOLD_SESSION_TOUCH_INTERVAL_MINUTES=60
EVERTOLD_LINK_TOKEN_TTL_DAYS=14
EVERTOLD_LOGIN_ATTEMPTS_PER_HOUR=10
EVERTOLD_CLAIM_ATTEMPTS_PER_HOUR=10
```

### Step 2 — Migration: `person.password_hash`
**Model:** opus — migration reversibility is a standing safety invariant.

**`backend/src/evertold/models/people.py`** — add to `Person`, after `email_verified_at`:

```python
    # Argon2 hash. Only a Steward has one: everyone else authenticates by claim link and
    # never has a password (ARCHITECTURE.md §Auth flows).
    password_hash: Mapped[str | None] = mapped_column(String)
```

Create the migration with `just revision "add person.password_hash"`, then fill it in:

```python
def upgrade() -> None:
    op.add_column("person", sa.Column("password_hash", sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("person") as batch:
        batch.drop_column("password_hash")
```

`batch_alter_table` is required for the drop: SQLite cannot `ALTER TABLE DROP COLUMN` on
older engines and the batch strategy recreates the table. `downgrade()` must stay real —
reversibility is the standing invariant until phase 12's pre-migration backup lands.

`test_migration_matches_metadata` in `backend/tests/test_migrations.py` is the gate that this
matches the model; it will fail if the column types drift.

### Step 3 — `backend/src/evertold/auth/passwords.py` (new)
**Model:** sonnet — small, fully specified new file with a direct test backstop.

```python
"""Argon2 password hashing — Steward passwords only.

Deliberately NOT `hash_token()` (sha256): a human-chosen password needs a slow KDF to make
dictionary attack expensive. The inverse is also true — do not route high-entropy session
or link tokens through here; see `auth/tokens.py`.
"""

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

# argon2-cffi's defaults track the RFC 9106 low-memory profile and are appropriate for a
# single-family NAS deployment. Kept in one place so a future tuning pass has one dial.
_hasher = PasswordHasher()

MIN_PASSWORD_LENGTH = 12

# A real hash to verify against when the account has no password, so the absent-account and
# wrong-password paths cost the same time and reveal nothing by how fast they answer.
_DUMMY_HASH = _hasher.hash("evertold-timing-equalizer")


def hash_password(raw: str) -> str:
    return _hasher.hash(raw)


def verify_password(stored_hash: str | None, raw: str) -> bool:
    """Whether `raw` matches `stored_hash`. False for a person with no password at all.

    Every non-Steward has `password_hash IS NULL` and must never authenticate here; that
    branch still burns a full argon2 verification so login timing stays flat.
    """
    candidate = stored_hash if stored_hash is not None else _DUMMY_HASH
    try:
        matched = _hasher.verify(candidate, raw)
    except (VerifyMismatchError, InvalidHashError):
        return False
    return matched and stored_hash is not None


def needs_rehash(stored_hash: str) -> bool:
    """Whether the hash was made with weaker parameters than the current policy."""
    return _hasher.check_needs_rehash(stored_hash)
```

### Step 4 — `backend/src/evertold/auth/sessions.py` (new)
**Model:** opus — owns the sliding-expiry invariant and the cookie security flags.

Exports:

```python
SESSION_TOKEN_BYTES = 32  # 256 bits from secrets.token_urlsafe

def new_session_token() -> str
    """secrets.token_urlsafe(SESSION_TOKEN_BYTES) — the only place a raw token is born."""

def create_device_session(
    session: Session, person: Person, *, label: str
) -> tuple[DeviceSession, str]
    """Mint a session row and return it with its RAW token. The raw token is returned, never
    stored and never logged; only `hash_token(raw)` reaches the database."""

def session_expires_at(device_session: DeviceSession, *, is_steward: bool) -> datetime
    """last_seen_at + get_settings().session_window(is_steward=is_steward)."""

def is_expired(device_session: DeviceSession, *, is_steward: bool) -> bool

def should_touch(device_session: DeviceSession) -> bool
    """True when last_seen_at is older than session_touch_interval_minutes."""

def touch_session(session: Session, device_session: DeviceSession) -> None
    """Set last_seen_at = utcnow() and commit. Callers gate on should_touch()."""

def revoke_session(session: Session, device_session: DeviceSession) -> None
    """Set revoked_at = utcnow() if not already revoked, and commit. Idempotent."""

def set_session_cookie(response: Response, raw_token: str, *, is_steward: bool) -> None
    """HttpOnly; SameSite=Lax; Secure (from settings); Path=/; Max-Age = window seconds."""

def clear_session_cookie(response: Response) -> None
    """delete_cookie with the same name/path so the browser actually drops it."""
```

Rules the implementation must honour:

- `label` comes from the caller; the router derives it from the `User-Agent` header via a
  small `device_label(user_agent: str | None) -> str` helper in this module that returns
  e.g. `"iPhone"`, `"Android phone"`, `"iPad"`, `"Mac"`, `"Windows PC"`, or `"This device"`
  as the fallback. Keep it a plain substring check — a UA-parsing dependency is not worth it.
- Never log `raw_token`, and never interpolate it into an exception message. Log
  `device_session.id` instead.
- `set_session_cookie` must pass `max_age=int(window.total_seconds())` and
  `samesite="lax"`, `httponly=True`, `secure=get_settings().cookie_secure`, `path="/"`.
- All datetimes use `utcnow()` from `models.base`; a naive `datetime.now()` raises at flush.

### Step 5 — `backend/src/evertold/auth/ratelimit.py` (new)
**Model:** sonnet — self-contained, fully specified, covered by named tests.

An in-process fixed-window counter. Counters live in a module-level dict guarded by a
`threading.Lock`; they reset on restart, which is documented and accepted.

```python
@dataclass(frozen=True)
class RateLimit:
    max_attempts: int
    window: timedelta

class RateLimiter:
    def __init__(self) -> None: ...
    def check(self, bucket: str, limit: RateLimit, *, now: datetime | None = None) -> bool:
        """Record an attempt and return False when the bucket is over its limit.

        Fixed window: the first attempt in a bucket starts the window; when the window has
        elapsed the count resets. Injecting `now` is what makes this testable without sleeps.
        """
    def reset(self) -> None:
        """Clear every bucket. Test-only — conftest calls it between tests."""

limiter = RateLimiter()

def client_bucket(request: Request, prefix: str) -> str:
    """`f"{prefix}:{request.client.host}"`, falling back to `"unknown"` when the client
    address is absent (it is None under some ASGI transports)."""
```

Callers raise `HTTPException(429, "Too many attempts. Please wait a few minutes and try
again.")` — kind, plain-language copy per UX-PRINCIPLES §14.

Prune expired buckets inside `check()` when the dict exceeds ~10_000 entries, so a hostile
client cannot grow it without bound.

### Step 6 — Rework `backend/src/evertold/auth/deps.py`
**Model:** opus — modifies a security boundary and flips behaviour a phase-2 test pins.

Changes to `get_current_person`:

1. Keep the cookie read and the uniform `_NOT_SIGNED_IN` 401 exactly as they are — every
   failure mode stays indistinguishable (`docs/plan-notes.md`).
2. After loading `person`, reject an **expired** session with the same uniform 401:
   ```python
   if is_expired(device_session, is_steward=person.is_steward):
       logger.info("Rejected an expired session %s", device_session.id)
       raise HTTPException(status_code=401, detail=_NOT_SIGNED_IN)
   ```
3. Then apply the throttled touch:
   ```python
   if should_touch(device_session):
       touch_session(db, device_session)
       response.set_cookie(...)  # via set_session_cookie(response, raw, is_steward=...)
   ```
   Take `response: Response` as a parameter (FastAPI injects it) so the refreshed cookie
   rides the outgoing response. `raw` is the cookie value already in hand — no new token is
   minted on renewal; the session token itself is stable for the life of the session.
4. Update the module docstring: renewal now lives here, and the phase-2 sentence saying it
   does not belong here must go.

Add below `CurrentPersonDep`:

```python
def get_current_steward(current: CurrentPersonDep) -> CurrentPerson:
    """Steward-only routes. A non-Steward gets 403 — being signed in is already established,
    so there is nothing to hide by pretending the route does not exist."""
    if not current.is_steward:
        raise HTTPException(status_code=403, detail="Only the family's helper can do that.")
    return current


StewardDep = Annotated[CurrentPerson, Depends(get_current_steward)]
```

**`backend/tests/test_auth.py`** currently pins that `last_seen_at` is *not* written. Replace
that test with the two named in the Tests table below; this phase owns the change and the
phase-2 note in `docs/plan-notes.md` predicted it.

### Step 7 — `backend/src/evertold/api/auth.py` (new) + schemas + registration
**Model:** opus — the bootstrap race and the login enumeration surface are both here.

**`backend/src/evertold/api/schemas.py`** — append:

```python
class AuthStatusOut(BaseModel):
    """What the SPA needs before it can decide which screen to show."""
    setup_complete: bool
    signed_in: bool


class BootstrapIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=1024)
    email: EmailStr | None = None


class LoginIn(BaseModel):
    display_name: str
    password: str


class PersonOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    display_name: str
    is_steward: bool
    email: str | None
```

`EmailStr` needs `email-validator`; if adding a dependency is unwelcome, type `email` as
`str | None` with a `field_validator` that requires an `@`. Prefer the plain-`str` route —
email is optional and never required anywhere in v1.

**`backend/src/evertold/api/auth.py`** — `router = APIRouter(prefix="/auth", tags=["auth"])`:

| Route | Behaviour |
|---|---|
| `GET /status` | No auth. `setup_complete` = a Steward row exists; `signed_in` = the cookie resolves to a live session. Must never 401 — the SPA calls it before it knows anything. |
| `POST /bootstrap` | No auth. 409 `"Evertold is already set up."` if any Steward exists. Otherwise create `Person(display_name, is_steward=True, password_hash=hash_password(...), email=...)`, mint a session, set the cookie, return `PersonOut`. Rate-limited on the login bucket. |
| `POST /login` | No auth. Rate-limit first (`client_bucket(request, "login")`, `login_attempts_per_hour`) → 429 when over. Look up the Steward by `display_name` **and** `is_steward == True`; call `verify_password` unconditionally (the dummy-hash path in Step 3 keeps timing flat when no such person exists). On success: `needs_rehash` → re-hash and store; mint a session; set the cookie; return `PersonOut`. On failure: 401 `"That name and password don't match."` — one message for both cases. |
| `POST /logout` | `CurrentPersonDep`. `revoke_session` + `clear_session_cookie`. 204. |
| `GET /me` | `CurrentPersonDep`. Returns `PersonOut`. |

The bootstrap 409 check and the insert must happen in the **same transaction** so two
simultaneous setup requests cannot both create a Steward; do the existence check with
`SELECT ... ` inside the request's session and rely on the commit ordering, and add a
follow-up guard that re-checks the count after flush and rolls back if it is >1.

**`backend/src/evertold/api/__init__.py`** — `from evertold.api.auth import router as auth_router`
and `api_router.include_router(auth_router)`.

**`backend/tests/factories.py`** — extend `login_as()` to accept the new world: it should keep
its current behaviour but also set `last_seen_at=utcnow()` explicitly so a freshly built test
session is never accidentally expired. Add `make_steward(session, *, name="Sam",
password="correct-horse-battery")` that creates a Steward with a real argon2 hash.

**`backend/tests/conftest.py`** — add an autouse fixture that calls
`evertold.auth.ratelimit.limiter.reset()` before each test, so one test's attempts cannot
exhaust another's budget.

## Tests

New file `backend/tests/test_auth_sessions.py` plus edits to `backend/tests/test_auth.py`.
Fixtures come from `backend/tests/conftest.py` (`client`, `app_db`, `db_session`); graph
builders from `backend/tests/factories.py`.

| Test name | Setup | Expected result |
|---|---|---|
| `test_bootstrap_creates_steward_and_signs_in` | Fresh `client`, no people | 200; `is_steward` true; a session cookie is set; `GET /api/auth/me` then succeeds |
| `test_bootstrap_is_refused_once_a_steward_exists` | Bootstrap once, then again | Second call is 409 and creates no second Person |
| `test_bootstrap_rejects_a_short_password` | `password="short"` | 422; no Person row created |
| `test_login_succeeds_for_the_steward` | `make_steward`, then POST `/api/auth/login` | 200 + cookie; a new `DeviceSession` row exists |
| `test_login_rejects_a_wrong_password_uniformly` | Correct name, wrong password | 401, detail identical to the unknown-name case |
| `test_login_rejects_an_unknown_name_with_the_same_message` | Name that does not exist | 401 with byte-identical detail to the previous test |
| `test_login_refuses_a_non_steward_person` | `make_person(steward=False)` given a password hash by hand | 401 — a Journaler can never password-login |
| `test_login_is_rate_limited` | `login_attempts_per_hour + 1` bad attempts | Final attempt is 429, not 401 |
| `test_password_hash_is_argon2_not_the_raw_password` | Bootstrap, then read `person.password_hash` | Starts with `$argon2`; does not contain the password |
| `test_session_token_is_stored_hashed_only` | Bootstrap, read the cookie value, query `device_session` | No row's `token_hash` equals the raw cookie; exactly one equals `hash_token(raw)` |
| `test_expired_session_is_rejected` | `login_as`, then set `last_seen_at` to `utcnow() - 400 days` | Authenticated request → 401 `"Not signed in"` |
| `test_steward_session_expires_on_the_shorter_window` | Steward session with `last_seen_at = utcnow() - 31 days` | 401, while a non-Steward at the same age still succeeds |
| `test_session_is_touched_after_the_interval` | `last_seen_at` set 2 hours back, then one authenticated request | `last_seen_at` advanced; response carries a refreshed `Set-Cookie` |
| `test_session_is_not_touched_within_the_interval` | Fresh `last_seen_at`, then a request | `last_seen_at` unchanged; **no** `Set-Cookie` on the response (replaces the phase-2 test) |
| `test_revoked_session_is_rejected` | `revoke_session`, then an authenticated request | 401 `"Not signed in"` |
| `test_logout_revokes_and_clears_the_cookie` | Sign in, `POST /api/auth/logout` | 204; `revoked_at` set; the cookie is cleared; the next request 401s |
| `test_status_reports_setup_state_without_auth` | Fresh instance | `setup_complete` false, `signed_in` false, HTTP 200 (never 401) |
| `test_steward_dep_rejects_a_non_steward` | A Journaler hitting a `StewardDep` route (use a throwaway route or `/api/admin/...` once phase 2 lands — for now, call `get_current_steward` directly) | `HTTPException` 403 |
| `test_session_cookie_flags` | Any successful login | `Set-Cookie` contains `HttpOnly`, `SameSite=Lax`, `Secure`, `Path=/`, and a `Max-Age` matching the window |
| `test_rate_limiter_window_resets` | `RateLimiter` with an injected `now`, exhaust, advance past the window | `check()` returns True again |

## Verification

```
cd backend && uv run pytest -x -q
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
```

or via the repo entry point:

```
just test-api
just lint-api
```

Manual smoke (confirms the migration and the real cookie flags outside TestClient):

```
rm -rf backend/data
just migrate
just dev-api
# then, in another shell:
curl -i -s localhost:8000/api/auth/status
curl -i -s -X POST localhost:8000/api/auth/bootstrap \
  -H 'content-type: application/json' \
  -d '{"display_name":"Sam","password":"correct-horse-battery"}'
```

Confirm the second response carries `Set-Cookie: evertold_session=...; HttpOnly; SameSite=lax`
and that the token value appears **nowhere** in the uvicorn log output.

Also confirm the migration is reversible:

```
cd backend && uv run alembic downgrade -1 && uv run alembic upgrade head
```
