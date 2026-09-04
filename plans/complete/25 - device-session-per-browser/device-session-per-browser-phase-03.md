# Plan: Layer A part 2 — the device cookie and row reuse

## Phase Context

Phase 3 of 4. Phase 1 folded signed-out devices behind a disclosure. Phase 2 added
`device_session.device_key_hash` and `device_session.revoked_reason`, and made every
`revoke_session` call site say why it revoked. This phase is the actual fix: a persistent
device-key cookie, and a sign-in that **reuses** the row this browser left behind instead of
minting a new one.

After this phase, `BACKLOG.md` item 8's reported symptom is gone. Phase 4 proves it end to
end in a real browser and writes it down.

Run after `device-session-per-browser-phase-02.md` is complete and green — the two columns
must exist and be populated by the revoke paths before anything reads them. See
`plans/device-session-per-browser/strategy-device-session-per-browser.md` for the whole
picture. Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan` —
it resumes from its checkpoint.

## Context

A `device_session` row records one sign-in, not one device: `api/auth.py::_sign_in` always
mints a fresh row, and `logout` only stamps `revoked_at`. A Steward signing out and back in
therefore grows the device list by one every time, forever. The fix is to give each browser a
long-lived random **device key** in its own cookie, keep only its SHA-256 in the row, and have
a successful sign-in hand that browser back the row it already owns.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The module this phase mostly edits | `backend/src/evertold/auth/sessions.py` (whole file, ~145 lines) |
| Token hashing | `backend/src/evertold/auth/tokens.py::hash_token` |
| Cookie-flag shape to mirror exactly | `backend/src/evertold/auth/sessions.py::set_session_cookie` (HttpOnly, SameSite=Lax, `settings.cookie_secure`, `path="/"`) |
| Columns added in Phase 2 | `DeviceSession.device_key_hash`, `DeviceSession.revoked_reason`, `RevokeReason` — `backend/src/evertold/models/people.py` |
| Settings object and its `Field(...)` bounds idiom | `backend/src/evertold/config.py:20-55` |
| The three `_sign_in` callers | `backend/src/evertold/api/auth.py` — `bootstrap` (~L113), `login` (~L154), `reset_password` (~L276) |
| The same-browser replacement precedent this phase generalises | `backend/src/evertold/api/auth.py:423-440` (`claim`) |
| Auth resolution that must stay ignorant of the device key | `backend/src/evertold/auth/deps.py:62-91` (`resolve_current_person`) |
| Session-route test file, with its `_session_cookie` header helper | `backend/tests/test_auth_sessions.py:39-50` |
| Seeders calling `create_device_session` (must keep working unchanged) | `backend/src/evertold/demo_seed/people.py:148-149`, `backend/src/evertold/dev_seed.py` |

## Approach

`adopt_or_create_session` becomes the single entry point every sign-in path uses. It hashes
the browser's device key, looks for a row belonging to **this person** under **this key** that
is either live or was revoked by something the person themself did, and rotates that row in
place — new `token_hash`, `revoked_at`/`revoked_reason` cleared, `last_seen_at` moved — keeping
`label` so a Steward's rename survives. Failing that, it mints a fresh row carrying the key.
Because the row's `id` never changes, the `sync_op.device_session_id` FK and the per-device
rate-limit buckets survive a sign-out untouched.

Two boundaries are load-bearing and must not blur. First, **the device key is not a
credential**: `resolve_current_person` never reads it, so a stolen device cookie authenticates
nothing — it only names which row a login that already proved the password should reuse.
Second, **a Steward's deliberate revoke is never resurrected** (`RevokeReason.steward` and
`person_removed` are absent from the adoptable set), because the Steward's device list has to
keep saying what the Steward actually did.

The password-reset sweep and this reuse rule interact by design rather than by accident:
`reset_password` revokes every session as `password_reset`, which *is* adoptable, so the
browser performing the reset immediately re-adopts its own row while every other device stays
revoked. That is one row for the Steward, and a real lockout for everyone else — exactly the
intent of the sweep.

Rejected: minting a fresh row and soft-linking it to its predecessor (leaves the list growing,
which is the whole complaint); fingerprinting the user agent (unstable, and it cannot tell two
identical iPhones apart, which is what BACKLOG item 11 exists for).

## Implementation Steps

**Model profile:** 2 opus · 3 sonnet · 0 haiku

### Step 1 — Cookie settings

**Model:** sonnet — additive config with a named idiom directly above it.

`C:\Users\localuser\dev\evertold\backend\src\evertold\config.py`, immediately after
`session_cookie_name` (line 27):

```python
    # The browser's persistent device key lives here, in its own cookie, so that signing out
    # (which clears only the session cookie) still leaves the browser recognisable when it
    # signs back in — `BACKLOG.md` item 8. Deliberately NOT cleared by logout.
    device_cookie_name: str = "evertold_device"
