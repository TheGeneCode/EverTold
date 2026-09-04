# Plan: Accounts & claim links — Phase 2: Claim links & Steward admin API

## Phase Context

Phase 2 of 5. Phase 1 established argon2 Steward passwords, the `person.password_hash`
column, `auth/sessions.py` (mint / slide / revoke + cookie), `auth/ratelimit.py`, `StewardDep`,
and the `/api/auth/{status,bootstrap,login,logout,me}` surface.

This phase adds the link lifecycle — issue, re-issue, redeem, expire — the public
`POST /api/auth/claim` endpoint, the whole Steward-only `/api/admin/*` surface (people,
links, devices, audiences, default audience), and QR rendering. After this phase the entire
account system works over HTTP with no UI; phases 3–5 are the screens.

Run this after `accounts-claim-links-phase-01.md` is complete and all its tests pass.
Stack decisions live in `plans/accounts-claim-links/strategy-accounts-claim-links.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

`link_token` has existed since MVP phase 2 but nothing writes to it. This phase is the whole
reason the table exists: a Steward creates a person, gets a one-time URL and QR, hands it
over, and the recipient's single open turns into a durable device session with no password
ever typed.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Session mint / cookie / label | `from evertold.auth.sessions import create_device_session, set_session_cookie, device_label, revoke_session` |
| Token hashing | `from evertold.auth.tokens import hash_token` |
| Rate limiting | `from evertold.auth.ratelimit import limiter, client_bucket, RateLimit` |
| Steward-only dependency | `from evertold.auth.deps import StewardDep, CurrentPersonDep` |
| Link + people models | `from evertold.models import LinkToken, LinkPurpose, Person, DeviceSession, Journal, Grant, GrantRole, Audience, AudienceMember` |
| Service-exception pattern (HTTP stays out) | `backend/src/evertold/journals/service.py` — copy the shape, reuse `NotFoundError` / `ForbiddenError` |
| Exception → status mapping | `backend/src/evertold/main.py` `_ERROR_MAP` |
| UTC now / ids | `from evertold.models.base import new_id, utcnow` |
| Audience-ownership rule | `backend/src/evertold/journals/visibility.py` — every audience lookup must assert `Audience.journal_id` |
| Test builders | `backend/tests/factories.py` |

## Approach

`auth/links.py` owns the token lifecycle and nothing else; `people/service.py` owns the
account graph (create a Journaler and their journal, create a Viewer with a grant and
audience membership, manage devices and audiences). Both raise domain exceptions and never
import HTTP, exactly as `journals/service.py` does, so the sync path and a future CLI can
reuse them.

Re-issuing a link **invalidates every prior unused token for that person and purpose** by
stamping `used_at` on them — a Steward who texts a second link must not leave the first one
live. Redemption is a single atomic call: there is no "preview" endpoint, because previewing
a single-use token either burns it or creates a second oracle. Every failure — unknown,
already used, expired — returns one identical response, matching the uniform-401 rule from
phase 2 (`docs/plan-notes.md`); the *page* copy is kind, the *API* is uninformative.

Rejected: a `GET /join/<token>` server route (the strategy's fragment decision keeps the
token out of every access log) and storing the grant payload as columns (the `grant_payload`
JSON column already exists and viewer grants vary in shape).

## Implementation Steps

### Step 1 — `backend/src/evertold/auth/links.py` (new)
**Model:** opus — the single-use, re-issue-invalidates, and constant-response rules all live here.

```python
"""Claim and invite link lifecycle.

A link is a high-entropy random token; only `hash_token(raw)` is stored, so a database leak
yields no usable links. Tokens are single-use and expire after `link_token_ttl_days`.
"""
```

Exports:

```python
LINK_TOKEN_BYTES = 32

@dataclass(frozen=True)
class IssuedLink:
    token: LinkToken
    raw_token: str
    url: str          # f"{public_base_url}/join#{raw_token}"


class LinkUnusableError(Exception):
    """The token is unknown, already used, or expired — deliberately one case."""


