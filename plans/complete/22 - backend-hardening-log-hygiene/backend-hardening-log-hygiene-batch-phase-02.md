# Plan: Backend Hardening & Log-Hygiene Batch — Phase 2: Hashed Unsubscribe Token

## Phase Context

Phase 2 of 2. Phase 1 landed the log demotion, the `/api/*` `Cache-Control: no-store`
header, the datetime-adapter warning fix and the `X-Frame-Options` decision — none of which
touched the schema. This phase closes the last gap in the "every token is stored hashed"
invariant: `person.unsubscribe_token` (today the only plaintext credential in the database)
becomes `person.unsubscribe_token_hash`, with the raw token HMAC-derived from a lazily
minted data-volume secret so the same opt-out link keeps working in an email opened weeks
later.

Run this after `backend-hardening-log-hygiene-batch-phase-01.md` is complete and all its
tests pass. See `plans/strategy-backend-hardening-log-hygiene-batch.md` for the stack
decisions; do not restate them here.

Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

`auth/tokens.py::hash_token` exists so a database leak hands over no live credentials, and
every session, claim and invite token respects it. `person.unsubscribe_token` does not: it
is stored raw. The existing code documents that as deliberate, and the reasoning is sound —
a hash cannot be turned back into a token, so a hashed *random* token could never be
re-emitted in a later email, and `mail/prefs.py` is explicit that rotating per message
"would silently break every older link in every older inbox". The way out is to stop the
token being random: derive it as `HMAC-SHA256(secret, person.id)` from a secret the database
does not hold. It is then reproducible forever *and* the stored value is only a hash.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The one token hashing function | `from evertold.auth.tokens import hash_token` |
| Read-or-mint + atomic-write pattern to generalise | `backend/src/evertold/instance.py` (whole module) |
| Regression backstop for that generalisation | `backend/tests/test_instance_id.py` (14 tests, unchanged) |
| Token mint / lookup to rewrite | `backend/src/evertold/mail/prefs.py::ensure_unsubscribe_token`, `::person_by_unsubscribe_token` |
| Only caller of the mint | `backend/src/evertold/mail/context.py::_footer_context` (line 63) |
| Only caller of the lookup | `backend/src/evertold/api/unsubscribe.py::unsubscribe` (line 64) |
| Link builder (unchanged) | `backend/src/evertold/mail/links.py::unsubscribe_url` |
| Column + index to replace | `backend/src/evertold/models/people.py` (`__table_args__` line 19, column line 56) |
| Migration head to build on | `backend/alembic/versions/a4f21c7b9e03_add_entry_journal_created_index.py` (revision `a4f21c7b9e03`) |
| Additive-migration style to copy | `backend/alembic/versions/c34b347640a4_add_person_phone.py` |
| Model↔migration drift check (compares index *names*) | `backend/tests/test_migrations.py::test_migration_matches_metadata` |
| Documented-data-loss round-trip precedent | `backend/tests/test_migrations.py::test_removed_at_and_retired_at_do_not_survive_a_single_migration_round_trip` |
| Data dir setting | `get_settings().data_dir` |
| Fixtures | `backend/tests/conftest.py::db_session`, `::client`, `::app_db`, `::mailbox` |

## Approach

The token becomes `urlsafe_b64(HMAC-SHA256(secret, person.id))` with the padding stripped —
43 characters, the same shape and entropy as today's `secrets.token_urlsafe(32)`, so
`mail/links.py` and the frontend unsubscribe page need no change at all. The secret is 32
random bytes in a file on the data volume, minted on first use exactly the way
`instance.py` mints the instance id; rather than copy that module's double-checked lock and
Windows-safe write-then-replace, the logic is extracted once into `datadir_file.py` and both
callers use it. Because the derived token is deterministic, `ensure_unsubscribe_token` loses
its conditional-`UPDATE` race dance entirely: two concurrent callers now compute the same
bytes, so an unconditional write is safe and the common path (hash already stored) does no
write at all. The migration adds the hash column, backfills it from the plaintext one so
links already sitting in inboxes keep resolving, then drops the plaintext column and its
index.

## Implementation Steps

**Model profile:** 1 opus · 6 sonnet · 0 haiku — assumes `/implement-plan` runs on Sonnet;
the `opus` step escalates to a subagent.