```

and, next to the other TTLs (after `session_touch_interval_minutes`, line 46):

```python
    # How long a browser stays recognisable as itself. Refreshed on every sign-in, so an
    # actively used browser never ages out; two years is simply how long an idle one keeps
    # its row. Bounded like the session TTLs: 0 would forget every browser instantly.
    device_key_ttl_days: int = Field(default=730, ge=1, le=3650)
```

`C:\Users\localuser\dev\evertold\.env.example`: add after the
`EVERTOLD_SESSION_TOUCH_INTERVAL_MINUTES` block (line 52). Comment on the line **above** the
key — dotenv parsers take everything after `=` as the value:

```
# How long a browser keeps the cookie that lets a sign-in reuse its existing device row
# instead of adding a new one. Refreshed on every sign-in; not a credential on its own.
EVERTOLD_DEVICE_KEY_TTL_DAYS=730
```

`device_cookie_name` gets no `.env.example` entry, matching `session_cookie_name`, which is a
settings default nobody overrides per-deployment.

### Step 2 — Device-key primitives and `adopt_or_create_session`

**Model:** opus — this is the security boundary and the reuse rule; a wrong predicate here either resurrects a device a Steward killed or leaks one person's row to another. Self-contained below.

File: `C:\Users\localuser\dev\evertold\backend\src\evertold\auth\sessions.py`. It currently
imports `logging`, `secrets`, `datetime`/`timedelta`, `fastapi.Response`,
`sqlalchemy.orm.Session`, `evertold.auth.tokens.hash_token`, `evertold.config.get_settings`,
`evertold.models.{DeviceSession, Person}`, `evertold.models.base.utcnow`. Add
`import sqlalchemy as sa` and `RevokeReason` to the `evertold.models` import.

Extend the module docstring's second paragraph to name the second cookie: a raw session token
and a raw device key both exist only in this module's return values and in cookies; only their
hashes are stored, and neither is ever logged.

**(a)** Beside `SESSION_TOKEN_BYTES` (line 26):

```python
DEVICE_KEY_BYTES = 32  # 256 bits, same as the session token

# Which revoked rows a returning browser may take back. Everything here is something the
# PERSON did; `RevokeReason.steward` and `RevokeReason.person_removed` are the Steward's
# deliberate acts and are deliberately absent — a device the Steward signed out must not come
# back to life just because somebody knew the password (user decision, 2026-09-04;
# `BACKLOG.md` item 8).
ADOPTABLE_REASONS: frozenset[RevokeReason] = frozenset(
    {RevokeReason.signed_out, RevokeReason.password_reset, RevokeReason.claim_replaced}
)
```

**(b)** Beside `new_session_token` (line 44):

```python
def new_device_key() -> str:
    """The only place a raw device key is born. Never logged, stored only as its hash."""
    return secrets.token_urlsafe(DEVICE_KEY_BYTES)