def issue_link(
    session: Session,
    *,
    person: Person,
    purpose: LinkPurpose,
    created_by: Person,
    grant_payload: dict[str, Any] | None = None,
) -> IssuedLink:
    """Mint a link, invalidating any prior unused link for the same person and purpose.

    Re-issuing is the documented recovery path for a lost or leaked link, so the previous
    token must die at that moment — otherwise a Steward who re-sends a link leaves the old
    one live for up to 14 days.
    """


def redeem_link(session: Session, raw_token: str) -> LinkToken:
    """Consume a token and return it, or raise LinkUnusableError.

    Marks `used_at` in the same transaction that the caller uses to mint the session, so a
    crash between the two cannot burn a token without handing back a session.
    """


def active_links_for(session: Session, person_id: str) -> Sequence[LinkToken]:
    """Every link ever issued to this person, newest first — the admin UI shows used and
    expired ones too so a Steward can see what happened."""


def link_state(token: LinkToken) -> Literal["active", "used", "expired"]:
    """Presentation-only classification for the admin list. NEVER used in a claim response."""
```

Implementation rules:

- `issue_link` sets `expires_at = utcnow() + timedelta(days=get_settings().link_token_ttl_days)`.
- Invalidation query: `UPDATE link_token SET used_at = :now WHERE person_id = :p AND purpose
  = :purpose AND used_at IS NULL` — but do it **through the ORM** (select then assign), not a
  Core `update()`. `link_token` is not syncable today, but the phase-2 rule
  ("every syncable write goes through the unit of work") is easier to keep universally than
  to reason about per table.
- `redeem_link` must load the row with `hash_token(raw_token)`, then check `used_at is None`
  and `expires_at > utcnow()` and raise the **same** `LinkUnusableError` for all three, with
  no distinguishing message.
- Log redemptions as `logger.info("Redeemed link %s for person %s", token.id, token.person_id)`.
  The raw token must never appear in a log line, an exception message, or a response.

### Step 2 — `backend/src/evertold/people/service.py` (new)
**Model:** opus — creates the account graph; a wrong grant here is a privacy leak.

New package `backend/src/evertold/people/` with an empty `__init__.py`.

```python
class PersonNotFoundError(Exception): ...
class InvalidAudienceError(Exception): ...
class LastStewardError(Exception):
    """Refusing to remove the only Steward — that would lock the family out permanently."""
```

Functions:

```python
def create_journaler(session: Session, *, display_name: str, email: str | None = None,
                     journal_title: str | None = None) -> tuple[Person, Journal]:
    """Create a Journaler and their journal in one transaction.

    Also creates a starter audience named "Family" and sets it as the journal's
    `default_audience_id`, so the journal is never in the "standing entries visible to
    nobody" state a null default produces (see tests/test_visibility.py).
    Default `journal_title` is f"{display_name}'s journal".
    """


def create_viewer(session: Session, *, display_name: str, journal_id: str,
                  audience_ids: Sequence[str], email: str | None = None) -> Person:
    """Create a Viewer, grant them `GrantRole.viewer` on the journal, and add them to the
    named audiences. Every audience id MUST belong to `journal_id` — raise
    InvalidAudienceError otherwise. This is the same cross-journal-leak rule that
    visibility.py enforces; the schema cannot.
    """


def list_people(session: Session) -> Sequence[Person]: ...

def list_devices(session: Session, person_id: str) -> Sequence[DeviceSession]:
    """Newest first. Includes revoked ones so the Steward can see history."""


def create_audience(session: Session, *, journal_id: str, name: str) -> Audience: ...
def rename_audience(session: Session, *, audience_id: str, name: str) -> Audience: ...
def set_audience_members(session: Session, *, audience_id: str,
                         person_ids: Sequence[str]) -> Audience:
    """Replace-all membership. Every person must hold a grant on the audience's journal."""
def list_audiences(session: Session, journal_id: str) -> Sequence[Audience]: ...
def set_default_audience(session: Session, *, journal_id: str,
                         audience_id: str | None) -> Journal:
    """Set the standing default. `audience_id` must belong to this journal (the column is
    deliberately not a FK — see docs/plan-notes.md — so this check is the only guard)."""
