# Plan: Steward password reset — Phase 1 (backend)

## Phase Context

Phase 1 of 2. This phase adds the whole backend surface: the schema change, the two new
unauthenticated endpoints, the reset email, and docs. Phase 2 (frontend) builds the two SPA
routes against the endpoints this phase produces and cannot start meaningfully before they
exist. Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan` — it
resumes from its checkpoint.

See `strategy-steward-password-reset.md` for the full design rationale (in particular the
Stack Decisions table — enum reuse, `KIND_LINK` extension, session revocation, non-enumeration
response). This file stands alone for implementation.

## Context

A Steward who forgets their password today has no recovery path short of `docker exec`
(`README.md` § Auth). This phase adds email-based self-service recovery, reusing the existing
claim-link machinery (`auth/links.py`) under a third `LinkPurpose`, and the existing `KIND_LINK`
mail pipeline under a third purpose branch — no new token table, no new email kind.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Single-use hashed token issue/redeem, purpose-agnostic | `evertold.auth.links.issue_link`, `evertold.auth.links.redeem_link`, `evertold.auth.links.LinkUnusableError` |
| The enum this phase extends | `evertold.models.LinkPurpose` (in `models/people.py`) |
| Existing claim-URL builder to model `reset_password_url` on | `evertold.auth.links.claim_url` |
| Steward password hashing | `evertold.auth.passwords.hash_password`, `MIN_PASSWORD_LENGTH` |
| Session mint/revoke | `evertold.auth.sessions.revoke_session`; `api/auth.py::_sign_in` (mints + sets cookie + returns `PersonOut`) |
| Revoke-every-live-session idiom | `people/service.py::remove_person`, lines ~472-475 (loop `list_devices` + `revoke_session`) |
| Queue a claim/invite/reset email | `evertold.mail.producers.enqueue_link_delivery` |
| Whether a transport is configured (gate before minting a link nobody can receive) | `evertold.mail.transport.get_transport` |
| Rate limiting | `evertold.auth.ratelimit.RateLimit`, `client_bucket`, `limiter`; pattern to mirror: `api/auth.py::_enforce_rate_limit` |
| Migration pattern: widen an existing enum CHECK (no new column) | `alembic/versions/f3a9c1d84b27_add_prompt_fanout_provenance.py` (the `promptstate` CHECK rewrite, not `c9a2f61d8e34`'s add-column shape) |
| Current alembic head | `f00f825dde4d` |

## Approach

`LinkPurpose` gains a `password_reset` member. `issue_link`/`redeem_link`/`links_for`/
`link_state` need no changes — they already operate on any `LinkPurpose`. Two new
routes land in `api/auth.py` (same module as `login`, `bootstrap`, `claim` — this is the
unauthenticated, password-adjacent surface): `POST /auth/forgot` looks up a live Steward by
`display_name` and, only if they have an email and a transport is configured, issues a
`password_reset` link and queues it — but returns the *same* response either way, so the
endpoint answers no oracle about whether a name matched. `POST /auth/reset` redeems the token,
rejects it (with the same generic message) unless it is a live `password_reset` link for a
person who is still `is_steward` and not `removed_at`, sets the new password, revokes every
other live session for that person, and signs the browser in immediately via the existing
`_sign_in` helper — the same shape `claim()` already returns for a redeemed link.

The reset email rides the existing `KIND_LINK` pipeline: `render.py`'s claim/invite ternaries
become three-way branches, `copy.py` gains three reset-specific strings, and the two `link.*.j2`
templates gain a third `{% elif purpose == 'password_reset' %}` branch. `mail/context.py`'s
`_link_context` needs no change — it already passes `purpose`/`claim_url`/`journaler` through
untouched, and `journaler` for a reset mail is simply unused by the new template branch (the
call site still supplies the person's own `display_name` for that required field, since
`enqueue_link_delivery`'s signature is unchanged).

Rejected: a parallel `KIND_RESET` email kind with its own queue/context/worker wiring — the
existing `KIND_LINK` pipeline is already purpose-branched and payload-driven, so extending it is
strictly less code and cannot drift from the claim/invite delivery path's toggle-free,
transactional behavior (`may_send`'s `"link"` bypass, `_footer_context(unsubscribable=False)`).

## Implementation Steps

**Model profile:** 1 opus · 5 sonnet · 1 haiku

### Step 1 — Widen `LinkPurpose` and its persisted CHECK constraint
**Model:** sonnet — mechanical enum + migration, precedented pattern

1. `C:\Users\localuser\dev\evertold\backend\src\evertold\models\people.py` — in the `LinkPurpose`
   `StrEnum` (line 91), add a third member:
   ```python
   class LinkPurpose(StrEnum):
       claim = "claim"
       invite = "invite"
       password_reset = "password_reset"
   ```

2. New file `C:\Users\localuser\dev\evertold\backend\alembic\versions\<generate>_widen_linkpurpose_password_reset.py`
   (get a real revision id: `cd backend && uv run alembic revision -m "widen linkpurpose password_reset"`
   and edit the generated file rather than hand-typing a hex id). Set `down_revision =
   "f00f825dde4d"` (current head — confirm with `uv run alembic heads` before writing, in case
   another migration landed first). Model the body exactly on
   `alembic/versions/f3a9c1d84b27_add_prompt_fanout_provenance.py`'s CHECK-widen (not its
   column-add parts) — this migration widens only, adds no column:
   ```python
   def upgrade() -> None:
       with op.batch_alter_table("link_token") as batch:
           batch.drop_constraint("linkpurpose", type_="check")
           batch.create_check_constraint(
               "linkpurpose", "purpose IN ('claim', 'invite', 'password_reset')"
           )

   def downgrade() -> None:
       # A `password_reset` row cannot survive the restored two-value CHECK — same refusal
       # shape as f3a9c1d84b27's downgrade.
       bind = op.get_bind()
       count = bind.execute(
           sa.text("SELECT count(*) FROM link_token WHERE purpose = 'password_reset'")
       ).scalar_one()
       if count:
           raise RuntimeError(
               f"Cannot downgrade: {count} password_reset link(s) still exist. Delete or "
               "let them expire first; downgrading would leave rows the restored purpose "
               "CHECK constraint forbids."
           )
       with op.batch_alter_table("link_token") as batch:
           batch.drop_constraint("linkpurpose", type_="check")
           batch.create_check_constraint("linkpurpose", "purpose IN ('claim', 'invite')")
   ```
   Confirm the CHECK's generated name really is `linkpurpose` (lowercase class name, matching
   the `promptstate`/`promptvisibility` convention already in the codebase) by inspecting
   `link_token`'s DDL — e.g. `sqlite3 <a migrated test db> ".schema link_token"` — before
   trusting the literal in `drop_constraint`; if it differs, use the actual name.
   `link_token` has no self-referential FK (unlike `prompt`), so this migration needs no
   `PRAGMA foreign_keys` bracket of its own.

### Step 2 — Config and env
**Model:** sonnet — mechanical, one field

1. `C:\Users\localuser\dev\evertold\backend\src\evertold\config.py` — immediately after line 54
   (`claim_attempts_per_hour: int = Field(default=10, ge=1, le=1000)`), add:
   ```python
   password_reset_attempts_per_hour: int = Field(default=10, ge=1, le=1000)
   ```
2. `C:\Users\localuser\dev\evertold\.env.example` — after line 60
   (`EVERTOLD_CLAIM_ATTEMPTS_PER_HOUR=10`), add:
   ```
   EVERTOLD_PASSWORD_RESET_ATTEMPTS_PER_HOUR=10
   ```
   (No inline comment needed — it sits under the existing "Fixed-window rate limits..." block
   comment at line 57-58, which already covers it. Per this project's `.env.example` rule, if
   you do add a comment, it goes on the line above, never inline.)

### Step 3 — Reset link URL builder
**Model:** sonnet — mirrors an existing one-function pattern exactly

`C:\Users\localuser\dev\evertold\backend\src\evertold\auth\links.py` — after `claim_url` (line 56),
add:
```python
def reset_password_url(raw_token: str) -> str:
    """The URL a password-reset email hands over.

    Same fragment placement as `claim_url` and for the same reason: the token must never reach
    an access log, a proxy log, or a `Referer` header.
    """
    return f"{get_settings().public_base_url.rstrip('/')}/reset-password#{raw_token}"