### Step 1 — Extract the data-dir read-or-mint helper

**Model:** sonnet — a verbatim move guarded by 14 existing tests, with one binding subtlety
called out below.

Create `backend/src/evertold/datadir_file.py`:

```python
"""A small string persisted as its own file on the data volume, minted on first read.

Two things live this way — the install's identity (`instance.py`) and the unsubscribe HMAC
key (`mail/secret.py`) — and both need the same three careful behaviours: a double-checked
lock so concurrent first-callers settle on one value instead of racing, a write-then-replace
so a crash mid-write cannot leave a half-written value behind, and a length ceiling so a
corrupted or hand-edited file is re-minted rather than silently trusted.
"""

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile

logger = logging.getLogger(__name__)


class DataDirFile:
    """One named string file under the data directory.

    `label` appears in log lines. The value itself is never logged here — one of the two
    callers stores a secret. A caller that *wants* its value logged does it inside its own
    `mint` callable, which runs only for the thread that wins the mint.
    """

    def __init__(self, filename: str, *, max_len: int, label: str) -> None:
        self.filename = filename
        self.max_len = max_len
        self.label = label
        # Guards the mint-and-write below so concurrent first-callers settle on one value
        # instead of each minting their own and racing to have the last write win.
        self._mint_lock = threading.Lock()

    def path(self, data_dir: Path) -> Path:
        return data_dir / self.filename

    def _read_existing(self, path: Path) -> str:
        try:
            existing = path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            return ""
        return existing if len(existing) <= self.max_len else ""

    def read(self, data_dir: Path, mint: Callable[[], str]) -> str:
        """This file's value, created on first read.

        Not cached: `get_settings` is `lru_cache`d and the test suite repoints `data_dir`
        between tests, so a module-level cache would hand one test's value to the next.
        """
        path = self.path(data_dir)
        existing = self._read_existing(path)
        if existing:
            return existing

        with self._mint_lock:
            existing = self._read_existing(path)
            if existing:
                return existing
            if path.exists():
                logger.warning("Ignoring an unreadable %s; minting a new %s", path, self.label)
            minted = mint()
            path.parent.mkdir(parents=True, exist_ok=True)
            # Write-then-replace so a crash mid-write cannot leave a half-written value
            # behind. A unique-per-call tmp name (not a fixed `.tmp` suffix) so a concurrent
            # first-caller elsewhere never races this one on the same file: Windows denies
            # replace() over a file another thread still has open, unlike POSIX's
            # unconditionally-atomic rename.
            with NamedTemporaryFile(
                dir=path.parent, prefix=f"{path.name}.", suffix=".tmp", delete=False
            ) as f:
                tmp = Path(f.name)
                f.write(minted.encode("utf-8"))
            tmp.replace(path)
            return minted
```

Then rewrite `backend/src/evertold/instance.py` to delegate, keeping its module docstring
and its public names (`INSTANCE_ID_FILENAME`, `instance_id_path()`, `get_instance_id()`)
exactly as they are:

```python
INSTANCE_ID_FILENAME = "instance_id"

#: A UUID string and nothing else. A file this small that is not a UUID is a corrupted or
#: hand-edited file, and silently trusting it would let a stray byte become an archive's
#: identity — which the import conflict rule then compares against.
_MAX_INSTANCE_ID_LEN = 64

_file = DataDirFile(INSTANCE_ID_FILENAME, max_len=_MAX_INSTANCE_ID_LEN, label="instance id")


def instance_id_path() -> Path:
    return _file.path(get_settings().data_dir)


def _mint_instance_id() -> str:
    # Logged here rather than in DataDirFile: the *other* DataDirFile holds a secret, so
    # the helper never logs a value. This runs only for the thread that wins the mint.
    minted = new_id()
    logger.info("Minted instance id %s", minted)
    return minted


def get_instance_id() -> str:
    """This install's identifier, created on first read."""
    return _file.read(get_settings().data_dir, _mint_instance_id)
```