```

Deleting an audience is **not** in this phase's surface: audiences are referenced by
`entry_share` and `journal.default_audience_id`, and "memories are sacred" makes a
cascading hard delete unacceptable. The UI offers rename and membership only; note this
in `docs/plan-notes.md` when the phase lands.

### Step 3 — `POST /api/auth/claim` in `backend/src/evertold/api/auth.py`
**Model:** opus — public, unauthenticated, and the single most attacked route in the app.

Request/response schemas in `backend/src/evertold/api/schemas.py`:

```python
class ClaimIn(BaseModel):
    token: str = Field(min_length=1, max_length=512)


class ClaimOut(BaseModel):
    """What the landing page needs to greet the person by name."""
    role: Literal["journaler", "viewer"]
    person_name: str
    journal_title: str
    # Only set for a viewer: whose journal they were invited to read.
    journaler_name: str | None = None
    steward_name: str


class ClaimUnusableOut(BaseModel):
    steward_name: str
```

Route behaviour:

1. Rate-limit on `client_bucket(request, "claim")` with `claim_attempts_per_hour` → 429 with
   the kind copy from phase 1.
2. `redeem_link(db, payload.token)`; on `LinkUnusableError` return **400** with
   `ClaimUnusableOut` — identical for unknown, used, and expired.
3. Mint the session: `create_device_session(db, person, label=device_label(user_agent))`,
   `set_session_cookie(response, raw, is_steward=person.is_steward)`.
4. Determine the role from `LinkPurpose`: `claim` → journaler, `invite` → viewer. For an
   invite, apply the `grant_payload` (`{"journal_id": ..., "audience_ids": [...]}`) if the
   grant does not already exist — `create_viewer` normally does this at creation time, so
   this is an idempotent top-up, not the primary path.
5. Redemption and session creation share **one transaction**. If the session insert fails,
   the `used_at` stamp must roll back with it, or a person's only link dies for nothing.

`steward_name` is included in both the success and failure responses so the landing page can
say "ask ⟨Sam⟩ for a new link" (UX-PRINCIPLES §14). Resolve it as the first Steward by
`created_at`; if somehow none exists, fall back to the string `"the person who set this up"`.

### Step 4 — `backend/src/evertold/api/admin.py` (new)
**Model:** opus — every route is a privilege boundary; wiring is mechanical but the surface is not.

`router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(get_current_steward)])`
— putting `StewardDep` on the router means a future route cannot forget it.

| Route | Body / result |
|---|---|
| `GET /people` | `list[AdminPersonOut]` — id, display_name, is_steward, email, role (`steward`/`journaler`/`viewer`), journal_id (theirs, or the one they view), device_count, link_state of the newest link |
| `POST /people/journaler` | `{display_name, email?}` → creates person + journal + "Family" audience, immediately issues a `claim` link, returns `AdminPersonOut` + `IssuedLinkOut` |
| `POST /people/viewer` | `{display_name, journal_id, audience_ids, email?}` → `create_viewer` + issues an `invite` link with the matching `grant_payload`, returns the same shape |
| `GET /people/{person_id}/links` | `list[LinkOut]` — id, purpose, state, created_at, expires_at, used_at. **Never the token or the URL** — a raw token exists exactly once, at issue time |
| `POST /people/{person_id}/links` | `{purpose}` → re-issue; invalidates prior unused links; returns `IssuedLinkOut` (this is the only response that ever carries a URL) |
| `GET /people/{person_id}/devices` | `list[DeviceOut]` — id, label, created_at, last_seen_at, revoked_at, is_current |
| `DELETE /devices/{device_session_id}` | `revoke_session`; 204. Idempotent |
| `GET /journals/{journal_id}/audiences` | `list[AudienceOut]` — id, name, member_ids, is_default |
| `POST /journals/{journal_id}/audiences` | `{name}` → `AudienceOut` |
| `PATCH /audiences/{audience_id}` | `{name?, member_ids?}` → `AudienceOut` |
| `PUT /journals/{journal_id}/default-audience` | `{audience_id: str \| null}` → `JournalOut` |
| `GET /links/{link_id}/qr.svg` | `Response(media_type="image/svg+xml")` — see Step 5 |

`IssuedLinkOut`: `{id, purpose, url, expires_at}`. The `url` is the one-and-only time the raw
token leaves the server; make that explicit in a comment so nobody later "helpfully" adds it
to `GET /links`.

`DELETE /devices/{id}` must **not** allow a Steward to revoke their own current session by
accident with no warning — return the revoked device in the response body flagged
`is_current: true` so the UI can react, but do perform the revocation (the Steward may
legitimately be killing a lost laptop from a second device).

Register in `backend/src/evertold/api/__init__.py`. Add the new domain exceptions to
`_ERROR_MAP` in `backend/src/evertold/main.py`:

```python
    (PersonNotFoundError, 404, "We couldn't find that person."),
    (InvalidAudienceError, 400, "That group doesn't belong to this journal."),
    (LastStewardError, 409, "There has to be at least one helper."),