```

**(c)** `create_device_session` (line 59) keeps its job as the minting primitive and gains one
optional keyword, so the seeders (`demo_seed/people.py:148-149`, `dev_seed.py`) keep calling it
unchanged:

```python
def create_device_session(
    session: Session, person: Person, *, label: str, device_key_hash: str | None = None
) -> tuple[DeviceSession, str]:
```

with `device_key_hash=device_key_hash` added to the `DeviceSession(...)` constructor. Its
docstring gains: seeded and test-made sessions pass no key and are simply never adopted.

**(d)** After `create_device_session`, the lookup and the entry point:

```python
def _adoptable_session(
    session: Session, *, person_id: str, key_hash: str
) -> DeviceSession | None:
    """This browser's row for this person, if it may be handed back.

    Both conditions matter. `person_id` is the shared-tablet rule: two people signing in on
    one family iPad each own a row under the same device key, and neither may ever be handed
    the other's — the same rule `api/auth.py::claim` already applies to its session cookie.
    The reason filter is the Steward rule: see `ADOPTABLE_REASONS`.

    Newest first, because a Steward revoke leaves its row in place and a later sign-in mints a
    successor beside it under the same key; the successor is the one that must be found.
    """
    return (
        session.execute(
            sa.select(DeviceSession)
            .where(
                DeviceSession.person_id == person_id,
                DeviceSession.device_key_hash == key_hash,
                sa.or_(
                    DeviceSession.revoked_at.is_(None),
                    DeviceSession.revoked_reason.in_(tuple(ADOPTABLE_REASONS)),
                ),
            )
            .order_by(DeviceSession.created_at.desc())
            .limit(1)
        )
        .scalars()
        .first()
    )


def adopt_or_create_session(
    session: Session, person: Person, *, label: str, device_key: str | None
) -> tuple[DeviceSession, str, str]:
    """This browser's session for `person`: its row, a RAW session token, a RAW device key.

    The fix for `BACKLOG.md` item 8. A `device_session` row used to record one *sign-in*, so
    a Steward signing out and back in grew the list by one every time and nothing could ever
    remove the dead row (`sync_op.device_session_id` is a non-null FK). Now one browser owns
    one row and signs back into it.

    Reuse rotates the row **in place**: a fresh `token_hash`, `revoked_at` and
    `revoked_reason` cleared, `last_seen_at` moved to now. Three things it deliberately does
    NOT touch:

    * `label` — a Steward's rename (`BACKLOG.md` item 11) must survive a sign-out cycle, and
      re-deriving it from the user agent would silently undo one.
    * `id` — `sync_op.device_session_id` points at it, and the sync/search rate-limit buckets
      are keyed on it. A stable id is what makes reuse cheaper than replacement.
    * `created_at` — it means when this browser first appeared, which is still true.

    `device_key` is whatever the browser's cookie carried, or None (first ever visit, cleared
    cookies, a private window, a client that refuses cookies). None simply means no row can be
    matched: a fresh key is minted and a fresh row created. The returned raw key is always the
    one to write back, so the cookie's expiry rolls forward on every sign-in.

    **This is not an authentication path.** A device key alone proves nothing and
    `auth/deps.py::resolve_current_person` never reads it; every caller of this function has
    already verified a password or redeemed a single-use link. Nothing here may ever be
    changed into a way of getting a session without one.
    """
    raw_device_key = device_key or new_device_key()
    key_hash = hash_token(raw_device_key)

    existing = (
        _adoptable_session(session, person_id=person.id, key_hash=key_hash)
        if device_key
        else None
    )
    if existing is not None:
        raw_token = new_session_token()
        existing.token_hash = hash_token(raw_token)
        existing.revoked_at = None
        existing.revoked_reason = None
        existing.last_seen_at = utcnow()
        session.commit()
        logger.info("Reused device session %s for person %s", existing.id, person.id)
        return existing, raw_token, raw_device_key

    device_session, raw_token = create_device_session(
        session, person, label=label, device_key_hash=key_hash
    )
    return device_session, raw_token, raw_device_key