**Binding subtlety — this is the step's one real hazard.**
`tests/test_instance_id.py::test_concurrent_mints_from_many_threads_agree_on_one_id`
(line 193) does `monkeypatch.setattr(instance_module, "new_id", slow_new_id)`. That patch
only takes effect if `new_id` is resolved as a module global *at call time*. Calling it
inside `_mint_instance_id`, as above, preserves that. Binding `new_id` directly as the
`mint` argument at module import (`DataDirFile(..., mint=new_id)`) would capture the
original function and that test would hang or fail. Do not restructure it that way.

`tests/test_instance_id.py` must pass **unchanged** after this step. Two of its tests
(`test_concurrent_first_mints_...`, `test_replace_failure_leaves_an_orphaned_tmp_file`)
patch `Path.replace` globally, which still works because the helper calls
`tmp.replace(path)`. Do not switch to `os.replace`.

### Step 2 — The unsubscribe HMAC secret

**Model:** sonnet — a thin module over the Step 1 helper.

Create `backend/src/evertold/mail/secret.py`:

```python
"""The HMAC key behind every unsubscribe token.

A file on the data volume rather than a column or an env var. Not a column, because the
whole point is that a database leak — a Litestream replica, a checkpoint, an export
archive — carries no usable opt-out credential; a key stored beside the hashes would defeat
that. Not an env var, because it would sit in the same compose file on the same NAS (so it
buys no isolation) while adding a required deploy step that, if forgotten, silently breaks
every opt-out link in every inbox.

Minted on first use, so a Steward never configures anything. Losing it is survivable but
not free: a database-only restore into a fresh volume mints a new key, every derived token
changes, and unsubscribe links already sitting in inboxes stop working — `mail/prefs.py`
re-derives and rewrites each person's stored hash on their next email, so the app heals
itself. Keep the data volume in the backup set (docs/ops/BACKUPS.md).
"""

import logging
import secrets

from evertold.config import get_settings
from evertold.datadir_file import DataDirFile

logger = logging.getLogger(__name__)

UNSUBSCRIBE_SECRET_FILENAME = "unsubscribe_secret"

#: 32 bytes, `token_urlsafe`-encoded — the same key length SHA-256's block size wants.
UNSUBSCRIBE_SECRET_BYTES = 32

#: A `token_urlsafe(32)` string is 43 characters. Anything appreciably longer is a corrupted
#: or hand-edited file; re-mint rather than trust it. The ceiling is generous so a key a
#: future version chose to make longer still reads back.
_MAX_SECRET_LEN = 128

_file = DataDirFile(
    UNSUBSCRIBE_SECRET_FILENAME, max_len=_MAX_SECRET_LEN, label="unsubscribe secret"
)


def unsubscribe_secret_path() -> Path:
    return _file.path(get_settings().data_dir)


def _mint_secret() -> str:
    # Deliberately logs no value, and says nothing a log reader could use.
    logger.info("Minted a new unsubscribe secret")
    return secrets.token_urlsafe(UNSUBSCRIBE_SECRET_BYTES)


def get_unsubscribe_secret() -> bytes:
    """The HMAC key, created on first use. Never log the return value."""
    return _file.read(get_settings().data_dir, _mint_secret).encode("utf-8")
```

Add `from pathlib import Path` to the imports.

### Step 3 — Swap the column on the model

**Model:** sonnet — two lines, but the index name is compared byte-for-byte by
`test_migrations.py::test_migration_matches_metadata`.

In `backend/src/evertold/models/people.py`:

- `__table_args__` (line 19) becomes:
  ```python
  __table_args__ = (
      sa.Index("ix_person_unsubscribe_token_hash", "unsubscribe_token_hash", unique=True),
  )
  ```
  Keep the existing comment above it about matching the migration's `create_index` call
  exactly — it is now more load-bearing, not less.
- Replace the `unsubscribe_token` column (line 56) and its whole preceding comment block
  (the "Stored in PLAINTEXT…" paragraph, lines 47-55) with:

```python
    # The long-lived, multi-use opt-out token, stored **hashed** like every other token in
    # this app (`auth/tokens.py::hash_token`). The raw token is not random-per-person: it is
    # HMAC-SHA256(data-volume secret, person.id) — see `mail/secret.py` for why the key
    # lives off the database. That derivation is what lets `mail/prefs.py` re-emit the
    # *same* link in an email sent months later while the database only ever holds a hash;
    # a hashed random token could not be re-emitted at all, and rotating per message would
    # silently break every link in every older inbox.
    unsubscribe_token_hash: Mapped[str | None] = mapped_column(String)
```