```

### Step 5 — QR rendering
**Model:** sonnet — one small, fully specified endpoint with a named test.

Add `"segno>=1.6"` to `[project].dependencies` in `backend/pyproject.toml`, then `uv sync`.

The QR must encode the **full claim URL including the fragment**. Because a `LinkOut` never
carries the raw token, the QR cannot be regenerated later — so the endpoint takes the raw
token as a **POST body**, not a path parameter:

`POST /api/admin/links/qr` with `{url: str}` → `image/svg+xml`.

The Steward's browser already holds the URL from the issue response; POSTing it back keeps
the token out of the request line and out of the access log, consistent with the fragment
decision. Render with:

```python
qr = segno.make(payload.url, error="m")
buffer = io.BytesIO()
qr.save(buffer, kind="svg", scale=8, dark="#1f2937", light=None)
return Response(content=buffer.getvalue(), media_type="image/svg+xml")
```

Add `Cache-Control: no-store` so the QR is never written to a shared cache.

### Step 6 — Test builders
**Model:** haiku — mechanical additions to an existing, well-patterned file.

**`backend/tests/factories.py`** — add:

```python
def make_link(session, person, *, purpose=LinkPurpose.claim, created_by=None,
              expires_in_days: int = 14, used: bool = False) -> tuple[LinkToken, str]:
    """Create a link with a known raw token. Returns (row, raw_token) — the only place a
    test learns a raw link token, mirroring how login_as() handles session tokens."""
