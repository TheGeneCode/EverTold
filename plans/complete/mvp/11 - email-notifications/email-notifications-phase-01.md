# Plan: Email & Notifications — Phase 1: Transport & Queue

## Phase Context

Phase 1 of 7. Nothing email-related exists yet beyond the bare `EmailJob` table (id, person_id,
kind, payload, due_at, sent_at, error) that phase 2's schema migration created and nobody writes.
This phase makes mail *deliverable*: configuration, queue state on `email_job`, a pluggable
transport (real SMTP / dev file mailbox / disabled), a worker that retries with backoff and
dead-letters, and a second APScheduler job alongside the cadence one. No email is *composed*
here — `render()` arrives in phase 2, so the worker sends a placeholder-free payload built by
its caller.

Run this first. Strategy index: `plans/11 - email-notifications/strategy-email-notifications.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Settings pattern (`Field(ge=, le=)` bounds, `@property`, validators) | `backend/src/evertold/config.py` |
| `EmailJob` model to extend | `backend/src/evertold/models/misc.py:82` |
| `enum_type`, `UTCDateTime`, `utcnow`, `new_id` | `backend/src/evertold/models/base.py` |
| Additive-migration style + reversible `downgrade()` | `backend/alembic/versions/c34b347640a4_add_person_phone.py` |
| Current alembic head to chain from | `f3a9c1d84b27` (`add_prompt_fanout_provenance`) |
| Scheduler-job pattern (own session, never lets an exception escape) | `backend/src/evertold/main.py::_cadence_job`, `_lifespan` |
| Effect-job pattern (takes `Session` + injected `now`) | `backend/src/evertold/jobs/cadence.py::run_cadence_tick` |
| Flag-gated dev-only surface precedent | `EVERTOLD_DEV_SEED` in `config.py` + `main.py::_lifespan` |
| Router registration | `backend/src/evertold/api/__init__.py` |
| Test fixtures (`db_session`, `client`, `app_db`) and the autouse scheduler-disable | `backend/tests/conftest.py` |
| Person factory | `backend/tests/factories.py::make_person` |

## Approach

The queue is deliberately boring: `email_job` gains `status`, `attempts`, `dedupe_key` and
`updated_at`, and **reuses the existing `due_at` as the next-attempt time** so backoff is just
"push `due_at` out" and the worker's due-query never changes shape. `dedupe_key` carries a UNIQUE
index, which is what makes "one nudge per prompt per person" a database fact rather than a
convention — `enqueue()` catches `IntegrityError` and returns the existing row.

Transport is a `Protocol` with three implementations chosen once by `get_transport()`:
`SmtpTransport` when `EVERTOLD_SMTP_HOST` is set, `FileMailboxTransport` when
`EVERTOLD_DEV_MAILBOX=1`, and `None` otherwise — and `None` means `enqueue()` is a *no-op*, not
an error, because a family running with no SMTP at all must never accumulate dead letters.

Claiming is a conditional `UPDATE ... WHERE id = ? AND status = 'pending' AND sent_at IS NULL`
that increments `attempts` **before** the send attempt. A crash mid-send therefore burns an
attempt rather than looping forever, and a second worker (or an admin "retry now") gets
`rowcount == 0` and skips the row. This is the same shape as `auth/links.py::redeem_link`, and
it is the reason phase 4 can safely make sends idempotent per job.

Considered and rejected: a separate `next_attempt_at` column (two clocks to keep in sync for no
gain); an in-memory queue (loses everything on container restart, and the brief names the table);
`aiosmtplib` (the app's job layer is thread-based and synchronous throughout).

## Implementation Steps

### Step 1 — Settings

**Model:** sonnet — additive, fully specified, and `test_config.py` already guards this file.

Modify `backend/src/evertold/config.py`. Add to `Settings`, after `cadence_tick_minutes`:

```python
    # --- Email ---------------------------------------------------------------
    # Master switch. Off means nothing is ever enqueued or sent; every screen and
    # flow still works, which is the "usable with zero addresses" invariant.
    mail_enabled: bool = True
    # Provider-agnostic SMTP relay. With no host set and the dev mailbox off, there is
    # no transport and `mail.queue.enqueue` becomes a logged no-op.
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: str | None = None
    # STARTTLS on an already-open connection (587). Mutually exclusive with smtp_use_ssl.
    smtp_use_tls: bool = True
    # Implicit TLS from the first byte (465).
    smtp_use_ssl: bool = False
    smtp_timeout_seconds: int = Field(default=15, ge=1, le=300)
    mail_from: str = "evertold@localhost"
    mail_from_name: str = "Evertold"
    # Dev only: write each message to data/dev-mail/ instead of talking to a relay.
    dev_mailbox: bool = False
    # Dev only: mount GET /api/dev/mailbox so Playwright can read that directory.
    # NEVER enable in production — it exposes every link the app has ever emailed.
    dev_mailbox_api: bool = False
    email_tick_minutes: int = Field(default=5, ge=1, le=1440)
    # Attempts include the first try. 5 attempts at a 5-minute base is ~2.5 hours of
    # retrying before a job dead-letters into the admin screen.
    email_max_attempts: int = Field(default=5, ge=1, le=20)
    email_backoff_base_minutes: int = Field(default=5, ge=1, le=1440)
    email_batch_size: int = Field(default=20, ge=1, le=500)

    @property
    def dev_mailbox_dir(self) -> Path:
        return self.data_dir / "dev-mail"