### Step 4 — Migration: add, backfill, drop

**Model:** sonnet — additive-then-destructive, but every clause is specified here and
`test_migrations.py`'s round-trip tests are the backstop.

Create `backend/alembic/versions/9c1e5b7a3d20_hash_person_unsubscribe_token.py`:

```python
"""hash person unsubscribe token

`person.unsubscribe_token` held the raw opt-out token — the last plaintext credential in the
schema. It becomes `person.unsubscribe_token_hash`, holding `sha256(raw)` like every other
token in this app.

The backfill hashes each existing plaintext token, so an unsubscribe link already sitting in
somebody's inbox still resolves after the upgrade: the route hashes what it is given and
compares. That link keeps working until that person's next email, which carries the
HMAC-derived token (`mail/prefs.py`) and overwrites the stored hash.

Reversible in schema, not in data: `downgrade()` restores the plaintext column but cannot
turn a hash back into a token, so downgraded rows have NULL there and the old code would
mint a fresh random token on the next email. Covered by
`tests/test_migrations.py::test_unsubscribe_token_does_not_survive_a_migration_round_trip`,
in the same spirit as the existing `removed_at`/`retired_at` round-trip test.

`hashlib` is used directly rather than importing `evertold.auth.tokens.hash_token`: a
migration must keep meaning the same thing years from now even if application code changes
its hashing.

Revision ID: 9c1e5b7a3d20
Revises: a4f21c7b9e03
Create Date: 2026-08-27 00:00:00.000000

"""

import hashlib
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "9c1e5b7a3d20"
down_revision: str | Sequence[str] | None = "a4f21c7b9e03"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("person", sa.Column("unsubscribe_token_hash", sa.String(), nullable=True))

    bind = op.get_bind()
    rows = bind.execute(
        sa.text("SELECT id, unsubscribe_token FROM person WHERE unsubscribe_token IS NOT NULL")
    ).fetchall()
    for person_id, raw in rows:
        bind.execute(
            sa.text("UPDATE person SET unsubscribe_token_hash = :h WHERE id = :id"),
            {"h": hashlib.sha256(raw.encode("utf-8")).hexdigest(), "id": person_id},
        )

    # The index has to go before the column: SQLite refuses to drop a column an index
    # still references.
    op.drop_index("ix_person_unsubscribe_token", table_name="person")
    op.drop_column("person", "unsubscribe_token")
    op.create_index(
        "ix_person_unsubscribe_token_hash", "person", ["unsubscribe_token_hash"], unique=True
    )


def downgrade() -> None:
    op.drop_index("ix_person_unsubscribe_token_hash", table_name="person")
    op.drop_column("person", "unsubscribe_token_hash")
    op.add_column("person", sa.Column("unsubscribe_token", sa.String(), nullable=True))
    op.create_index("ix_person_unsubscribe_token", "person", ["unsubscribe_token"], unique=True)
```

Confirm `a4f21c7b9e03` is still head before writing this (`uv run alembic heads` from
`backend/`); if a later migration landed, chain onto that one instead.

### Step 5 — Derive, hash, and look up the token

**Model:** opus — this is the step that carries the silent-failure invariant. Getting it
subtly wrong (rotating the token, hashing the wrong value, committing on every email) breaks
links in already-sent mail, and nothing in the app would report it.

**Self-contained context for this step.** Edit exactly one file:
`c:\Users\localuser\dev\evertold\backend\src\evertold\mail\prefs.py`. It currently defines
`may_send`, `UNSUB_TOKEN_BYTES`, `TOGGLE_BY_KIND`, `UnknownUnsubscribeTokenError`,
`ensure_unsubscribe_token`, `person_by_unsubscribe_token`, `set_preference`,
`all_preferences`. Only the two token functions and the module's imports change; leave
`may_send`, `TOGGLE_BY_KIND`, `set_preference` and `all_preferences` byte-identical.

Facts you need and must not re-derive:

- `evertold.auth.tokens.hash_token(raw: str) -> str` returns `sha256(raw.utf-8).hexdigest()`.
- `evertold.mail.secret.get_unsubscribe_secret() -> bytes` (created in Step 2 of this plan)
  returns the HMAC key, minting it on first use.