```

and `steward_client(client, session)` which bootstraps a Steward through the real
`/api/auth/bootstrap` endpoint and leaves the client signed in, so admin tests exercise the
production path rather than hand-built rows.

## Tests

New files `backend/tests/test_links.py`, `backend/tests/test_claim_api.py`, and
`backend/tests/test_admin_api.py`. Fixtures from `backend/tests/conftest.py`.

| Test name | Setup | Expected result |
|---|---|---|
| `test_issued_link_is_stored_hashed_only` | `issue_link` | No `link_token.token_hash` equals the raw token; exactly one equals `hash_token(raw)`; the raw token appears in no column |
| `test_link_redeems_exactly_once` | Issue, redeem, redeem again | First returns the token, second raises `LinkUnusableError`; `used_at` unchanged by the second attempt |
| `test_expired_link_is_unusable` | `expires_at = utcnow() - 1s` | `LinkUnusableError` |
| `test_link_expiring_exactly_now_is_unusable` | `expires_at == utcnow()` | `LinkUnusableError` — the boundary is exclusive |
| `test_reissue_invalidates_the_prior_link` | Issue A, issue B for the same person+purpose | A raises `LinkUnusableError`; B redeems fine |
| `test_reissue_does_not_touch_another_persons_links` | Links for two people, re-issue for one | The other person's link still redeems |
| `test_reissue_does_not_touch_another_purpose` | A `claim` and an `invite` link, re-issue the `claim` | The `invite` link still redeems |
| `test_unknown_token_raises_the_same_error_as_a_used_one` | Redeem garbage vs a used token | Same exception type, same message |
| `test_claim_signs_the_person_in` | Journaler with a claim link → `POST /api/auth/claim` | 200, `role == "journaler"`, cookie set, `GET /api/auth/me` returns that person |
| `test_claim_marks_the_token_used` | As above, then claim again with the same token | Second call is 400 `ClaimUnusableOut` |
| `test_claim_of_an_expired_link_matches_an_unknown_one_byte_for_byte` | Expired vs garbage token | Identical status and identical response body except nothing — both carry only `steward_name` |
| `test_claim_of_a_viewer_link_reports_the_journalers_name` | Invite link with a grant payload | `role == "viewer"`, `journaler_name == "Grandma"`, grant + audience membership exist |
| `test_claim_is_rate_limited` | `claim_attempts_per_hour + 1` bad tokens | Final attempt is 429 |
| `test_claim_rolls_back_the_token_when_the_session_cannot_be_created` | Monkeypatch `create_device_session` to raise | `used_at` is still None — the link survives |
| `test_create_journaler_creates_journal_and_default_audience` | `POST /api/admin/people/journaler` | Person, Journal, "Family" audience, and `journal.default_audience_id` all set; a claim link URL is returned |
| `test_create_viewer_grants_and_adds_to_audiences` | `POST /api/admin/people/viewer` | `Grant(viewer)` + `AudienceMember` rows exist; an invite URL is returned |
| `test_create_viewer_rejects_a_foreign_audience` | `audience_ids` naming another journal's audience | 400; no Person is created |
| `test_set_default_audience_rejects_a_foreign_audience` | Audience from a different journal | 400; `journal.default_audience_id` unchanged |
| `test_links_listing_never_returns_a_token_or_url` | Issue, then `GET /people/{id}/links` | No response field contains the raw token or the substring `/join#` |
| `test_admin_routes_reject_a_journaler` | `login_as` a Journaler, hit each admin route | 403 on every one |
| `test_admin_routes_reject_an_anonymous_caller` | No cookie | 401 `"Not signed in"` |
| `test_revoke_device_kills_the_session_immediately` | Grandma signed in; Steward `DELETE /api/admin/devices/{id}` | Grandma's next request is 401 |
| `test_revoke_device_is_idempotent` | Revoke twice | Both 204; `revoked_at` unchanged by the second |
| `test_qr_endpoint_returns_svg_encoding_the_url` | `POST /api/admin/links/qr` | `image/svg+xml`, body starts with `<?xml` or `<svg`, `Cache-Control: no-store` |
| `test_no_token_value_appears_in_logs` | `caplog` at DEBUG across issue + claim + a failed claim | The raw token substring appears in no captured record |

## Verification

```
just test-api
just lint-api
```

or directly:

```
cd backend && uv run pytest -x -q
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
```

Manual smoke — the full flow with no UI:

```
rm -rf backend/data && just migrate && just dev-api
# bootstrap, keeping the cookie jar
curl -s -c /tmp/jar -X POST localhost:8000/api/auth/bootstrap \
  -H 'content-type: application/json' -d '{"display_name":"Sam","password":"correct-horse-battery"}'
# create Grandma; note the returned url
curl -s -b /tmp/jar -X POST localhost:8000/api/admin/people/journaler \
  -H 'content-type: application/json' -d '{"display_name":"Grandma"}'
# claim with the fragment portion of that url, in a FRESH jar
curl -s -c /tmp/jar2 -X POST localhost:8000/api/auth/claim \
  -H 'content-type: application/json' -d '{"token":"<fragment>"}'
curl -s -b /tmp/jar2 localhost:8000/api/auth/me
# claiming again must fail
curl -s -X POST localhost:8000/api/auth/claim \
  -H 'content-type: application/json' -d '{"token":"<fragment>"}'
```

Then scan the uvicorn output and confirm the token string appears nowhere in it.