```

**(e)** Beside `set_session_cookie` (line 115):

```python
def set_device_cookie(response: Response, raw_device_key: str) -> None:
    """Write (or refresh) the persistent device-key cookie.

    Same flags as the session cookie — HttpOnly keeps it away from scripts, `SameSite=Lax`
    withholds it on cross-site POSTs, `Secure` is only ever off for plain-http local dev — and
    a far longer `max-age`, refreshed on every sign-in.

    There is deliberately no `clear_device_cookie`, and `logout` deliberately does not clear
    this one: the cookie outliving the session is the entire mechanism by which a returning
    browser is recognised. A "sign out and forget this device" affordance was considered and
    dropped for v1 (user decision, 2026-09-04).
    """
    settings = get_settings()
    response.set_cookie(
        settings.device_cookie_name,
        raw_device_key,
        max_age=int(timedelta(days=settings.device_key_ttl_days).total_seconds()),
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )
```

Leave `clear_session_cookie`, `session_window`, `session_expires_at`, `is_expired`,
`should_touch`, `touch_session`, `device_label` and Phase 2's `revoke_session` exactly as they
are.

### Step 3 — `_sign_in` uses the browser's key

**Model:** sonnet — a signature change plus three call sites, fully specified.

`C:\Users\localuser\dev\evertold\backend\src\evertold\api\auth.py`, replacing `_sign_in`
(lines 91-96):

```python
def _sign_in(db: Session, request: Request, response: Response, person: Person) -> PersonOut:
    """Sign `person` in on the browser behind `request`, and put both cookies on `response`.

    Reuses this browser's existing row where there is one — see
    `auth/sessions.py::adopt_or_create_session`. The device cookie is re-set on every sign-in
    so its two-year window rolls forward for a browser in regular use.
    """
    _, raw_token, raw_device_key = adopt_or_create_session(
        db,
        person,
        label=device_label(request.headers.get("user-agent")),
        device_key=request.cookies.get(get_settings().device_cookie_name),
    )
    set_session_cookie(response, raw_token, is_steward=person.is_steward)
    set_device_cookie(response, raw_device_key)
    return PersonOut.model_validate(person)
```

Update the import from `evertold.auth.sessions` (line 36 area) to bring in
`adopt_or_create_session` and `set_device_cookie`; drop `create_device_session` from it only
if the claim route in Step 4 no longer uses it either. `get_settings` is already imported in
this module.

Update all three callers to the new signature and stop passing `user_agent` (it is derived
inside now):

- `bootstrap` (~L113): `return _sign_in(db, request, response, person)`
- `login` (~L154, at the end after the argon2 re-hash block, currently line ~302):
  `return _sign_in(db, request, response, person)`
- `reset_password` (~L276, currently line ~322): `return _sign_in(db, request, response, person)`

All three already take `request` for rate limiting or the user-agent header, so no route
signature changes. Confirm with `grep -n "_sign_in(" backend/src/evertold/api/auth.py` that
exactly these three call it.

Leave the reset sweep at lines ~315-319 exactly where it is, revoking every session as
`RevokeReason.password_reset` **before** `_sign_in` runs. That ordering is what makes the
resetting browser re-adopt its own row (one row for the Steward) while every other device
stays locked out — add a sentence saying so to the comment already sitting above that loop.

### Step 4 — The claim route joins the same mechanism

**Model:** opus — a subtle guard: the session cookie and the device key can name *different* rows, and revoking the row that was just adopted would sign the elder straight back out. Everything needed is below.

File: `C:\Users\localuser\dev\evertold\backend\src\evertold\api\auth.py`, the `claim` route, at the
block currently spanning lines ~415-440 — the comment beginning "The browser redeeming this
link may already be signed in", the `resolve_current_person` / `returning` / `revoke_session`
lines, and the `create_device_session` + `set_session_cookie` pair that follows.

Context you need and must not break:

- `claim` redeems a single-use `LinkPurpose.claim` or `LinkPurpose.invite` token. It is an
  authenticated-by-link path, so calling `adopt_or_create_session` from it is legitimate.
- `resolve_current_person(request, db)` **must** be called before any cookie is set, because
  afterwards the cookie no longer names the row being replaced. Keep that ordering.
- The existing shared-tablet rule stands: a *different* person's session on this browser is
  left alone, because the SPA handles the handover by wiping the mirror
  (`sync/session.ts::adoptIdentity`) and signing somebody else out is not this route's call.
- Phase 2 already changed the `revoke_session` call here to pass
  `reason=RevokeReason.claim_replaced`.

Replace that block with:

```python
    # The browser redeeming this link may already be signed in — a Viewer given a journal of
    # their own is the case this exists for (`FUTURE-IDEAS.md` item 1). Resolved BEFORE any
    # cookie is written: afterwards the cookie no longer names the row being replaced.
    #
    # Same person only. A different person's session on this browser is the shared-tablet
    # case: the SPA already handles the handover by wiping the mirror
    # (`sync/session.ts::adoptIdentity`), and signing somebody else out from inside a claim is
    # not this route's decision to make.
    existing = resolve_current_person(request, db)
    returning = existing is not None and existing.person.id == person.id

    _session, raw_token, raw_device_key = adopt_or_create_session(
        db,
        person,
        label=device_label(request.headers.get("user-agent")),
        device_key=request.cookies.get(get_settings().device_cookie_name),
    )

    # Adoption usually IS the replacement — same browser, same person, same row, rotated in
    # place. The guard is for the case where the two identifiers disagree: a browser that
    # signed in before device keys existed, or one whose keyed row a Steward revoked (and so
    # could not be adopted). Its old row is about to become unreachable when the cookie below
    # is overwritten, and elder sessions never expire, so leaving it live would grow the
    # Steward's device list a phantom — the thing `BACKLOG.md` item 8 is about.
    #
    # `_session.id` is the load-bearing half of the condition: without it, a claim on a
    # browser whose row was just adopted would revoke the very row it is about to hand back,
    # and the elder would land on `/needs-link` holding a dead cookie.
    if returning and existing is not None and existing.session.id != _session.id:
        logger.info(
            "Claim replaced device session %s for person %s", existing.session.id, person.id
        )
        revoke_session(db, existing.session, reason=RevokeReason.claim_replaced)

    set_session_cookie(response, raw_token, is_steward=person.is_steward)
    set_device_cookie(response, raw_device_key)