- `Person.unsubscribe_token_hash: Mapped[str | None]` replaced `Person.unsubscribe_token`
  in Step 3. There is a `unique=True` index named `ix_person_unsubscribe_token_hash`.
- `Person.id` is a UUIDv7 string, `String(36)`, stable for the life of the row.
- The only caller of `ensure_unsubscribe_token` is
  `evertold/mail/context.py::_footer_context`, which passes the returned raw token to
  `evertold/mail/links.py::unsubscribe_url(raw_token, job.kind)`, which puts it in the
  URL **fragment**. The raw token must therefore never be logged.
- The only caller of `person_by_unsubscribe_token` is
  `evertold/api/unsubscribe.py::unsubscribe`, which catches
  `UnknownUnsubscribeTokenError` and answers 200 regardless — the route is deliberately no
  oracle for which tokens exist.

Changes:

1. Imports: drop `import secrets`; add `import base64`, `import hashlib`, `import hmac`, and
   `from evertold.auth.tokens import hash_token`, `from evertold.mail.secret import
   get_unsubscribe_secret`. Delete the now-unused `UNSUB_TOKEN_BYTES` constant (ruff F401 /
   an unused module constant will not flag it, so remove it deliberately).

2. Add the derivation, above `ensure_unsubscribe_token`:

```python
def derive_unsubscribe_token(person_id: str) -> str:
    """This person's opt-out token: HMAC-SHA256 of their id under the instance secret.

    Derived rather than random so it is reproducible forever. That is what makes hashed
    storage possible at all: a hashed *random* token could never be re-emitted, and an
    unsubscribe link has to still work in an email somebody opens weeks later. 43 urlsafe
    characters — the same shape and entropy `secrets.token_urlsafe(32)` produced before, so
    `mail/links.py` and the frontend unsubscribe page are unaffected.
    """
    mac = hmac.new(get_unsubscribe_secret(), person_id.encode("utf-8"), hashlib.sha256)
    return base64.urlsafe_b64encode(mac.digest()).rstrip(b"=").decode("ascii")
```

3. Replace `ensure_unsubscribe_token` wholesale with:

```python
def ensure_unsubscribe_token(session: Session, person: Person) -> str:
    """This person's opt-out token, with its hash recorded so the route can resolve it.

    The token is derived, not minted, so this is idempotent and — unlike the random-token
    version it replaces — needs no conditional `UPDATE ... WHERE ... IS NULL` race guard:
    two builders in the same tick (a nudge job and a digest job, say) compute identical
    bytes, so whichever write lands last lands the same value. The common path writes
    nothing at all.

    The write is also the self-heal. If the stored hash disagrees with the derived token —
    a row backfilled from the old plaintext column by migration 9c1e5b7a3d20, or a data
    volume restored without its `unsubscribe_secret` file — it is rewritten here, and this
    email's link works. The cost is that the person's *older* links stop working, which is
    the one-time price of the migration and is why `mail/secret.py` asks for the secret to
    be kept in the backup set.
    """
    raw = derive_unsubscribe_token(person.id)
    expected = hash_token(raw)
    if person.unsubscribe_token_hash == expected:
        return raw

    session.execute(
        sa.update(Person)
        .where(Person.id == person.id)
        .values(unsubscribe_token_hash=expected)
    )
    session.commit()
    person.unsubscribe_token_hash = expected
    # The person id, never the token or its hash.
    logger.info("Recorded the unsubscribe token hash for person %s", person.id)
    return raw
```

4. In `person_by_unsubscribe_token`, keep the blank-token guard, the single error message,
   and both `logger.info` lines exactly as they are. Change only the query and the
   docstring's second paragraph:

```python
    person = session.execute(
        sa.select(Person).where(Person.unsubscribe_token_hash == hash_token(raw_token))
    ).scalar_one_or_none()
```

   The docstring paragraph beginning "Rejects an empty or whitespace-only token" becomes:

```
    Rejects an empty or whitespace-only token before touching the database. Comparison is on
    `hash_token(raw)` against `unsubscribe_token_hash`, so nothing here ever holds a usable
    credential; `unsubscribe_token_hash` is NULL for anyone who has never been emailed and
    SQL never matches NULL by equality, so a blank token could not match anyway — but it is a
    caller bug and deserves to fail loudly rather than hash the empty string and miss.
```

