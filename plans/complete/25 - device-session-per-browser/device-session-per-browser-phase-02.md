# Plan: Layer A part 1 — schema + revoke provenance

## Phase Context

Phase 2 of 4. Phase 1 folded signed-out devices behind a disclosure and made `device_count`
count only devices somebody can use; it changed no behaviour on the server. This phase adds
the two columns Phase 3 needs and starts recording **why** each session was revoked — because
the reuse rule Phase 3 implements turns on that distinction and it cannot be reconstructed
after the fact.

Nothing observable changes for a user in this phase. That is deliberate: the migration lands,
gets verified reversible, and gets exercised by the whole existing suite before any route
reads the new columns.

Run after `device-session-per-browser-phase-01.md` is complete and green. See
`plans/device-session-per-browser/strategy-device-session-per-browser.md` for the whole
picture. Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan` —
it resumes from its checkpoint.

## Context

`BACKLOG.md` item 8's fix hinges on a decision the user took on 2026-09-04: a session revoked
because the person **signed themselves out** must be reused when that same browser signs back
in, while a session revoked by a Steward's deliberate "Sign this device out" must **not** be
resurrected — that record has to stay honest. `DeviceSession` currently records only
`revoked_at`, so the two are indistinguishable. This phase adds `revoked_reason`, plus the
`device_key_hash` column Phase 3 will match browsers on.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The model to extend | `backend/src/evertold/models/people.py:79-89` (`DeviceSession`) |
| Enum-column helper (TEXT + real CHECK) | `backend/src/evertold/models/base.py:33-45` (`enum_type`) |
| Enum-next-to-its-model precedent | `backend/src/evertold/models/people.py:91-95` (`LinkPurpose`) |
| Model re-exports | `backend/src/evertold/models/__init__.py` |
| Current head revision | `c59162d149e7` (`backend/alembic/versions/c59162d149e7_widen_linkpurpose_password_reset.py`) — the new migration's `down_revision` |
| Migration style: docstring that argues the reversibility case | `c59162d149e7_…` and `c34b347640a4_add_person_phone.py` |
| Why a batch rebuild of an FK **parent** is safe here | `backend/alembic/env.py:96-120` — the whole run is bracketed in `PRAGMA foreign_keys=OFF/ON`, with `_assert_no_fk_violations` (`env.py:36-61`) refusing to finish over dangling references |
| The function whose signature changes | `backend/src/evertold/auth/sessions.py:107-112` (`revoke_session`) |
| Test helpers that build `DeviceSession` rows directly | `backend/tests/factories.py:311+` (`login_as`), `backend/tests/test_admin_api.py:34` (`_second_device`) |

## Approach

Two nullable additive columns on `device_session`: `device_key_hash` (indexed, `String(64)` —
a SHA-256 hex digest, same shape as `token_hash`) and `revoked_reason` (an `enum_type`
column). Nullable is not a compromise, it is the truth: every row that predates this
migration was minted before browsers were ever handed a device key, and before anybody
recorded why a revoke happened.

`revoke_session` gains a **required keyword-only** `reason`, which is what forces all five
existing call sites to be visited and to state their intent, rather than letting a new call
site silently default to the most permissive value. It stays idempotent: re-revoking moves
neither `revoked_at` nor `revoked_reason`, so the *first* reason — the real one — survives a
later sweep (a Steward-revoked device caught in a subsequent `remove_person` keeps reading
`steward`, which is exactly what Phase 3's reuse rule must see).

The migration uses `op.batch_alter_table(..., recreate="always")`. A plain `ADD COLUMN`
cannot carry the enum's table-level CHECK on SQLite, and skipping the CHECK would drift the
database from model metadata — the drift `c59162d149e7`'s docstring already argues against.
Rebuilding a table that `sync_op` has a non-null FK to is safe here **only** because
`env.py::run_migrations_online` disables foreign keys for the whole run and then proves the
result with `PRAGMA foreign_key_check`; the migration must not add its own pragma bracket
(that duplication is exactly what `BACKLOG.md`'s closed item 8-from-the-earlier-pass removed).

## Implementation Steps

**Model profile:** 1 opus · 3 sonnet · 0 haiku

### Step 1 — `RevokeReason` and the two columns

**Model:** sonnet — additive model change with a named precedent two functions away.

`C:\Users\localuser\dev\evertold\backend\src\evertold\models\people.py`.

Add above `class DeviceSession` (line 79):

```python
class RevokeReason(StrEnum):
    """Why a `DeviceSession` was revoked. Recorded because it is not recoverable later.

    `auth/sessions.py::adopt_or_create_session` reads it: a browser signing back in reuses
    the row it left behind, but only when that row was revoked by something the person
    themself did. `steward` and `person_removed` are the Steward's deliberate acts and are
    never resurrected — the device list has to keep saying what the Steward actually did
    (user decision, 2026-09-04; `BACKLOG.md` item 8).
    """

    signed_out = "signed_out"  # the person used Sign out
    steward = "steward"  # a Steward's "Sign this device out"
    password_reset = "password_reset"  # the reset sweep in api/auth.py::reset_password
    claim_replaced = "claim_replaced"  # a claim redemption replaced this browser's session
    person_removed = "person_removed"  # people/service.py::remove_person swept every session