```

If `create_device_session` is now unused in this module, drop it from the
`evertold.auth.sessions` import (ruff F401 will say so). `revoke_session`, `device_label`,
`set_session_cookie` and `RevokeReason` all stay imported.

Do not touch anything after this block — the `is_journaler` / `journaler_name` derivation and
the response shape are unrelated.

### Step 5 — Tests

**Model:** sonnet — the matrix is specified below; the harness already exists.

`C:\Users\localuser\dev\evertold\backend\tests\test_auth_sessions.py`. Add a `_device_cookie`
helper mirroring `_session_cookie` (lines 39-50) but matching `get_settings().device_cookie_name`,
and a `# --- device reuse ---` section for the cases in the Tests table. Notes for whoever
writes them:

- `TestClient` keeps a cookie jar across requests, so "the same browser" is simply the same
  client, and "a different browser" is a second `TestClient(app)` (or
  `client.cookies.clear()`).
- Count rows with `app_db.query(DeviceSession).filter_by(person_id=...).count()` — the point
  of most of these tests is the *count*.
- Import `RevokeReason` and `DeviceSession` from `evertold.models` (both already available in
  this file after Phase 2).

`C:\Users\localuser\dev\evertold\backend\tests\test_admin_api.py`: add the Steward-revoke case,
which needs an admin `DELETE /api/admin/devices/{id}` and then a fresh login on the same
client.

## Tests