Do not log `raw_token`, `raw`, `expected`, or the secret anywhere in this file.

### Step 6 — Tests

**Model:** sonnet — mostly rewriting existing assertions against the new derivation, plus
one new module. Every case is named in the Tests table below.

- `backend/tests/test_mail_prefs.py`: replace the mint/lookup tests. `from
  evertold.mail.prefs import derive_unsubscribe_token` is the oracle for what the raw token
  should be. Delete `test_ensure_unsubscribe_token_concurrent_mint_is_not_racy`'s premise
  and replace it with the determinism test named below — the conditional-UPDATE race it
  guarded no longer exists.
- `backend/tests/test_mail_context.py` lines 176-177 and 548, and
  `backend/tests/test_mail_asked.py` line 293: these assert
  `context["unsubscribe_url"].endswith(f"#{person.unsubscribe_token}")`. Change each to
  `endswith(f"#{derive_unsubscribe_token(person.id)}")` and, where the test asserted
  `person.unsubscribe_token is not None`, assert `person.unsubscribe_token_hash is not None`.
- New `backend/tests/test_unsubscribe_secret.py` for the secret file itself.
- `backend/tests/test_migrations.py`: add the two migration cases named below, following the
  file's existing `migrated_engine` fixture style.

### Step 7 — Documentation

**Model:** sonnet — short, but the ops consequences have to be stated correctly.

- `docs/ops/SECURITY.md`, §"Accepted advisories" (or the nearest token section): replace any
  wording that describes the unsubscribe token as plaintext. State that it is
  HMAC-SHA256(instance secret, person id), stored only as a SHA-256 hash, carried in the URL
  fragment so it never reaches a log, and that it can only set a boolean to `False`.
- `docs/ops/BACKUPS.md`: add a line to whatever enumerates what must be in the backup set —
  `<data_dir>/unsubscribe_secret` is not in the SQLite file, so a database-only restore
  (Litestream alone, or a checkpoint restore into a fresh volume) mints a new secret and
  invalidates unsubscribe links already in inboxes. The app self-heals on each person's next
  email; restic already covers the whole volume, so this is a note about DB-only restores,
  not a new backup job.
- `docs/ops/RESTORE-DRILL.md`: if the drill enumerates files to restore, add the secret there
  too. If it does not, leave it alone.
- `.env.example`: **no change** — the secret is deliberately not configurable.

## Tests

Shared fixtures: `backend/tests/conftest.py` (`db_session`, `client`, `app_db`, `mailbox`,
`instance`); person builders in `backend/tests/factories.py` (`make_person`).