```

Add a validator directly below `_blank_static_dir_is_unset`:

```python
    @field_validator("smtp_use_ssl")
    @classmethod
    def _ssl_and_starttls_are_exclusive(cls, value: bool, info: ValidationInfo) -> bool:
        """Refuse the one SMTP misconfiguration that fails *late*.

        Implicit TLS plus STARTTLS is not a slow path or a warning — the relay rejects the
        second handshake and every nudge dead-letters hours later. Caught at boot instead.
        """
        if value and info.data.get("smtp_use_tls", True):
            raise ValueError("Set EVERTOLD_SMTP_USE_TLS=0 when using EVERTOLD_SMTP_USE_SSL=1.")
        return value
```

Import `ValidationInfo` from `pydantic` alongside `Field, field_validator`.

### Step 2 — Migration: email_job queue state

**Model:** opus — SQLite `ADD COLUMN` cannot add a NOT NULL column without a server default, and
a UNIQUE index over a nullable column has to be reasoned about; getting this wrong corrupts a
table that must stay reversible.

Create `backend/alembic/versions/a1c7e4b90d31_add_email_queue_state.py`:

```python
"""add email_job queue state

Additive columns plus one unique index. `status` and `attempts` carry server defaults so the
existing (empty in every real instance, but not assumed so) table can take NOT NULL columns in a
plain ADD COLUMN — SQLite has no other way to do it, and a table rebuild would be a far bigger
risk against the "migrations must be reversible" invariant.

`dedupe_key` stays nullable: the unique index then constrains only rows that set one, so an
ad-hoc job with no natural idempotency key is still insertable. SQLite treats NULLs as distinct
in a UNIQUE index, which is exactly the behaviour wanted here.

Revision ID: a1c7e4b90d31
Revises: f3a9c1d84b27
Create Date: 2026-08-06 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a1c7e4b90d31"
down_revision: str | Sequence[str] | None = "f3a9c1d84b27"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "email_job",
        sa.Column("status", sa.String(), nullable=False, server_default="pending"),
    )
    op.add_column("email_job", sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("email_job", sa.Column("dedupe_key", sa.String(), nullable=True))
    op.add_column("email_job", sa.Column("updated_at", sa.DateTime(), nullable=True))
    op.create_index("ix_email_job_dedupe_key", "email_job", ["dedupe_key"], unique=True)
    # The worker's only hot query: "pending and due, oldest first".
    op.create_index("ix_email_job_status_due_at", "email_job", ["status", "due_at"])


def downgrade() -> None:
    op.drop_index("ix_email_job_status_due_at", table_name="email_job")
    op.drop_index("ix_email_job_dedupe_key", table_name="email_job")
    op.drop_column("email_job", "updated_at")
    op.drop_column("email_job", "dedupe_key")
    op.drop_column("email_job", "attempts")
    op.drop_column("email_job", "status")
```

### Step 3 — Model

**Model:** sonnet — a mechanical field addition mirrored from the migration, guarded by
`test_migrations.py` (model↔migration drift check) and `test_models.py`.

Modify `backend/src/evertold/models/misc.py`. Add the enum above `class EmailJob` and the columns
inside it:

```python
class EmailJobStatus(StrEnum):
    """Where a queued message is in its life.

    There is no `sending` state: the app is a single container with one worker thread, and the
    claim is a conditional UPDATE that bumps `attempts` before the send. A crash mid-send leaves
    the row `pending` with an attempt spent, which is the behaviour wanted — it retries once
    fewer rather than forever.
    """

    pending = "pending"
    sent = "sent"
    dead = "dead"
```

```python
class EmailJob(Base):
    __tablename__ = "email_job"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    person_id: Mapped[str] = mapped_column(ForeignKey("person.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(sa.JSON, nullable=False, default=dict)
    # Doubles as the next-attempt time: backoff pushes this out rather than adding a
    # second clock the worker's due-query would have to keep in sync.
    due_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    error: Mapped[str | None] = mapped_column(String)
    status: Mapped[EmailJobStatus] = mapped_column(
        enum_type(EmailJobStatus),
        nullable=False,
        default=EmailJobStatus.pending,
        server_default=EmailJobStatus.pending.value,
        index=True,
    )
    attempts: Mapped[int] = mapped_column(nullable=False, default=0, server_default="0")
    # Natural idempotency key, e.g. "nudge:<prompt_id>:<person_id>". UNIQUE, so "one nudge
    # per question per person" is a database fact rather than a caller's good intention.
    # Nullable: an ad-hoc job with no natural key is still insertable (SQLite treats NULLs
    # as distinct in a unique index).
    dedupe_key: Mapped[str | None] = mapped_column(String, unique=True)
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
```

Export `EmailJobStatus` from `backend/src/evertold/models/__init__.py` (import line + `__all__`,
alphabetical).

### Step 4 — Transport

**Model:** sonnet — a new file with a named analogous pattern, and `test_mail_transport.py`
covers every branch.

Create `backend/src/evertold/mail/__init__.py` (empty for now — phase 2 adds re-exports) and
`backend/src/evertold/mail/transport.py`:

```python
"""How a message leaves the building: a real relay, a file on disk, or nowhere at all.