| Test name | Setup | Expected |
|---|---|---|
| signing out and back in reuses one row | Bootstrap a Steward, `POST /logout`, `POST /login` on the same client | Exactly **1** `DeviceSession` for that person; its `revoked_at is None` and `revoked_reason is None` |
| reuse keeps a Steward's rename | Bootstrap, `PATCH /api/admin/devices/{id}` to `"Sam's laptop"`, logout, log back in | The single row's `label` is still `"Sam's laptop"` (not re-derived from the user agent) |
| reuse keeps the row id | Bootstrap, note the device id, logout, log back in | Same `DeviceSession.id`; `created_at` unchanged, `last_seen_at` moved forward |
| reuse issues a fresh session token | Same as above, capturing the `Set-Cookie` both times | The two raw session tokens differ, and the old token no longer authenticates (`GET /me` with it → 401) |
| a different browser gets its own row | Bootstrap; log in from a second `TestClient` with no device cookie | 2 rows, both live |
| a second person on one browser gets their own row | Steward signed in on a client; a second person signs in on the same client (same device cookie) | 2 rows, one per person; the Steward's row is untouched and still live |
| a Steward-revoked device is not resurrected | Log in, `DELETE /api/admin/devices/{id}` (reason `steward`), then log in again on the same client | 2 rows: the revoked one still `revoked_at`-stamped and still reading `steward`, plus a new live one |
| a password reset leaves the resetting browser one row | Steward with two devices; redeem a reset link on the first browser | The resetting browser's row is live again (1 row for that browser, adopted back); the other device's row stays revoked reading `password_reset` |
| logout does not clear the device cookie | Bootstrap, `POST /logout` | The response clears the session cookie and sets no `Max-Age=0` / expiry-in-the-past for `device_cookie_name` |
| **the device cookie is not a credential** | Bootstrap, capture the device cookie, then a fresh `TestClient` carrying **only** that device cookie | `GET /api/auth/me` → 401, and no new `DeviceSession` row was created |
| a device cookie cannot attach to another person's row | Person A signed in on a client; forge a request that logs in as person B with A's device key | B gets a new row; A's row is untouched, still live, still labelled as before |
| a garbage device cookie is harmless | Log in carrying `device_cookie_name` set to `"not-a-real-key"` | Login succeeds, a new row is created carrying `hash_token("not-a-real-key")`, no 500 |
| a claim on a signed-in same-person browser stays at one row | Person claims on a browser, then redeems a second invite for the same person on that browser | 1 row; the elder can still `GET /me` afterwards (the adopted row was not revoked out from under them) |
| the device key is stored hashed only | Any sign-in | `device_key_hash` equals `hash_token(<raw cookie value>)` and the raw value appears nowhere in the row |

Shared fixtures: `backend/tests/conftest.py`'s `client` / `app_db` / `app`;
`backend/tests/factories.py`'s `make_steward`, `make_person`, `login_as`;
`backend/tests/test_auth_sessions.py`'s `_bootstrap` and `_session_cookie`.

## Verification

```
just lint-api
just test-api
```

`just test-api` runs `cd backend && uv run pytest -x -q -n auto`; `just lint-api` runs
`uv run ruff check src tests alembic && uv run ruff format --check src tests alembic`.

Manual smoke — required, because the entire feature is cookie transport and `TestClient` is a
friendlier cookie jar than a browser. `just dev-api` in one shell, `just dev-web` in another:

1. Sign in as the Steward. Open `/admin/people/<their id>` — one device row. Rename it.
2. Sign out from the settings sheet; sign back in with the password.
3. **One** device row, still carrying the rename, reading "Last used today". No new entry, and
   nothing in the "Signed out before" disclosure that wasn't there already.
4. In DevTools → Application → Cookies, confirm `evertold_device` is present, `HttpOnly`, and
   survived the sign-out, while `evertold_session` was cleared and re-issued.
5. Sign in from a private window: a second row appears. Sign *that* row out from the admin
   list, then sign in again in that private window — it gets a **third**, new row, and the
   Steward-revoked row stays revoked in the disclosure.

The frontend is untouched in this phase (the cookie is HttpOnly and entirely server-set), so
`just lint-web` / `just test-web` need not run. E2E lands in Phase 4.

Then hand the change to the **qa-boundary-tester** agent per `CLAUDE.md` §Workflow. Point it
at `adopt_or_create_session` and the `claim` route specifically: no cookie, a forged or
truncated cookie, two people under one cookie, a Steward-revoked row racing a fresh login, and
a claim redeemed on a browser whose row was just adopted.