```

`StrEnum` is already imported at the top of this module (`LinkPurpose` uses it).

Inside `DeviceSession`, after `revoked_at` (line 88):

```python
    # SHA-256 of the raw device-key cookie this browser carries — the same hashed-at-rest
    # discipline as `token_hash`, and never logged. NOT unique: two people signing in on one
    # family tablet each get their own row under the same key, and a Steward-revoked row keeps
    # its key while its successor takes the same one. Nullable because every row minted before
    # this column existed was never handed a key, and because a browser that refuses the
    # cookie still gets a session.
    #
    # This is NOT a credential. `auth/deps.py::resolve_current_person` never reads it; it only
    # names which row a *successful password login* should reuse.
    device_key_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    # Null while the session is live, and null on rows revoked before this column existed.
    revoked_reason: Mapped[RevokeReason | None] = mapped_column(enum_type(RevokeReason))
```

Import `enum_type` from `evertold.models.base` if this module does not already (it imports
`utcnow`/`new_id` from there; `LinkPurpose`'s column at line 105 already uses `enum_type`, so
it is present — verify rather than assume).

Export `RevokeReason` from
`C:\Users\localuser\dev\evertold\backend\src\evertold\models\__init__.py` alongside `LinkPurpose`,
in both the import list and `__all__` if that module keeps one.

### Step 2 — The migration

**Model:** opus — a batch rebuild of a table that `sync_op` holds a non-null FK to, on SQLite, where getting the pragma story wrong corrupts references silently. Everything it needs is stated here.

Generate the file with `just revision "add device session key and revoke reason"` (which runs
`cd backend && uv run alembic revision -m "..."`), then hand-edit it. The generated
`down_revision` must be `"c59162d149e7"` — the current head, from
`backend/alembic/versions/c59162d149e7_widen_linkpurpose_password_reset.py`. Do **not** use
`--autogenerate`; migrations in this repo are hand-written and `just lint-api` lints
`alembic/` as source.

Full intended content below the generated header block (`revision`, `down_revision`,
`branch_labels`, `depends_on` stay as generated except for the `down_revision` value):

```python
"""add device session key and revoke reason

Two additive, nullable columns on `device_session`, both for `BACKLOG.md` item 8 — one
browser must produce one row, not one row per sign-in.

`device_key_hash` is the SHA-256 of the persistent device-key cookie
(`auth/sessions.py`), indexed because every password login looks a browser up by it. Not
unique: a shared tablet holds one row per person under one key, and a Steward-revoked row
keeps its key while its successor takes the same one.

`revoked_reason` records why a session ended, which is not recoverable afterwards and which
`adopt_or_create_session` needs: a person's own sign-out may be reused, a Steward's
deliberate revoke may not.

Rebuilds the table (`recreate="always"`) rather than using bare ADD COLUMN, because SQLite
cannot attach the enum's table-level CHECK through ALTER TABLE and a CHECK-less column would
drift from model metadata — the drift `c59162d149e7` argues against. `device_session` is the
parent of `sync_op.device_session_id`, so the rebuild's `DROP TABLE` would trip foreign-key
enforcement; `alembic/env.py::run_migrations_online` already brackets the entire run in
`PRAGMA foreign_keys=OFF/ON` and proves the outcome with `PRAGMA foreign_key_check`, so this
file deliberately adds no pragma handling of its own.

Reversible with no data loss beyond the two new columns themselves: both are nullable and
nothing outside them reads them, so the downgrade is a plain drop and needs none of the loud
refusals `c59162d149e7` and `f3a9c1d84b27` carry.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "<generated>"
down_revision: str | Sequence[str] | None = "c59162d149e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Mirrors `models/people.py::RevokeReason`. Spelled out rather than imported: a migration
# must keep describing the schema at ITS point in history, not follow the model forward.
_REVOKE_REASONS = ("signed_out", "steward", "password_reset", "claim_replaced", "person_removed")

_INDEX = "ix_device_session_device_key_hash"


def upgrade() -> None:
    with op.batch_alter_table("device_session", recreate="always") as batch:
        batch.add_column(sa.Column("device_key_hash", sa.String(length=64), nullable=True))
        batch.add_column(
            sa.Column(
                "revoked_reason",
                sa.Enum(
                    *_REVOKE_REASONS,
                    name="revokereason",
                    native_enum=False,
                    create_constraint=True,
                    length=14,
                ),
                nullable=True,
            )
        )
    op.create_index(_INDEX, "device_session", ["device_key_hash"])


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="device_session")
    with op.batch_alter_table("device_session", recreate="always") as batch:
        batch.drop_column("revoked_reason")
        batch.drop_column("device_key_hash")
```

Invariants for this step:

- `length=14` matches the longest member (`password_reset`, `claim_replaced`,
  `person_removed`), which is what `models/base.py::enum_type` derives for the model side.
  If a member is ever renamed longer, this column drifts — that is why the CHECK exists.
- The index name must be exactly `ix_device_session_device_key_hash`, SQLAlchemy's default
  for `index=True` on that column, or model metadata and the database disagree.
- Do **not** add `PRAGMA foreign_keys` statements to this file.
- Verify both directions against a real database before moving on: `just migrate`, then
  `cd backend && uv run alembic downgrade -1`, then `just migrate` again. The upgrade must
  finish without `_assert_no_fk_violations` raising — that check firing means the rebuild
  orphaned `sync_op` rows and the migration is wrong, not the check.

### Step 3 — `revoke_session` records why

**Model:** sonnet — a required-keyword signature change plus five mechanical call sites the plan names exactly.

`C:\Users\localuser\dev\evertold\backend\src\evertold\auth\sessions.py`, replacing
`revoke_session` (lines 107-112):

```python
def revoke_session(
    session: Session, device_session: DeviceSession, *, reason: RevokeReason
) -> None:
    """Revoke a session, recording why. Idempotent: re-revoking moves neither field.

    `reason` is required and keyword-only on purpose. `adopt_or_create_session` reuses a row
    only for the reasons that represent something the *person* did, so a new call site that
    silently defaulted would quietly widen what gets resurrected.

    Idempotence covering `revoked_reason` too is load-bearing: a device a Steward signed out
    and later swept again by `remove_person` must keep reading `steward`, or Phase 3's rule
    would resurrect a device the Steward deliberately killed.
    """
    if device_session.revoked_at is None:
        device_session.revoked_at = utcnow()
        device_session.revoked_reason = reason
        session.commit()
        logger.info("Revoked device session %s (%s)", device_session.id, reason.value)
```

Import `RevokeReason` from `evertold.models` at the top of the module (the existing import
line already pulls `DeviceSession, Person`).

Then update every call site — `grep -rn "revoke_session(" backend/src/evertold` must return
exactly these five, plus the definition:

| File:line (pre-edit) | Call | Reason |
|---|---|---|
| `backend/src/evertold/api/auth.py:196` | `logout` | `RevokeReason.signed_out` |
| `backend/src/evertold/api/auth.py:319` | the reset sweep in `reset_password` | `RevokeReason.password_reset` |
| `backend/src/evertold/api/auth.py:435` | the same-person replacement in `claim` | `RevokeReason.claim_replaced` |
| `backend/src/evertold/api/admin.py:753` | `revoke_device` | `RevokeReason.steward` |
| `backend/src/evertold/people/service.py:475` | the sweep in `remove_person` | `RevokeReason.person_removed` |

Each becomes `revoke_session(db, <target>, reason=RevokeReason.<value>)` (`session` rather
than `db` in `people/service.py`). Add `RevokeReason` to each file's existing
`from evertold.models import ...` line — all four modules already import from it.

### Step 4 — Tests for provenance

**Model:** sonnet — straightforward assertions against existing fixtures.

`C:\Users\localuser\dev\evertold\backend\tests\test_auth_sessions.py`: add the reason cases from
the Tests table. `DeviceSession` and `revoke_session` are already imported at the top of that
file (lines 23-25); add `RevokeReason` to the `evertold.models` import at line 25.

`C:\Users\localuser\dev\evertold\backend\tests\test_admin_api.py`: add the `steward` reason case
next to the existing revoke tests at line 244.

Then run the full backend suite. `factories.py::login_as` (line 311) and
`test_admin_api.py::_second_device` (line 34) construct `DeviceSession` rows positionally by
keyword — both new columns are nullable with no default, so neither needs touching, but
confirm rather than assume. `backend/tests/test_models.py:223` also builds one directly.

## Tests

| Test name | Setup | Expected |
|---|---|---|
| logout records `signed_out` | Bootstrap a Steward via `/api/auth/bootstrap`, then `POST /api/auth/logout` | The person's single `DeviceSession` has `revoked_at` set and `revoked_reason is RevokeReason.signed_out` |
| an admin revoke records `steward` | Steward + a journaler with one device; `DELETE /api/admin/devices/{id}` | That row's `revoked_reason is RevokeReason.steward` |
| a password reset records `password_reset` | Steward with two devices; redeem a reset link | Every row revoked by the sweep reads `password_reset` (the browser doing the reset gets a fresh live row, as today) |
| `remove_person` records `person_removed` | Steward + a journaler with one live device; `DELETE /api/admin/people/{id}` | That row reads `person_removed` |
| re-revoking keeps the first reason | Revoke a device as the Steward, then remove the person | `revoked_reason` is still `steward`, and `revoked_at` has not moved |
| a live session has no reason | Bootstrap and do nothing else | `revoked_at is None` and `revoked_reason is None` |
| the CHECK rejects an unknown reason | `app_db.execute(text("UPDATE device_session SET revoked_reason = 'whatever'"))` on a real row | Raises (`sqlalchemy.exc.IntegrityError`) — proves the enum CHECK actually reached the database rather than living only in Python |
| `device_key_hash` defaults to null | Any freshly minted session | `device_key_hash is None` — nothing writes it until Phase 3 |

Shared fixtures: `backend/tests/conftest.py`'s `client` / `app_db`;
`backend/tests/factories.py`'s `make_steward`, `make_person`, `login_as`;
`backend/tests/test_admin_api.py::_second_device`.

## Verification

```
just lint-api
just test-api
just migrate
cd backend && uv run alembic downgrade -1
just migrate
```

`just test-api` runs `cd backend && uv run pytest -x -q -n auto`; `just lint-api` runs
`uv run ruff check src tests alembic && uv run ruff format --check src tests alembic` —
`alembic/` is in scope, so the new migration is linted like any other source file. `just
migrate` runs `uv run alembic upgrade head`.

The downgrade/upgrade round trip is not optional: `CLAUDE.md`'s safety invariants require
migrations to be reversible, and this one rebuilds a table other rows point at. After the
round trip, confirm the local database still answers `GET /api/admin/people/{id}/devices` and
that a sync push still lands (the `sync_op` → `device_session` FK is what the rebuild puts at
risk).

The frontend is untouched in this phase; `just lint-web` / `just test-web` need not run.

Then hand the change to the **qa-boundary-tester** agent per `CLAUDE.md` §Workflow, pointing
it at `revoke_session`'s idempotence (the first reason must win) and at the migration's
round trip over a database that already holds `sync_op` rows.
