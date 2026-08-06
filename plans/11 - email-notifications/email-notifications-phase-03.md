## Notes for future plans (from phase 2)

- **`job.payload` is the full `render()` context, not a pre-rendered subject/text/html
  blob.** `build_message` calls `render(job.kind, job.payload)` directly. Any phase that
  enqueues a job must build a payload matching the per-kind contract in
  `mail/render.py`'s `_ACTION_URLS`/`_ACTION_TEXTS`/`_SUBJECTS` registries: `nudge` needs
  `display_name, weekday, question, prompt_id, steward` (+ optional `steward_phone`,
  `unsubscribe_url`); `digest` needs `display_name, items, steward` (+ same optionals,
  `items` is `list[{title, url, journaler, written_on}]`); `answered` needs `display_name,
  journaler, question, entry_id, steward` (+ same optionals); `link` needs `purpose
  ("claim"|"invite"), journaler, claim_url, steward` — **no** `display_name` or
  `unsubscribe_url` (the link templates override the footer block to empty; a
  transactional claim/invite mail has nothing to unsubscribe from).
- **`unsubscribe_url` is read straight off `job.payload`, not derived by the worker or
  `render()`.** Whatever enqueues a nudge/digest/answered job must pre-build it via
  `mail.links.unsubscribe_url(raw_token, kind)` and put the finished URL string in the
  payload under that key — the same pattern `claim_url` already uses for link mail. This
  phase (3) is presumably where that raw token gets minted; there is no other seam that
  produces it today.
- **Optional context keys must use `{% if key is defined and key %}` in templates, never
  a bare `{% if key %}`.** The Jinja `Environment` uses `StrictUndefined`, which raises on
  `__bool__` too — a bare truthiness check on a key a caller genuinely omitted (not just
  `None`) raises `UndefinedError` instead of falling through. Only the `is defined` test is
  exempt. This bit the phase-2 implementation once during testing; keep it in mind for any
  new optional key phase 3 adds to the footer or elsewhere.

# Plan: Email & Notifications — Phase 3: Preferences & Unsubscribe

## Phase Context

Phase 3 of 7. Phases 1 and 2 built a queue that can send a rendered message to anybody with an
address on file — with no way for that person to say "not this kind" and no way to stop without
signing in. This phase adds the three per-person toggles (nudges, digests, follow-up notices), the
hashed unsubscribe token, the send-time preference gate in the worker, and the two API surfaces:
an authenticated `GET/PATCH /api/me/notifications` and an **unauthenticated** `POST /api/unsubscribe`.

No producer enqueues anything yet — phases 4 and 5 do that. This phase exists first so no mail can
ever be sent that a person cannot stop.