```

### Step 4 — Schemas: forgot/reset payloads
**Model:** sonnet — pydantic models mirroring existing siblings in the same file

`C:\Users\localuser\dev\evertold\backend\src\evertold\api\schemas\auth.py` — after `ClaimUnusableOut`
(line 94), add:
```python
class ForgotPasswordIn(BaseModel):
    display_name: str = Field(max_length=100)


class ForgotPasswordOut(BaseModel):
    """Always the same shape, regardless of whether `display_name` matched anyone, whether
    they have an email on file, or whether mail is configured — see
    `strategy-steward-password-reset.md`'s Stack Decisions on non-enumeration."""


class ResetPasswordIn(BaseModel):
    token: str = Field(min_length=1, max_length=512)
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=1024)
```
(`MIN_PASSWORD_LENGTH` is already imported in this file for `BootstrapIn`.)

### Step 5 — `POST /auth/forgot` and `POST /auth/reset`
**Model:** opus — the auth/enumeration-safety boundary: the two endpoints must be
indistinguishable across "name unknown", "name known but no email", "mail not configured", and
(for reset) "unknown/used/expired/wrong-purpose/no-longer-eligible" token, while also getting
session-revocation ordering right against `redeem_link`'s uncommitted-stamp contract. Escalated
because a mistake here is exactly the class of silent-failure security bug this project's model
tiers call out.

File: `C:\Users\localuser\dev\evertold\backend\src\evertold\api\auth.py`

1. Extend the import block:
   - From `evertold.api.schemas`: add `ForgotPasswordIn`, `ForgotPasswordOut`, `ResetPasswordIn`.
   - From `evertold.auth.links`: add `issue_link`.
   - From `evertold.auth.passwords`: add `hash_password` is already imported; no change there.
   - From `evertold.auth.sessions`: `revoke_session` is already imported.
   - Add `from evertold.mail.producers import enqueue_link_delivery`.
   - Add `from evertold.mail.transport import get_transport`.
   - `people_service` (`from evertold.people import service as people_service`) is already
     imported — use `people_service.list_devices`.

2. Add a rate-limit helper next to `_enforce_rate_limit` (reuse its shape, but keyed to the new
   setting):
   ```python
   def _enforce_password_reset_rate_limit(request: Request, prefix: str) -> None:
       """Mirrors `_enforce_rate_limit`, on its own setting: `/forgot` and `/reset` must not
       share a budget with login/bootstrap, and re-using `login_attempts_per_hour` would couple
       two features' tuning."""
       limit = RateLimit(
           max_attempts=get_settings().password_reset_attempts_per_hour, window=timedelta(hours=1)
       )
       if not limiter.check(client_bucket(request, prefix), limit):
           logger.warning("Rate-limited a %s attempt", prefix)
           raise HTTPException(status_code=429, detail=_TOO_MANY_ATTEMPTS)
   ```

3. Add, after `patch_me` (after line 210) and before `help_contact`:
   ```python
   _RESET_UNUSABLE = "That link can't be used."


   @router.post("/forgot", status_code=status.HTTP_202_ACCEPTED)
   def forgot_password(
       payload: ForgotPasswordIn,
       request: Request,
       db: Annotated[Session, Depends(get_session)],
   ) -> ForgotPasswordOut:
       """Request a password-reset link. Always answers the same way.

       No caller — including one who typed a real Steward's name — learns from this response
       whether that name matched, whether the match has an email on file, or whether mail is
       configured. All three are folded into one silent no-op, the same "one outcome, several
       causes" shape `LinkUnusableError` already uses for claim.
       """
       _enforce_password_reset_rate_limit(request, "forgot")

       person = db.execute(
           select(Person).where(
               Person.display_name == payload.display_name,
               Person.is_steward.is_(True),
               Person.removed_at.is_(None),
           )
       ).scalar_one_or_none()

       if person is not None and person.email and get_transport() is not None:
           issued = issue_link(
               db, person=person, purpose=LinkPurpose.password_reset, created_by=person
           )
           enqueue_link_delivery(
               db, person=person, issued=issued, journaler_display_name=person.display_name
           )
           logger.info("Queued a password-reset link for person %s", person.id)

       return ForgotPasswordOut()


   @router.post("/reset")
   def reset_password(
       payload: ResetPasswordIn,
       request: Request,
       response: Response,
       db: Annotated[Session, Depends(get_session)],
   ) -> PersonOut:
       """Redeem a password-reset link: set the new password, revoke every other live session
       for this Steward, and sign this browser in — the same shape `claim()` returns.

       Every rejection (unknown/used/expired token, a token of the wrong purpose, or a person
       who is no longer a live Steward) answers the same `400` with `_RESET_UNUSABLE` — nothing
       here may tell an unauthenticated caller which case occurred.
       """
       _enforce_password_reset_rate_limit(request, "reset")

       try:
           token = redeem_link(db, payload.token)
       except LinkUnusableError as exc:
           raise HTTPException(status_code=400, detail=_RESET_UNUSABLE) from exc

       person = people_service.get_person(db, token.person_id)
       if (
           token.purpose is not LinkPurpose.password_reset
           or not person.is_steward
           or person.removed_at is not None
       ):
           # `redeem_link` already stamped `used_at` on the (uncommitted) session; raising
           # here rolls that stamp back with the rest of the transaction on teardown, exactly
           # as `redeem_link`'s own docstring describes for a failed caller-side mint. The
           # token is not "spent for nothing" — it was never valid for this route to begin
           # with.
           logger.warning("Rejected a reset redemption for the wrong purpose or person")
           raise HTTPException(status_code=400, detail=_RESET_UNUSABLE)

       # Set before any commit happens below, so the first commit that fires (the loop's, or
       # `_sign_in`'s if there are no other live devices) durably ties the new password to the
       # now-consumed token in one transaction — see `redeem_link`'s docstring.
       person.password_hash = hash_password(payload.password)

       for device in people_service.list_devices(db, person.id):
           # Same idiom `people/service.py::remove_person` uses: `revoke_session` commits per
           # call and is idempotent. User decision (2026-09-03): a reset revokes every other
           # live session, because it is also the recovery path after a suspected compromise.
           revoke_session(db, device)

       logger.info("Password reset for Steward %s; other sessions revoked", person.id)
       return _sign_in(db, response, person, user_agent=request.headers.get("user-agent"))
   ```

4. Confirm the router already imports `LinkPurpose` (it does, line 40) and that `select` /
   `Person` / `HTTPException` / `status` / `Response` / `Annotated` / `Session` / `Depends` /
   `timedelta` are already imported (they are, from the existing module header) — this step
   adds no new stdlib/framework imports beyond what's listed in point 1.

### Step 6 — Reset copy, template branches, and `render.py`
**Model:** sonnet — extends an existing two-way branch to three-way, well-specified

1. `C:\Users\localuser\dev\evertold\backend\src\evertold\mail\copy.py` — after `INVITE_ACTION`
   (line 71), add:
   ```python
   RESET_SUBJECT = "Reset your Evertold password"
   RESET_BODY = (
       "This link lets you set a new password. It works once, so open it on the device "
       "you'll use."
   )
   RESET_ACTION = "Set a new password"
   ```

2. `C:\Users\localuser\dev\evertold\backend\src\evertold\mail\render.py` — replace the two ternary
   helpers (lines 51-57) with three-way branches:
   ```python
   def _link_action_text(context: dict[str, Any]) -> str:
       if context["purpose"] == "claim":
           return copy.CLAIM_ACTION
       if context["purpose"] == "password_reset":
           return copy.RESET_ACTION
       return copy.INVITE_ACTION


   def _link_subject(context: dict[str, Any]) -> str:
       if context["purpose"] == "claim":
           template = copy.CLAIM_SUBJECT
       elif context["purpose"] == "password_reset":
           template = copy.RESET_SUBJECT
       else:
           template = copy.INVITE_SUBJECT
       # RESET_SUBJECT has no `{journaler}` placeholder; `str.format` ignores an unused
       # keyword argument, so this call stays correct for all three purposes.
       return template.format(journaler=context["journaler"])
   ```

3. `C:\Users\localuser\dev\evertold\backend\src\evertold\mail\templates\link.html.j2` — replace the
   `{% if purpose == 'claim' %}...{% else %}...{% endif %}` in both the `preheader` and `body`
   blocks with three-way branches:
   ```
   {% if purpose == 'claim' %}{{ copy.CLAIM_BODY }}{% elif purpose == 'password_reset' %}{{ copy.RESET_BODY }}{% else %}{{ copy.INVITE_BODY.format(journaler=journaler) }}{% endif %}
   ```
   (preheader block) and the matching three-way form wrapped in `<p>...</p>` for the `body`
   block. Leave the `closing` block (`LINK_EXPIRY`) and `footer` block untouched.

4. `C:\Users\localuser\dev\evertold\backend\src\evertold\mail\templates\link.txt.j2` — same
   three-way branch in the `body` block; `closing`/`footer` untouched.

### Step 7 — README and FUTURE-IDEAS
**Model:** sonnet — docs, mechanical

1. `C:\Users\localuser\dev\evertold\README.md` — in the `/api/auth/*` table (around line 319-327),
   add two rows after the `login` row:
   ```
   | `POST` | `/api/auth/forgot` | none | Request a password-reset link by Steward name. Always `202` with the same body, whether or not the name matched — see below. `429` when rate-limited. |
   | `POST` | `/api/auth/reset` | none | Redeem a reset link and set a new password; revokes every other live session for that Steward and signs this device in. `400` for any unusable/wrong-purpose/ineligible token, `429` when rate-limited. |
   ```
   Then replace the "**There is no self-service password reset**" paragraph (lines 345-358)
   with a short paragraph describing the new flow (name the non-enumeration property explicitly,
   the way the existing login paragraph above it does), and **keep** the `docker exec` /
   `hash_password` code block immediately after it, re-introduced as the documented floor for
   when a Steward has no email on file or the SMTP relay is down — do not delete that fallback,
   only its framing as "the only path."

2. `C:\Users\localuser\dev\evertold\docs\FUTURE-IDEAS.md` — remove the entire
   "## No password recovery for a Steward" section (lines 98-125), since it now describes a
   shipped capability rather than a parking-lot item. Leave the "Related: `docs/BACKLOG.md` #10"
   cross-reference sentence out too — that item stands on its own and needs no pointer to a
   section that no longer exists.

### Step 8 — Backend tests
**Model:** haiku — fully specified by the table below, verifier-caught by `pytest`, substantial
(~10 tests across two files), batches naturally after steps 5-7 land.

New file `C:\Users\localuser\dev\evertold\backend\tests\test_password_reset_api.py`, modeled
directly on `backend\tests\test_claim_api.py` (fixtures: `client: TestClient`, `app_db: Session`
from the shared `conftest.py`; factories: `make_steward`, `make_link`, `make_person` from
`factories.py`; `_session_cookie` helper pattern from `test_auth_sessions.py` if a test needs to
inspect the `Set-Cookie` header). Also add reset-purpose coverage to
`backend\tests\test_mail_producers.py` and/or a new small block in `test_links.py` if
`make_link(..., purpose=LinkPurpose.password_reset)` needs its own assertion of
`link_state`/expiry behavior (it shouldn't — `link_state` is already purpose-agnostic — only add
this if you find a real gap).

## Tests

| Test name | Setup | Expected |
|---|---|---|
| `test_forgot_password_queues_a_link_for_a_known_steward_with_email` | `make_steward(app_db, name="Sam")`; set `sam.email = "sam@example.com"`; dev mailbox transport configured (see `test_mail_producers.py` for how existing tests get a transport) | `POST /api/auth/forgot {"display_name": "Sam"}` → `202`; an `EmailJob` of `kind="link"` exists with `payload["purpose"] == "password_reset"` |
| `test_forgot_password_is_silent_for_an_unknown_name` | no steward named "Nobody" | `POST /api/auth/forgot {"display_name": "Nobody"}` → `202`, same body shape as the known-name case; no `EmailJob` created |
| `test_forgot_password_is_silent_for_a_steward_with_no_email` | `make_steward(app_db, name="Sam")`, `email` left `None` | `202`, same body; no `EmailJob` |
| `test_forgot_password_responses_are_byte_identical_across_causes` | run the three cases above in one test | `unknown.json() == no_email.json() == known.json()` and all three status codes equal |
| `test_forgot_password_rate_limited` | loop past `password_reset_attempts_per_hour` | final call → `429` |
| `test_reset_password_signs_in_with_new_password` | `make_link(app_db, steward, purpose=LinkPurpose.password_reset)` | `POST /api/auth/reset {"token": raw, "password": "new-correct-horse-9"}` → `200`, sets session cookie; a subsequent `POST /api/auth/login` with the new password succeeds and the old password fails |
| `test_reset_password_revokes_other_live_sessions` | steward has an existing live `DeviceSession` (via `login_as`) before the reset | after reset, `GET /api/auth/me` using the *old* session cookie → `401`; the *new* cookie from the reset response → `200` |
| `test_reset_password_of_a_used_token_matches_unknown_byte_for_byte` | `make_link(app_db, steward, purpose=LinkPurpose.password_reset, used=True)` | reset with that token and with a bogus token both → `400`, identical bodies |
| `test_reset_password_rejects_a_claim_purpose_token` | `make_link(app_db, steward, purpose=LinkPurpose.claim)` | `POST /api/auth/reset` with that token → `400`, `_RESET_UNUSABLE` message; the Steward's password is unchanged |
| `test_reset_password_rejects_a_removed_stewards_token` | `make_link(app_db, steward, purpose=LinkPurpose.password_reset)`; then `steward.removed_at = utcnow()` | `400`; no session minted |
| `test_reset_password_rejects_a_short_password` | valid reset token | `POST /api/auth/reset {"token": raw, "password": "short"}` → `422`; token remains unredeemed (a follow-up valid-password redemption with the same token still succeeds) |
| `test_widened_linkpurpose_check_accepts_password_reset` (migration test, in `test_migrations.py` alongside its siblings, or a standalone assertion in the new file) | run migrations to head | inserting a `link_token` row with `purpose='password_reset'` via raw SQL against the migrated SQLite file succeeds; `purpose='bogus'` still raises the CHECK violation |

## Verification

```sh
cd backend && uv run pytest -q
cd backend && uv run ruff check .
```

Scoped, while iterating on this phase only:
```sh
cd backend && uv run pytest tests/test_password_reset_api.py tests/test_mail_producers.py tests/test_links.py tests/test_migrations.py -q
cd backend && uv run ruff check src/evertold/api/auth.py src/evertold/mail src/evertold/auth/links.py src/evertold/models/people.py src/evertold/config.py
```

Manual: `cd backend && uv run alembic upgrade head` on a scratch copy of a pre-existing dev
database (or a fresh one) must succeed with no errors, and `uv run alembic downgrade -1` must
succeed when no `password_reset` link rows exist.