| Test name | Setup | Expected result |
|---|---|---|
| `test_ensure_unsubscribe_token_is_stable_across_calls` (`test_mail_prefs.py`) | `ensure_unsubscribe_token(db_session, person)` twice | Both return the same string, and it equals `derive_unsubscribe_token(person.id)` |
| `test_ensure_unsubscribe_token_stores_only_a_hash` (`test_mail_prefs.py`) | Call once, then re-read the row | `person.unsubscribe_token_hash == hash_token(raw)`, and the raw token appears nowhere in `SELECT * FROM person` (assert `raw not in str(row)` for the fetched row) |
| `test_unsubscribe_tokens_differ_per_person` (`test_mail_prefs.py`) | Mint for 5 people via `make_person` | 5 distinct tokens and 5 distinct hashes |
| `test_ensure_unsubscribe_token_writes_nothing_when_already_recorded` (`test_mail_prefs.py`) | Call once; monkeypatch `Session.execute` to fail (or count `sa.update` calls via a `before_execute` event) then call again | Second call returns the token and issues no UPDATE — the common path is read-only |
| `test_concurrent_ensure_calls_agree_on_one_token` (`test_mail_prefs.py`) | Two threads calling `ensure_unsubscribe_token` for the same person on separate sessions | Both return the same token; exactly one hash is stored. Replaces the old conditional-UPDATE race test |
| `test_person_by_unsubscribe_token_resolves_the_derived_token` (`test_mail_prefs.py`) | Mint, then look up with the returned raw token | Returns the same person |
| `test_person_by_unsubscribe_token_rejects_the_stored_hash_itself` (`test_mail_prefs.py`) | Look up using `person.unsubscribe_token_hash` as the presented token | Raises `UnknownUnsubscribeTokenError` — a database leak's contents are not a usable credential |
| `test_person_by_unsubscribe_token_rejects_a_near_miss_token` (existing, adapt) | Case-flipped token, and token truncated by one char | Both raise `UnknownUnsubscribeTokenError` |
| `test_person_by_unsubscribe_token_rejects_blank` (existing, keep) | `""`, `"   "` | Raises `UnknownUnsubscribeTokenError` without querying |
| `test_token_changes_when_the_secret_changes` (`test_mail_prefs.py`) | Mint; delete `<data_dir>/unsubscribe_secret`; mint again | A different token, a rewritten hash, and the *new* token resolves while the old one raises — the documented self-heal |
| `test_secret_is_created_on_first_read` (`test_unsubscribe_secret.py`) | Fresh `EVERTOLD_DATA_DIR`, call `get_unsubscribe_secret()` | Returns bytes; `unsubscribe_secret_path()` now exists |
| `test_secret_is_stable_across_calls` (`test_unsubscribe_secret.py`) | Two calls | Identical bytes |
| `test_secret_replaces_an_oversized_file` (`test_unsubscribe_secret.py`) | Write 200 chars into the secret file, then call | A fresh secret is minted, and the 200-char value is not returned |
| `test_secret_is_never_logged` (`test_unsubscribe_secret.py`) | `caplog.at_level(logging.DEBUG)` around a first-read mint | No record's `getMessage()` contains the returned secret. Mirrors `tests/test_logging_redaction.py`'s approach |
| `test_migration_backfills_unsubscribe_token_hash` (`test_migrations.py`) | Downgrade to `a4f21c7b9e03`, INSERT a person with a known plaintext `unsubscribe_token`, upgrade to head | `unsubscribe_token_hash == sha256(plaintext).hexdigest()` and the `unsubscribe_token` column no longer exists |
| `test_unsubscribe_token_does_not_survive_a_migration_round_trip` (`test_migrations.py`) | Upgrade→downgrade→upgrade with a person row present | Round-trips structurally; `unsubscribe_token_hash` is NULL afterwards. Documents the lossy direction, mirroring `test_removed_at_and_retired_at_do_not_survive_a_single_migration_round_trip` |
| `test_migration_matches_metadata` (existing, must stay green) | — | The `ix_person_unsubscribe_token_hash` name in `models/people.py` matches the migration's `create_index` exactly |
| `test_unsubscribe_route_still_flips_a_toggle` (`test_unsubscribe_api.py` if present, else `test_mail_prefs.py`) | Mint a token, `POST /api/unsubscribe` with `{"token": raw, "kind": "all"}` | 200, `{"ok": true}`, and all four `notify_*` columns are False |
| `test_instance_id_*` (existing, `test_instance_id.py`) | Unchanged | All 14 still pass after the Step 1 extraction — in particular `test_concurrent_mints_from_many_threads_agree_on_one_id`, which patches `evertold.instance.new_id` |

## Verification

```
cd backend
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest tests/test_instance_id.py tests/test_unsubscribe_secret.py tests/test_mail_prefs.py tests/test_mail_context.py tests/test_mail_asked.py tests/test_migrations.py -q
uv run pytest tests -q -n auto
```

Zero warnings in the full run (the `filterwarnings` pin from Phase 1 stays in force).

Then confirm the migration on a real database rather than a fixture one:

```
cd backend
cp ../data/evertold.db /tmp/evertold-premigrate.db     # the invariant: back up before migrating
uv run alembic upgrade head
uv run python -c "import sqlite3,sys; c=sqlite3.connect('../data/evertold.db'); print([r[1] for r in c.execute('PRAGMA table_info(person)')])"
```

`unsubscribe_token_hash` must be present and `unsubscribe_token` absent. Then run the
end-to-end stability smoke from
`plans/strategy-backend-hardening-log-hygiene-batch.md` §"End-to-End Verification": two
emails to the same person must carry an identical `#`-fragment token, and neither raw value
may appear anywhere in the `person` table.