Run this after `email-notifications-phase-01.md` (phase 2 may be done in either order, but the
worker edit in Step 5 assumes phase 2's `build_message`). Strategy index:
`plans/11 - email-notifications/strategy-email-notifications.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| `Person` model to extend | `backend/src/evertold/models/people.py:14` |
| Token minting entropy + the deliberate single-error rule | `backend/src/evertold/auth/links.py` (`LINK_TOKEN_BYTES = 32`, `LinkUnusableError`) |
| Rate limiting for unauthenticated routes | `backend/src/evertold/auth/ratelimit.py`; usage at `backend/src/evertold/api/auth.py::_enforce_rate_limit` |
| Self-service PATCH precedent (`model_fields_set`, set-only semantics) | `backend/src/evertold/api/auth.py::patch_me` |
| Schema style + `normalize_optional_email` | `backend/src/evertold/api/schemas.py` |
| Router registration | `backend/src/evertold/api/__init__.py` |
| Additive-migration style | `backend/alembic/versions/c34b347640a4_add_person_phone.py` |
| Alembic head after phase 1 | `a1c7e4b90d31` (`add_email_queue_state`) |
| `build_message` seam with its `# phase 3: preference check goes here` marker | `backend/src/evertold/mail/worker.py` |
| Test fixtures + the rate-limiter reset autouse fixture | `backend/tests/conftest.py` |

## Approach

Three plain boolean columns on `person`, all defaulting to **true**. That sounds aggressive until
you notice `person.email` is null for nearly everybody: a default-on toggle on a person with no
address sends nothing, and it means the Steward typing an address into a Journaler's record gets
the behaviour they obviously intended without a second step. Defaulting off would make "I added
her email and nothing happened" the common case.

The unsubscribe token is a 32-byte `secrets.token_urlsafe` stored **in plaintext** in
`person.unsubscribe_token`, minted once and then stable forever. This is a deliberate departure
from `auth/links.py` and it needs justifying, because "claim/invite/device tokens are stored
hashed" is a project safety invariant:

- **The token must survive.** Somebody clicks the unsubscribe link in *last week's* digest. Hashed
  storage cannot return a raw token twice, so it forces either one-shot links (broken for the
  common case) or a row per mail sent (unbounded growth — 52 rows per person per year from the
  digest alone, plus a cleanup job).
- **It is not a credential in the sense the invariant means.** Claim, invite and device tokens all
  mint a *session*. This one mints nothing. Its entire power is to set one of three booleans to
  `False` — strictly less than the person can already do, and strictly *reducing*: there is no
  request shape that turns anything back on, and nothing it can read.
- It stays revocable by nulling the column, and it still rides in the URL **fragment** so it never
  reaches an access log or a `Referer` header.

Write that reasoning into the model docstring; a reader who knows the invariant will otherwise
read the column as a bug.

The gate lives in the worker's `build_message`, not at enqueue time. Same rule as everywhere else
in this codebase: a queued row records that something happened; whether it may still be delivered
is re-decided at send time, so flipping a toggle stops mail that was already queued.

Considered and rejected: a `notification_pref` child table (three fixed kinds, no extensibility
pressure, and a join on every send); a per-mail `unsubscribe_token` table (hashed and multi-use,
but unbounded and needing a purge job for no security gain over the analysis above); a signed/HMAC
stateless token (needs a new instance secret that must stay stable across restarts and container
rebuilds — real ops burden, and a leaked signing key is unrecoverable); requiring login to
unsubscribe (the brief forbids it, and an elder who cannot sign in is exactly who needs the button).

## Implementation Steps

### Step 1 — Migration: person notification preferences

**Model:** sonnet — additive `ADD COLUMN`s with server defaults, modelled line-for-line on the
`add_person_phone` migration, and covered by `test_migrations.py`.

Create `backend/alembic/versions/b8e2f5a71c04_add_person_notify_prefs.py`, `down_revision =
"a1c7e4b90d31"`.

```python
def upgrade() -> None:
    for column in ("notify_nudges", "notify_digest", "notify_answers"):
        op.add_column("person", sa.Column(column, sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("person", sa.Column("unsubscribe_token", sa.String(), nullable=True))
    op.create_index("ix_person_unsubscribe_token", "person", ["unsubscribe_token"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_person_unsubscribe_token", table_name="person")
    op.drop_column("person", "unsubscribe_token")
    for column in ("notify_answers", "notify_digest", "notify_nudges"):
        op.drop_column("person", column)
```

Docstring must record *why* the defaults are true: `person.email` is null for almost everybody, so
a default-on toggle changes nothing until an address exists, and "the Steward added her address and
nothing happened" is the failure mode default-off would create.

### Step 2 — Model

**Model:** sonnet — mechanical, mirrored from the migration, guarded by the drift test.

Modify `backend/src/evertold/models/people.py`, adding to `Person` after `password_hash`:

```python
    # Per-kind email toggles. Default true, which is only meaningful once `email` is set —
    # with no address nothing sends whatever these say. See the migration's docstring.
    notify_nudges: Mapped[bool] = mapped_column(nullable=False, default=True, server_default=sa.true())
    notify_digest: Mapped[bool] = mapped_column(nullable=False, default=True, server_default=sa.true())
    notify_answers: Mapped[bool] = mapped_column(nullable=False, default=True, server_default=sa.true())
    # The long-lived, multi-use opt-out token, minted lazily by `mail.prefs` and then stable.
    # Stored in PLAINTEXT, unlike every other token in this app — see the note below.
    unsubscribe_token: Mapped[str | None] = mapped_column(String, unique=True)
```

Its comment must carry the full justification, because a reader who knows the "tokens are stored
hashed" invariant will otherwise read this as a bug:

```python
    # Plaintext is deliberate. A hash cannot be turned back into a token, so hashed storage
    # forces either one-shot links — broken the moment somebody clicks last week's digest —
    # or a row per message sent. And unlike a claim, invite or device token, this one mints no
    # session and grants no read: its entire power is to set one of the three booleans above
    # to False, which is strictly less than its owner can already do and cannot be reversed
    # through this route. It still rides in the URL fragment, so it never reaches a log.
```

### Step 3 — Preferences module

**Model:** opus — the token boundary. A lookup that leaks which tokens exist, or one that matches
the NULL column shared by everyone without a token, is a silent security failure.

Create `backend/src/evertold/mail/prefs.py`:

```python
"""Who may be emailed what, and the login-free way to say "stop".

Two rules:

* **A toggle is checked at send time, never at enqueue time.** A queued job records that
  something happened; whether it may still be delivered is re-decided here, now — the same rule
  `notifications/service.py` is built on.
* **A person with no address is not a special case.** `may_send` returns False for them, so no
  caller anywhere has to remember to check, and the app stays fully usable with zero addresses.
"""

UNSUB_TOKEN_BYTES = 32

#: Email kind -> the `person` column that governs it. The single source of truth for the
#: mapping; the API, the unsubscribe route and `may_send` all read it rather than repeating it.
TOGGLE_BY_KIND: dict[str, str] = {
    "nudge": "notify_nudges",
    "digest": "notify_digest",
    "answered": "notify_answers",
}


class UnknownUnsubscribeTokenError(Exception):
    """The token is unknown — deliberately one case, like `LinkUnusableError`."""


def may_send(person: Person | None, kind: str) -> bool:
    """Whether this person may receive this kind of mail right now.

    `link` (claim/invite delivery) is transactional and has no toggle: it is sent because a
    Steward asked for it by hand, one recipient at a time, and there is nothing to opt out of.
    """
    if person is None or not person.email:
        return False
    column = TOGGLE_BY_KIND.get(kind)
    if column is None:
        return True
    return bool(getattr(person, column))


def ensure_unsubscribe_token(session: Session, person: Person) -> str:
    """This person's opt-out token — minted on first use, returned unchanged after that.

    Stable on purpose: an unsubscribe link has to still work in an email somebody opens weeks
    later. Rotating per message would silently break every older link in every older inbox,
    and the failure would be invisible until somebody complained they could not opt out.
    Commits only when it mints.
    """
    if person.unsubscribe_token is None:
        person.unsubscribe_token = secrets.token_urlsafe(UNSUB_TOKEN_BYTES)
        session.commit()
        logger.info("Minted an unsubscribe token for person %s", person.id)
    return person.unsubscribe_token


def person_by_unsubscribe_token(session: Session, raw_token: str) -> Person:
    """Resolve a token to a person, or raise `UnknownUnsubscribeTokenError`.

    Rejects an empty or whitespace-only token before touching the database. `unsubscribe_token`
    is NULL for most people and SQL never matches NULL by equality, so this is belt-and-braces
    rather than the only guard — but a blank token is a caller bug and deserves to fail loudly.

    One error for every failure, matching `auth/links.py::LinkUnusableError`: two messages
    would be two oracles for probing which tokens exist.
    """


def set_preference(session: Session, person: Person, kind: str, enabled: bool) -> None:
    """Flip one toggle. Unknown kinds raise ValueError. Commits."""


def all_preferences(person: Person) -> dict[str, bool]:
    """`{"nudge": bool, "digest": bool, "answered": bool}` — the API's shape."""
```

### Step 4 — API: authenticated preferences

**Model:** sonnet — a small router modelled directly on `api/auth.py::patch_me`, with tests.

Add schemas to `backend/src/evertold/api/schemas.py`:

```python
class NotificationPrefsOut(BaseModel):
    """What this person is set up to hear about. `email` is echoed so the settings screen can
    say "we'll write to sam@example.com" without a second request."""

    email: str | None
    nudge: bool
    digest: bool
    answered: bool


class NotificationPrefsPatch(BaseModel):
    """Set-only, like `MePatch`: an omitted key leaves that toggle alone."""

    nudge: bool | None = None
    digest: bool | None = None
    answered: bool | None = None
```

Create `backend/src/evertold/api/me.py`:

```python
router = APIRouter(prefix="/me", tags=["me"])


@router.get("/notifications")
def get_notification_prefs(current: CurrentPersonDep) -> NotificationPrefsOut: ...


@router.patch("/notifications")
def patch_notification_prefs(
    payload: NotificationPrefsPatch, current: CurrentPersonDep, db: DbDep
) -> NotificationPrefsOut:
    """Only sent keys change (`model_fields_set`), matching `PATCH /api/auth/me`."""
```

Register in `backend/src/evertold/api/__init__.py` after `auth_router`.

Note in the module docstring: the address itself is still edited through `PATCH /api/auth/me`,
which already exists and already backs the claim page's optional email capture — do **not** add a
second write path for it.

### Step 5 — API: unauthenticated unsubscribe

**Model:** opus — an unauthenticated, state-changing route. Rate limiting, the single error, and
the absence of any enumeration signal all have to be right.

Create `backend/src/evertold/api/unsubscribe.py`:

```python
"""Turning email off without signing in.

The only unauthenticated write in the app. Three things hold it safe:

* the token is 32 random bytes, stored hashed, and resolved by hash — guessing is not a
  strategy;
* every failure is the same failure, so the route is no oracle for which tokens exist;
* it can only ever flip a toggle to *off*. There is no state it can reach that a person could
  not reach themselves, and nothing it can read.
"""

router = APIRouter(tags=["unsubscribe"])


class UnsubscribeIn(BaseModel):
    token: str
    # Which toggle to flip. "all" turns off every kind at once — the honest reading of somebody
    # clicking "stop emailing me".
    kind: Literal["nudge", "digest", "answered", "all"]


class UnsubscribeOut(BaseModel):
    # Deliberately says nothing about who this was. The page shows warm confirmation copy and
    # nothing identifying: an email may be forwarded, and a stranger clicking the link must not
    # learn whose address it was.
    ok: bool


@router.post("/unsubscribe")
def unsubscribe(payload: UnsubscribeIn, request: Request, db: DbDep) -> UnsubscribeOut:
```

- `_enforce_rate_limit(request, "unsubscribe")` using the existing limiter, with a new
  `unsubscribe_attempts_per_hour: int = Field(default=30, ge=1, le=1000)` setting and matching
  `.env.example` entry (30 rather than 10: a mail client prefetching links must not lock a real
  person out).
- Resolves the token; on `UnknownUnsubscribeTokenError` returns **`{"ok": True}` with 200**, not
  404. Document why: a 404 tells a prober the token is wrong, and there is nothing useful to do
  with a failure anyway — the page's copy is the same either way. Log the rejection server-side at
  `info`.
- Flips one toggle, or all three for `"all"`.

Register the router in `backend/src/evertold/api/__init__.py`. Note it takes **no prefix**, so the
path is `/api/unsubscribe`.

### Step 6 — Gate the worker on preferences

**Model:** opus — the send-time gate; getting it wrong means mail a person explicitly turned off.

Modify `backend/src/evertold/mail/worker.py::build_message`, at the
`# phase 3: preference check goes here` marker:

```python
    if not may_send(person, job.kind):
        logger.info("Suppressing %s job %s: not permitted for person %s", job.kind, job.id, person.id)
        return None
```

Placed **after** the `person is None or not person.email` check it subsumes — leave both; `may_send`
covering the address case is what lets future callers stop repeating it, and the explicit early
return keeps the log message specific. Returning `None` marks the job sent-and-suppressed, which
phase 1 already implements.

### Step 7 — `.env.example`

**Model:** haiku — one documented key.

```
# Fixed-window limit on the unauthenticated unsubscribe route, per client address. Higher
# than the login limit on purpose: a mail client that prefetches links must not lock a real
# person out of turning their own email off.
EVERTOLD_UNSUBSCRIBE_ATTEMPTS_PER_HOUR=30
```

## Tests

New files `backend/tests/test_mail_prefs.py` and `backend/tests/test_unsubscribe_api.py`; extend
`backend/tests/test_auth_sessions.py`-style patterns for the authenticated route in a new
`backend/tests/test_me_notifications_api.py`. Fixtures: `db_session`, `client`, `app_db` from
`backend/tests/conftest.py`; `make_person`, `login_as`, `steward_client` from
`backend/tests/factories.py`. The autouse `_reset_rate_limiter` fixture already keeps the limiter
from bleeding between tests.

| Test | Setup | Expected |
|---|---|---|
| `test_defaults_are_all_on` | Fresh `make_person` | `notify_nudges`, `notify_digest`, `notify_answers` all True |
| `test_may_send_is_false_without_an_address` | Person with `email=None`, all toggles on | `may_send(person, "nudge")` is False |
| `test_may_send_is_false_when_the_toggle_is_off` | Address set, `notify_digest=False` | False for `"digest"`, True for `"nudge"` |
| `test_may_send_is_true_for_untoggled_kinds` | Address set | `may_send(person, "link")` is True |
| `test_may_send_is_false_for_none` | — | `may_send(None, "nudge")` is False |
| `test_token_is_minted_once_and_is_stable` | Call `ensure_unsubscribe_token` twice | Identical string both times; one `unsubscribe_token` value in the row |
| `test_token_is_high_entropy` | Mint for 50 people | 50 distinct tokens, each ≥ 40 chars |
| `test_token_resolves_back_to_the_person` | Mint, then resolve | Same person id |
| `test_unknown_token_raises_the_single_error` | Resolve `"nonsense"` | `UnknownUnsubscribeTokenError` |
| `test_blank_token_raises_before_querying` | Resolve `""` and `"   "` | `UnknownUnsubscribeTokenError` both times |
| `test_null_tokens_never_collide_or_match` | Three people, none with a token | No unique-index violation on insert; resolving any token still raises — a NULL column is never a match |
| `test_set_preference_rejects_an_unknown_kind` | `set_preference(..., "sms", False)` | `ValueError` |
| `test_get_prefs_returns_defaults` | Signed-in viewer | 200 with all three True and the person's `email` |
| `test_patch_prefs_is_set_only` | PATCH `{"digest": false}` | `digest` False, `nudge`/`answered` still True |
| `test_patch_prefs_requires_a_session` | No cookie | 401 |
| `test_unsubscribe_flips_one_toggle` | Minted token, `kind="digest"` | 200 `{"ok": true}`; person's `notify_digest` False, others unchanged |
| `test_unsubscribe_all_flips_every_toggle` | `kind="all"` | All three False |
| `test_unsubscribe_is_idempotent` | Same request twice | 200 both times; still False |
| `test_unsubscribe_needs_no_session` | No cookie at all | 200 |
| `test_unsubscribe_hides_an_unknown_token` | `token="nope"` | 200 `{"ok": true}`; **no** person changed; response body identical to the success case byte for byte |
| `test_unsubscribe_rejects_a_bad_kind` | `kind="everything"` | 422 (pydantic `Literal`) |
| `test_unsubscribe_is_rate_limited` | `EVERTOLD_UNSUBSCRIBE_ATTEMPTS_PER_HOUR=2`; three requests | Third is 429 |
| `test_unsubscribe_cannot_turn_anything_on` | Body with `kind="digest"` on a person whose `notify_digest` is already False | Still False; there is no request shape that sets True |
| `test_worker_suppresses_when_the_toggle_is_off` | Dev mailbox on; `notify_nudges=False`; one pending `nudge` job | No file written; job `status == sent`; `attempts == 1` |
| `test_worker_still_sends_link_mail_with_every_toggle_off` | All three toggles off; a `link` job | File **is** written |

## Verification

```powershell
uv run --directory backend pytest tests/test_mail_prefs.py tests/test_unsubscribe_api.py tests/test_me_notifications_api.py tests/test_mail_worker.py tests/test_migrations.py -x -q
uv run --directory backend pytest -q -n auto
uv run --directory backend ruff check src tests
```

Migration reversibility (safety invariant):

```powershell
uv run --directory backend alembic upgrade head
uv run --directory backend alembic downgrade -1
uv run --directory backend alembic upgrade head
```