Named `evertold.mail` rather than `evertold.email` on purpose — the latter sits one attribute
lookup away from the stdlib `email` package that `EmailMessage` comes from, and confusing the
two is a debugging session nobody needs.
"""
```

Contents:

- `@dataclass(frozen=True) class OutgoingMessage`: `to: str`, `subject: str`, `text: str`,
  `html: str`, `headers: dict[str, str] = field(default_factory=dict)`.
- `class TransportError(Exception)` — "the relay would not take it *this time*". The worker
  treats it as retryable; anything else propagates and is treated the same way but logged as
  unexpected.
- `class Transport(Protocol)` with `def send(self, message: OutgoingMessage) -> None: ...`.
- `def _build_mime(message: OutgoingMessage, *, from_addr: str, from_name: str) -> EmailMessage`
  — `EmailMessage()`, `set_content(message.text)`, `add_alternative(message.html, subtype="html")`
  (that ordering produces `multipart/alternative` with text first, which is what every client
  expects), `msg["Subject"]`, `msg["From"] = formataddr((from_name, from_addr))`, `msg["To"]`,
  then `msg[key] = value` for each extra header.
- `class SmtpTransport`: holds the resolved settings. `send()` opens
  `smtplib.SMTP_SSL(host, port, timeout=...)` when `use_ssl` else `smtplib.SMTP(...)` followed by
  `starttls()` when `use_tls`; logs in when a username is set; `send_message(...)`. Wrap
  `smtplib.SMTPException` and `OSError` in `TransportError` — a DNS failure or a refused
  connection is an `OSError`, not an `SMTPException`, and letting it through unwrapped would make
  the worker's retry path depend on which failure happened.
- `class FileMailboxTransport`: `__init__(self, directory: Path)`. `send()` `mkdir(parents=True,
  exist_ok=True)` then writes
  `f"{utcnow():%Y%m%dT%H%M%S%f}-{new_id()[:8]}.json"` containing
  `{"to", "subject", "text", "html", "headers", "written_at"}` with
  `json.dumps(..., indent=2)`, `encoding="utf-8"`. Also `logger.info("Dev mailbox wrote %s", path)`.
- `def get_transport(settings: Settings | None = None) -> Transport | None` — returns `None` when
  `not settings.mail_enabled`; `FileMailboxTransport(settings.dev_mailbox_dir)` when
  `settings.dev_mailbox`; `SmtpTransport(...)` when `settings.smtp_host`; otherwise `None` with a
  single `logger.info("No mail transport configured; email is off")`.

### Step 5 — Queue

**Model:** opus — the claim is a check-then-act race and the enqueue path depends on
`IntegrityError` semantics under an open transaction; both fail silently if written casually.

Create `backend/src/evertold/mail/queue.py`:

```python
def enqueue(
    session: Session,
    *,
    person_id: str,
    kind: str,
    payload: dict[str, Any],
    dedupe_key: str | None = None,
    due_at: datetime | None = None,
) -> EmailJob | None:
```

- Returns `None` immediately when `get_transport()` is `None` — no transport means no queue, so a
  family with no SMTP never grows a backlog. Log at debug, not warning: this is the normal state
  for an instance that has chosen not to use email.
- Builds `EmailJob(person_id=..., kind=..., payload=..., due_at=due_at or utcnow(),
  dedupe_key=dedupe_key, status=EmailJobStatus.pending, updated_at=utcnow())`, `session.add`,
  then `session.commit()`.
- Wraps the commit in `try/except IntegrityError`: on conflict, `session.rollback()`, re-select by
  `dedupe_key` and return the existing row. **Do not** inspect the exception message to decide
  whether it was the dedupe index — re-selecting and returning what is actually there is both
  simpler and correct under any constraint.

```python
def claim(session: Session, job_id: str, *, now: datetime | None = None) -> EmailJob | None:
```

- Conditional `sa.update(EmailJob).where(EmailJob.id == job_id, EmailJob.status ==
  EmailJobStatus.pending, EmailJob.sent_at.is_(None)).values(attempts=EmailJob.attempts + 1,
  updated_at=now)`. If `result.rowcount != 1`, `session.rollback()` and return `None` — somebody
  else has it. Otherwise `session.commit()` and return the refreshed row.
- Docstring must say: the attempt is spent *before* the send, so a crash mid-send costs one
  attempt rather than looping; and `rowcount == 0` is the whole concurrency story.

```python
def due_job_ids(session: Session, *, now: datetime, limit: int) -> list[str]:
```

- `select(EmailJob.id).where(status == pending, due_at <= now).order_by(due_at, id).limit(limit)`.
  Returns ids, not rows: the row is re-read under `claim`, so a stale copy can never be sent.

```python
def mark_sent(session: Session, job: EmailJob, *, now: datetime) -> None:
```

- `status = sent`, `sent_at = now`, `error = None`, `updated_at = now`, commit.

```python
def mark_failed(session: Session, job: EmailJob, *, error: str, now: datetime) -> None:
```

- Truncate `error` to 500 chars (a relay's 5xx body can be long, and the admin screen shows it).
- If `job.attempts >= settings.email_max_attempts`: `status = dead`, log at `warning` with the
  job id, kind and person id. Otherwise: `status` stays `pending` and
  `due_at = now + timedelta(minutes=base * 2 ** (job.attempts - 1))`, capped at 24 hours.
  `attempts` is already incremented by `claim`, so the first failure (attempts == 1) waits
  `base * 2**0` = one base interval.
- `updated_at = now`, commit.

```python
def dead_letters(session: Session, *, limit: int = 100) -> Sequence[EmailJob]:
def recent(session: Session, *, limit: int = 100) -> Sequence[EmailJob]:
def revive(session: Session, job_id: str, *, now: datetime | None = None) -> EmailJob | None:
```

- `dead_letters` — `status == dead`, newest `updated_at` first. `recent` — every status, newest
  first, for the admin screen. `revive` — flips a dead job back to `pending` with
  `attempts = 0`, `due_at = now`, `error = None`; returns `None` if the job is not dead. Phase 6
  is its only caller; it lands here so the queue owns every state transition.

### Step 6 — Worker + scheduler wiring

**Model:** opus — a background thread that must never die, plus the render seam phase 2 fills in;
an exception escaping here silently stops all mail.

Create `backend/src/evertold/mail/worker.py`:

```python
def run_email_tick(session: Session, *, now: datetime | None = None) -> tuple[int, int]:
    """One sweep of the outbox. Returns (sent, failed)."""
```

- `now = now or utcnow()`; `settings = get_settings()`; `transport = get_transport(settings)`;
  return `(0, 0)` if `transport is None`.
- `for job_id in queue.due_job_ids(session, now=now, limit=settings.email_batch_size):`
  - `job = queue.claim(session, job_id, now=now)`; `continue` if `None`.
  - Inside `try`: `message = build_message(session, job)`. If it returns `None`, the job is no
    longer sendable (address cleared, toggle off, entry no longer visible) — call
    `queue.mark_sent(session, job, now=now)` and log "suppressed"; **do not** dead-letter it,
    because suppression is a correct outcome, not a failure. Otherwise `transport.send(message)`
    then `queue.mark_sent(...)`.
  - `except Exception as exc:` → `session.rollback()`, then re-fetch the job and
    `queue.mark_failed(session, job, error=f"{type(exc).__name__}: {exc}", now=now)`,
    `logger.exception(...)`. The loop continues — one bad recipient must not starve the batch,
    exactly as `jobs/cadence.py` protects one journal from another.
- `build_message(session, job) -> OutgoingMessage | None` lives in this module as a **stub for
  this phase**: it returns an `OutgoingMessage` built from `job.payload["subject"]`,
  `["text"]`, `["html"]` and the recipient's `person.email`, returning `None` when the person is
  missing or has no address. Its docstring says phase 2 replaces the body with
  `mail.render.render(job.kind, job.payload)` and phase 3 adds the preference check — keeping the
  seam explicit so later phases have one place to edit.

Modify `backend/src/evertold/main.py`:

- Add `from evertold.mail.worker import run_email_tick`.
- Add a module-level `_email_job()` immediately after `_cadence_job()`, copying its shape verbatim
  (own `session_scope()`, `except Exception: logger.exception(...)`).
- In `_lifespan`, after the cadence block, add:

```python
    if settings.mail_enabled:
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
        logger.info("Email worker scheduled (every %d min)", settings.email_tick_minutes)
```

  Note the two differences from the cadence job and say so in a comment: **no
  `next_run_time=utcnow()`** (a boot must not fire a burst of queued mail before the operator can
  intervene) and the scheduler object is shared rather than a second one. Move
  `scheduler.start()` to after both `add_job` blocks, guarded by `if scheduler is not None`.

- Because the shared scheduler now starts whenever *either* feature is on, the existing
  `if settings.cadence_enabled:` block must only `add_job`, not `start()`.

Add to `backend/tests/conftest.py`, beside `_disable_cadence_scheduler`:

```python
@pytest.fixture(autouse=True)
def _disable_email_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    """Same reason as the cadence scheduler: no real background thread inside a TestClient
    lifespan. `run_email_tick` is called directly (test_email_worker.py)."""
    monkeypatch.setenv("EVERTOLD_MAIL_ENABLED", "false")
```

Tests that *want* mail set `EVERTOLD_MAIL_ENABLED=1` plus `EVERTOLD_DEV_MAILBOX=1` themselves via
`monkeypatch` before requesting `db_session`.

### Step 7 — Dev mailbox read route

**Model:** sonnet — small, fully specified, and its gating is the one thing the tests check hard.

Create `backend/src/evertold/api/dev.py`:

```python
router = APIRouter(prefix="/dev", tags=["dev"])


@router.get("/mailbox")
def list_mailbox(limit: int = 50) -> list[dict[str, Any]]:
    """Every message the dev file mailbox has written, newest first.

    Mounted ONLY when EVERTOLD_DEV_MAILBOX_API=1 (see api/__init__.py). It hands out claim
    links, invite links and unsubscribe tokens in plaintext, so it is a credential dump by
    design — that is acceptable for a Playwright run against a throwaway database and
    acceptable nowhere else.
    """
```

Reads `get_settings().dev_mailbox_dir`, returns `[]` when it does not exist, sorts by filename
descending (the filename is a UTC timestamp prefix, so this is chronological), takes `limit`, and
returns each file's parsed JSON with an added `"file"` key. Skip and log any file that fails to
parse rather than 500-ing the whole listing.

In `backend/src/evertold/api/__init__.py`, register conditionally:

```python
# Dev-only and off by default: this route exposes every emailed link in plaintext.
if get_settings().dev_mailbox_api:
    from evertold.api.dev import router as dev_router

    logger.warning("EVERTOLD_DEV_MAILBOX_API is on — /api/dev/mailbox is exposed")
    api_router.include_router(dev_router)
```

Because `api_router` is built at import time and settings are `lru_cache`d, this is evaluated once
per process — matching how `conftest._app_client` clears the cache and re-imports `create_app`.
**Verify** during implementation that `evertold.api` is re-imported per test app; if it is not,
move the conditional inside `create_app()` and mount `dev_router` on `app` there instead.

### Step 8 — `.env.example` and docs

**Model:** haiku — pure documentation with no logic, fully specified below.

Append to `.env.example` (project rule: comment on the line *above* the key, never inline):

```
# Master switch for all outbound email. 0 means nothing is enqueued or sent; every screen
# and every flow still works. Email is optional per person and optional per instance.
EVERTOLD_MAIL_ENABLED=1

# Provider-agnostic SMTP relay. Leave EVERTOLD_SMTP_HOST unset to run with no email at all.
EVERTOLD_SMTP_HOST=
EVERTOLD_SMTP_PORT=587
EVERTOLD_SMTP_USERNAME=
EVERTOLD_SMTP_PASSWORD=

# STARTTLS on port 587. For implicit TLS on 465 set USE_TLS=0 and USE_SSL=1 — setting both
# is refused at boot rather than failing on every send hours later.
EVERTOLD_SMTP_USE_TLS=1
EVERTOLD_SMTP_USE_SSL=0
EVERTOLD_SMTP_TIMEOUT_SECONDS=15

# The envelope address family members will see and may reply to.
EVERTOLD_MAIL_FROM=evertold@example.com
EVERTOLD_MAIL_FROM_NAME=Evertold

# Dev only: write mail to data/dev-mail/*.json instead of contacting a relay.
EVERTOLD_DEV_MAILBOX=0

# Dev only: mount GET /api/dev/mailbox so the e2e suite can read that directory.
# NEVER enable in production — it serves every emailed link in plaintext.
EVERTOLD_DEV_MAILBOX_API=0

# How often the outbox worker wakes. Unlike the cadence job it does NOT run at boot, so a
# restart cannot flush a backlog before anyone can stop it.
EVERTOLD_EMAIL_TICK_MINUTES=5

# Attempts include the first try. Past this a job becomes a dead letter, visible to the
# Steward in admin, and is never retried automatically.
EVERTOLD_EMAIL_MAX_ATTEMPTS=5

# Exponential backoff base: attempt N waits base * 2^(N-1) minutes, capped at 24 hours.
EVERTOLD_EMAIL_BACKOFF_BASE_MINUTES=5

# How many jobs one tick will attempt.
EVERTOLD_EMAIL_BATCH_SIZE=20
```

Add a short "Email" subsection to `README.md` under the existing configuration notes: email is
optional, no address is ever required, unset `EVERTOLD_SMTP_HOST` = no email, and dead letters
appear in admin (phase 6).

## Tests

New file `backend/tests/test_mail_queue.py` and `backend/tests/test_mail_worker.py`. Fixtures come
from `backend/tests/conftest.py` (`db_session`); people from `backend/tests/factories.py`
(`make_person`). A module-local helper enables the dev mailbox:

```python
@pytest.fixture
def mailbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("EVERTOLD_MAIL_ENABLED", "true")
    monkeypatch.setenv("EVERTOLD_DEV_MAILBOX", "true")
    get_settings.cache_clear()
    yield tmp_path / "data" / "dev-mail"
    get_settings.cache_clear()
```

(request it *before* `db_session` so `EVERTOLD_DATA_DIR` is already set — assert the ordering in a
comment.)

| Test | Setup | Expected |
|---|---|---|
| `test_enqueue_is_a_no_op_without_a_transport` | Default settings (no SMTP, no dev mailbox) | Returns `None`; `email_job` has 0 rows |
| `test_enqueue_writes_a_pending_job` | `mailbox` on; enqueue kind `"nudge"` | Row with `status == pending`, `attempts == 0`, `due_at <= utcnow()` |
| `test_enqueue_is_idempotent_per_dedupe_key` | Enqueue twice with the same `dedupe_key` | Same `id` returned both times; exactly 1 row |
| `test_enqueue_allows_many_null_dedupe_keys` | Enqueue 3 jobs with `dedupe_key=None` | 3 rows — the unique index does not collapse NULLs |
| `test_claim_increments_attempts_and_is_exclusive` | One pending job; `claim` twice | First returns the job with `attempts == 1`; second returns `None` |
| `test_claim_refuses_a_sent_job` | Job with `status = sent` | Returns `None`; `attempts` unchanged |
| `test_due_job_ids_skips_future_jobs` | Two jobs, one `due_at = now + 1h` | Only the due id comes back |
| `test_mark_failed_backs_off_exponentially` | Claim + fail 3 times, `base = 5` | `due_at - now` is 5, then 10, then 20 minutes; `status` stays `pending` |
| `test_mark_failed_caps_backoff_at_24h` | `email_backoff_base_minutes = 1440`, attempts = 4 | `due_at - now == timedelta(hours=24)` |
| `test_mark_failed_dead_letters_at_max_attempts` | `email_max_attempts = 2`; fail twice | `status == dead`; `error` populated; `dead_letters()` returns it |
| `test_error_is_truncated` | Fail with a 5000-char message | Stored `error` is 500 chars |
| `test_revive_resets_a_dead_job` | A dead job | `status == pending`, `attempts == 0`, `error is None`, `due_at ~= now` |
| `test_revive_ignores_a_pending_job` | A pending job | Returns `None`; row unchanged |
| `test_worker_sends_and_marks_sent` | `mailbox` on; one job whose payload carries subject/text/html; person has an address | One `.json` file in the mailbox dir; job `status == sent`, `sent_at` set |
| `test_worker_sends_each_job_once` | Same job; run `run_email_tick` three times | Exactly one file; `attempts == 1` |
| `test_worker_suppresses_a_job_with_no_address` | Person's `email` is `None` | No file written; job `status == sent` (suppressed, **not** dead) |
| `test_worker_retries_a_transport_error` | Monkeypatch the transport's `send` to raise `TransportError` | No file; `status == pending`; `attempts == 1`; `due_at` in the future |
| `test_worker_survives_one_bad_job` | Two jobs, the first raising | Second one still sends; return value is `(1, 1)` |
| `test_worker_honours_the_batch_size` | 5 due jobs, `email_batch_size = 2` | 2 files after one tick |
| `test_worker_is_a_no_op_with_mail_disabled` | `EVERTOLD_MAIL_ENABLED=0`, one pending job | Returns `(0, 0)`; job untouched |

Extend `backend/tests/test_config.py`:

| Test | Setup | Expected |
|---|---|---|
| `test_ssl_and_starttls_together_are_refused` | `EVERTOLD_SMTP_USE_SSL=1`, `EVERTOLD_SMTP_USE_TLS=1` | `ValidationError` at `Settings()` construction |
| `test_dev_mailbox_dir_follows_data_dir` | `EVERTOLD_DATA_DIR=/tmp/x` | `settings.dev_mailbox_dir == Path("/tmp/x/dev-mail")` |

New `backend/tests/test_dev_mailbox_api.py`:

| Test | Setup | Expected |
|---|---|---|
| `test_mailbox_route_is_absent_by_default` | Plain `client` fixture | `GET /api/dev/mailbox` → 404 |
| `test_mailbox_route_lists_messages_when_enabled` | `EVERTOLD_DEV_MAILBOX_API=1`; two files written | 200 with 2 entries, newest first |
| `test_mailbox_route_skips_unparseable_files` | One good file, one containing `not json` | 200 with 1 entry |

`backend/tests/test_migrations.py` already checks model↔migration drift and needs no new case —
confirm it passes rather than adding one.

## Verification

```powershell
uv run --directory backend pytest tests/test_mail_queue.py tests/test_mail_worker.py tests/test_dev_mailbox_api.py tests/test_config.py tests/test_migrations.py tests/test_models.py -x -q
uv run --directory backend pytest -q -n auto
uv run --directory backend ruff check src tests
```

Manual smoke (proves the migration is reversible, per the safety invariant):

```powershell
uv run --directory backend alembic upgrade head
uv run --directory backend alembic downgrade -1
uv run --directory backend alembic upgrade head
```
