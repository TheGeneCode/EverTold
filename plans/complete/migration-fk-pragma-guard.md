# Plan: Migration-wide foreign-key pragma guard (BACKLOG #8)

## Context

`prompt` is a foreign-key parent of itself (`parent_prompt_id -> prompt.id`, for fan-out
children), and every connection — migrations included — runs with `PRAGMA foreign_keys=ON`
(`backend/src/evertold/db.py:25`). Alembic's SQLite batch mode implements a table-altering
`op.batch_alter_table("prompt")` by copying to a temp table and issuing a bare `DROP TABLE
prompt`; SQLite answers that DROP, with FK enforcement on and `prompt` a live parent, with an
implicit row-by-row `DELETE FROM prompt`, so deleting a parent before its still-present child
raises `FOREIGN KEY constraint failed` and aborts the migration.
`819bec268b5c_add_prompt_reservoir_prompt_id.py::downgrade()` does exactly that rebuild with no
guard, so downgrading a database with real fan-out data past that revision fails today — a
violation of the "migrations must be reversible" safety invariant (`CLAUDE.md` § Safety
invariants). `c9a2f61d8e34_add_prompt_visibility.py` already fixes the identical failure with a
per-migration `PRAGMA foreign_keys=OFF`/`ON` bracket. This plan moves that guard **once** into
`alembic/env.py` so no future `batch_alter_table` author has to remember it, and compensates for
the lost enforcement with a post-run `PRAGMA foreign_key_check` that raises.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Alembic online/offline runner (the single place every migration passes through) | `backend/alembic/env.py` |
| The engine that pins `PRAGMA foreign_keys=ON` on every connection | `backend/src/evertold/db.py:16-46` (`_set_sqlite_pragmas`, `build_engine`) |
| The proven per-migration pragma bracket being promoted (and then removed) | `backend/alembic/versions/c9a2f61d8e34_add_prompt_visibility.py:70-110` |
| The unguarded batch rebuild being fixed | `backend/alembic/versions/819bec268b5c_add_prompt_reservoir_prompt_id.py:40-44` |
| Precedent for a downgrade that refuses loudly rather than mutating data | `backend/alembic/versions/f3a9c1d84b27_add_prompt_fanout_provenance.py:63-72` |
| Loud-refusal migration philosophy (verified backup, non-zero exit, container refuses boot) | `backend/src/evertold/ops/migrate.py:1-16` |
| Programmatic alembic entry point used by tests, seeder and prod boot | `backend/src/evertold/migrations.py::upgrade_to_head` |
| Analogous existing test (downgrade → raw-SQL insert → upgrade, fan-out parent/child pair) | `backend/tests/test_migrations.py:589-653` (`test_migration_upgrade_survives_existing_fanout_self_reference`) |
| Test fixture that builds a database exactly as prod boot does | `backend/tests/test_migrations.py:33-46` (`migrated_engine`), `_alembic_config()` at `:26-30` |

**Revision chain (ascending)**, needed for the downgrade targets below:
`base → 37d1f78a4d6e → 1312f37a0f4b → 482aefe8f690 → c34b347640a4 → 819bec268b5c →
d7e2a9c4b1f0 → f3a9c1d84b27 → a1c7e4b90d31 → b8e2f5a71c04 → b0994cfd1a72 → b7e39f53c68e →
f1d74718b35f → e5b1c93a72d4 → c9a2f61d8e34 (head)`.

## Approach

Bracket the whole migration run in `env.py::run_migrations_online()` with `PRAGMA
foreign_keys=OFF` / `ON`, issued on the freshly opened connection *before*
`context.configure()`. That placement is load-bearing: SQLite refuses the pragma when a `BEGIN`
is pending, and this is the one point in the run guaranteed to have nothing pending. It is safe
because Alembic's SQLite impl sets `transactional_ddl = False` (verified: `alembic 1.18.5`,
`SQLAlchemy 2.0.51`), so `context.begin_transaction()` emits no `BEGIN` in online mode.

Turning enforcement off for the whole run removes a safety net, so it is replaced by a stronger
one: after the last migration, `PRAGMA foreign_key_check` runs and any violation raises
`RuntimeError`. `ops/migrate.py` has already taken a verified pre-migration backup by then and
exits non-zero, so the container refuses to boot — the same "loud and recoverable beats
half-migrated" outcome `f3a9c1d84b27`'s refusing downgrade already chose. Note this also catches
orphans that *predate* the run; that is intended, and the backup makes it recoverable.

Because the guard becomes global, `c9a2f61d8e34`'s own in-migration brackets must be **removed**,
not left as belt-and-braces: its inner `finally: PRAGMA foreign_keys=ON` would re-enable
enforcement mid-run and silently defeat the global guard for every migration that follows it in
the same `alembic upgrade`/`downgrade` invocation. Rejected alternative: a nesting depth counter
or save/restore helper — more machinery than a greenfield project with one shipped bracket needs.
Also rejected: the backlog's smaller option (copy the bracket into `819` only), which leaves the
next author of a `batch_alter_table` on a self-referencing table to rediscover the same bug.

## Implementation Steps

**Model profile:** 1 opus · 3 sonnet · 0 haiku — assumes `/implement-plan` runs on Sonnet; the
`opus` step escalates to a subagent.

### Step 1 — Global FK guard and post-run integrity check in `env.py`
**Model:** opus — pragma/transaction-ordering semantics where a wrong placement silently no-ops and leaves the bug in place with no error.

File: `c:\Users\localuser\dev\evertold\backend\alembic\env.py` (absolute path; the repo root is
`c:\Users\localuser\dev\evertold`).

This file currently contains `run_migrations_offline()`, `run_migrations_online()` and a
module-level `if context.is_offline_mode():` dispatch. Existing imports at the top are:

```python
from logging.config import fileConfig

from alembic import context
from evertold.config import get_settings
from evertold.db import build_engine
from evertold.models import Base
```

**1a.** Add `import sqlalchemy as sa` and `from sqlalchemy.engine import Connection` to the import
block, keeping ruff's import ordering (stdlib block, then third-party/first-party block; ruff
will auto-fix ordering if it differs — do not hand-tune it).

**1b.** Add this module-level helper immediately **above** `run_migrations_offline()`:

```python
def _assert_no_fk_violations(connection: Connection) -> None:
    """Fail the run if migrations (or anything before them) left an orphaned row behind.

    Migrations run with `PRAGMA foreign_keys=OFF` (see `run_migrations_online`), so SQLite
    enforces nothing while they execute. This is the compensating check: `PRAGMA
    foreign_key_check` reports every row whose foreign key has no parent, as
    `(table, rowid, parent_table, fkid)` tuples.

    Raising here is deliberate. `evertold.ops.migrate` has already taken a *verified*
    pre-migration backup and exits non-zero on any failure, and `scripts/entrypoint.sh` runs
    under `set -e`, so a raise means the container refuses to boot rather than serving a
    database with dangling references. That is the same choice
    `f3a9c1d84b27_add_prompt_fanout_provenance.py`'s downgrade makes when it refuses rather
    than mutating a Journaler's prompts. It also fires on violations that *predate* this run,
    which is intended: the backup makes that recoverable, silence would not.
    """
    rows = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    if not rows:
        return
    detail = "; ".join(
        f"{row[0]}(rowid={row[1]}) -> {row[2]}" for row in rows[:10]
    )
    suffix = f" (and {len(rows) - 10} more)" if len(rows) > 10 else ""
    raise RuntimeError(
        f"REFUSING TO FINISH MIGRATING: {len(rows)} foreign-key violation(s) present after "
        f"migrating: {detail}{suffix}. The pre-migration backup taken by "
        "`python -m evertold.ops.migrate` is the recovery point."
    )
```

**1c.** Replace the body of `run_migrations_online()` so the connection block reads exactly as
below. The existing `connectable = build_engine()` line, the `try:`/`finally:
connectable.dispose()` structure and its comment about the undisposed engine / Windows `-wal`
lock **must be preserved verbatim**; only what happens inside `with connectable.connect() as
connection:` changes.

```python
        with connectable.connect() as connection:
            # `prompt` is a foreign-key *parent of itself* (`parent_prompt_id -> prompt.id`,
            # for fan-out children), and `db.py::build_engine` pins `PRAGMA foreign_keys=ON`
            # on every connection, migrations included. Alembic's SQLite batch mode ends a
            # table-altering `op.batch_alter_table("prompt")` with a bare `DROP TABLE prompt`,
            # and SQLite answers a DROP of an FK-enabled parent table by implicitly running
            # `DELETE FROM prompt` first -- row by row, still enforcing FKs -- so deleting a
            # parent before its still-present child raises "FOREIGN KEY constraint failed" and
            # aborts the migration. The guard lives here, once, rather than in each migration:
            # any future `batch_alter_table` on a self-referencing or FK-parent table is
            # covered without its author having to remember (BACKLOG #8).
            #
            # Placement is load-bearing. SQLite: "foreign key constraint enforcement may only
            # be enabled or disabled when there is no pending BEGIN" -- inside a transaction
            # the pragma is a silent no-op. This is issued on a freshly opened connection,
            # before `context.configure()`, which is the one point in the run guaranteed to
            # have nothing pending. Alembic's SQLite impl sets `transactional_ddl = False`, so
            # `context.begin_transaction()` below opens no transaction of its own.
            #
            # Individual migrations must NOT re-bracket this themselves: an inner
            # `finally: PRAGMA foreign_keys=ON` would re-enable enforcement for every migration
            # that follows it in the same `alembic upgrade`/`downgrade` invocation and defeat
            # this guard.
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            context.configure(connection=connection, target_metadata=target_metadata)

            with context.begin_transaction():
                context.run_migrations()

            # Close any transaction pysqlite opened implicitly for a migration's DML, so the
            # pragma below is not a no-op against a pending BEGIN.
            connection.commit()
            _assert_no_fk_violations(connection)
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
```

Note on the failure path: if `run_migrations()` or `_assert_no_fk_violations()` raises, the
`finally: connectable.dispose()` already present disposes the engine, so no connection with FKs
disabled is returned to a pool or leaks out of this function.

**1d.** In `run_migrations_offline()`, emit the same bracket into the generated script so an
offline-generated SQL file has the same protection. Replace only the final `with
context.begin_transaction():` block with:

```python
    with context.begin_transaction():
        # Same self-referencing-FK hazard as the online path (see `run_migrations_online`),
        # emitted into the generated script so `sqlite3 db.sqlite < script.sql` gets the same
        # protection. `foreign_key_check` is emitted informationally -- offline mode cannot
        # read results back, so unlike the online path it cannot refuse; running the script
        # prints any violation rows to the operator instead.
        context.execute("PRAGMA foreign_keys=OFF")
        context.run_migrations()
        context.execute("PRAGMA foreign_key_check")
        context.execute("PRAGMA foreign_keys=ON")
```

`sa` is imported in 1a for the type-annotation/driver-SQL usage; if ruff reports it unused after
the final edit (F401), drop the `import sqlalchemy as sa` line and keep only the `Connection`
import — `exec_driver_sql` needs no `sa` symbol.

### Step 2 — Make the two `prompt` migrations rely on the env.py guard
**Model:** sonnet — two mechanical, precisely located edits with a named test backstop.

**2a.** `c:\Users\localuser\dev\evertold\backend\alembic\versions\c9a2f61d8e34_add_prompt_visibility.py`

Remove the now-harmful in-migration brackets from **both** `upgrade()` and `downgrade()`. In
each, delete the `bind = op.get_bind()`, the `bind.execute(sa.text("PRAGMA foreign_keys=OFF"))`,
the `try:`/`finally:` scaffolding and the `bind.execute(sa.text("PRAGMA foreign_keys=ON"))`,
de-indenting the `with op.batch_alter_table("prompt") as batch:` block back to function-body
level. The batch bodies themselves are unchanged:

```python
def upgrade() -> None:
    # <comment, see below>
    with op.batch_alter_table("prompt") as batch:
        batch.add_column(_visibility_column())
        batch.create_check_constraint(_CHECK_NAME, _CHECK_SQL)


def downgrade() -> None:
    # <comment, see below>
    with op.batch_alter_table("prompt") as batch:
        batch.drop_constraint(_CHECK_NAME, type_="check")
        batch.drop_column("visibility")
```

Rewrite the long self-referencing-FK paragraphs in both comments (currently
`c9a2f61d8e34...py:70-83` in `upgrade()` and `:96-103` in `downgrade()`) to point at the new
owner instead of describing a bracket that is no longer here. Keep every *other* sentence of
those comments intact — the batch-mode/enum-CHECK rationale in `upgrade()` and the
"CHECK goes first, or `_alembic_tmp_prompt` fails with no such column: visibility" rationale in
`downgrade()` are still true and still load-bearing. Replacement paragraph (use in both,
adjusting the leading clause):

```
    # `prompt` is a foreign-key parent of itself (`parent_prompt_id -> prompt.id`), so this
    # batch rebuild's closing `DROP TABLE prompt` would fail under `PRAGMA foreign_keys=ON`
    # once real fan-out rows exist. `alembic/env.py` brackets the whole migration run with
    # `PRAGMA foreign_keys=OFF`/`ON`, so this migration needs no bracket of its own -- and
    # must not add one, since an inner `finally: ... ON` would re-enable enforcement for
    # every migration that runs after it.
```

Keep `import sqlalchemy as sa` — it is still used by `_visibility_column()`. Do not touch
`_CHECK_NAME`, `_VALUES`, `_CHECK_SQL`, `_visibility_column()`, or the module docstring.

**2b.** `c:\Users\localuser\dev\evertold\backend\alembic\versions\819bec268b5c_add_prompt_reservoir_prompt_id.py`

No code change. Add a comment above the `with op.batch_alter_table("prompt") as batch:` line
inside `downgrade()` (currently line 41):

```python
def downgrade() -> None:
    # This batch rebuild recreates `prompt`, a foreign-key parent of itself
    # (`parent_prompt_id -> prompt.id`, for fan-out children), and ends in a bare
    # `DROP TABLE prompt`. Under `PRAGMA foreign_keys=ON` SQLite answers that DROP with an
    # implicit row-by-row `DELETE FROM prompt`, which raises "FOREIGN KEY constraint failed"
    # once a real fan-out child exists. `alembic/env.py` disables the pragma for the whole
    # migration run, which is what makes this downgrade reversible (BACKLOG #8).
    with op.batch_alter_table("prompt") as batch:
```

Also extend the module docstring's last sentence — currently "Additive and nullable, so this is
reversible under the 'migrations must be reversible' invariant." — to read:

```
Additive and nullable, so this is reversible under the "migrations must be reversible"
invariant -- given the run-wide `PRAGMA foreign_keys=OFF` guard in `alembic/env.py`, without
which the downgrade's batch rebuild of the self-referencing `prompt` table fails against real
fan-out data.
```

### Step 3 — Regression tests in `test_migrations.py`
**Model:** sonnet — new tests whose raw-SQL/downgrade sequencing must be right to avoid passing vacuously.

File: `c:\Users\localuser\dev\evertold\backend\tests\test_migrations.py`. Append the three tests
below at the end of the module. They reuse what the module already imports — `sqlite3`, `pytest`,
`sqlalchemy as sa`, `command`, `db`, `Journal`, `Person`, `new_id`, `Session`, the
`migrated_engine` fixture and `_alembic_config()`. Add no new imports unless ruff says one is
missing.

Model the first test's shape on `test_migration_upgrade_survives_existing_fanout_self_reference`
(`:589-653`): seed a person + journal through the ORM, then insert `prompt` rows with raw SQL so
the columns match whatever revision is current.

**Critical sequencing detail:** the downgrade from `head` to `c34b347640a4` (the revision *below*
`819bec268b5c`) passes through `f3a9c1d84b27`'s downgrade, which raises if any
`state = 'template'` row exists. So the fan-out parent in these tests must use
`state = 'pile'`, **not** `'template'` — the self-reference through `parent_prompt_id` is what
reproduces `819`'s failure, and the parent's state is irrelevant to it. A parent seeded as
`'template'` would fail on the wrong migration and prove nothing.

```python
def _seed_journal_id() -> str:
    """A person + journal via the ORM, so raw-SQL prompt inserts have a valid `journal_id`."""
    with db.session_scope() as session:
        person = Person(display_name="Nan")
        session.add(person)
        session.flush()
        journal = Journal(journaler_person_id=person.id, title="J")
        session.add(journal)
        session.commit()
        return journal.id


def _insert_fanout_pair(engine: sa.Engine, journal_id: str) -> tuple[str, str]:
    """A `pile` parent and a child pointing at it via `parent_prompt_id`, at head's schema."""
    parent_id = new_id()
    child_id = new_id()
    created = "2026-01-01T00:00:00+00:00"
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO prompt "
                "(id, journal_id, source, template_text, rendered_text, render_context, "
                "state, position, rev, created_at, updated_at, visibility) "
                "VALUES (:id, :journal_id, 'reservoir', 't', 't', '{}', "
                "'pile', 0, 0, :created_at, :created_at, 'private')"
            ),
            {"id": parent_id, "journal_id": journal_id, "created_at": created},
        )
        conn.execute(
            sa.text(
                "INSERT INTO prompt "
                "(id, journal_id, source, template_text, rendered_text, render_context, "
                "parent_prompt_id, state, position, rev, created_at, updated_at, visibility) "
                "VALUES (:id, :journal_id, 'followup', 't', 't', '{}', "
                ":parent_id, 'pile', 0, 0, :created_at, :created_at, 'private')"
            ),
            {
                "id": child_id,
                "journal_id": journal_id,
                "parent_id": parent_id,
                "created_at": created,
            },
        )
    return parent_id, child_id


def test_downgrade_past_reservoir_fk_survives_fanout_self_reference(
    migrated_engine: sa.Engine,
) -> None:
    """BACKLOG #8. `819bec268b5c`'s downgrade rebuilds `prompt` under batch mode, ending in a
    bare `DROP TABLE prompt`. `prompt` is a foreign-key parent of itself
    (`parent_prompt_id -> prompt.id`), and every connection runs with `PRAGMA foreign_keys=ON`
    (`db.py::_set_sqlite_pragmas`), so SQLite used to answer that DROP with an implicit
    row-by-row delete that raised "FOREIGN KEY constraint failed" once a real fan-out child
    existed. The run-wide pragma guard in `alembic/env.py` is what makes this reversible.

    The parent is `state='pile'`, not `'template'`: the path to `c34b347640a4` runs
    `f3a9c1d84b27`'s downgrade, which refuses outright on `template` rows, and the
    self-reference alone is what reproduces the `819` failure."""
    journal_id = _seed_journal_id()
    _insert_fanout_pair(migrated_engine, journal_id)

    cfg = _alembic_config()
    db.reset_engine()
    command.downgrade(cfg, "c34b347640a4")
    engine = db.get_engine()
    columns = {col["name"] for col in sa.inspect(engine).get_columns("prompt")}
    assert "reservoir_prompt_id" not in columns

    db.reset_engine()
    command.upgrade(cfg, "head")
    engine = db.get_engine()
    with engine.connect() as conn:
        surviving = conn.execute(sa.text("SELECT count(*) FROM prompt")).scalar_one()
    assert surviving == 2


def test_migrations_leave_foreign_keys_enforced_for_the_app(
    migrated_engine: sa.Engine,
) -> None:
    """The guard is scoped to the run: application connections must still get
    `PRAGMA foreign_keys=ON` from `db.py::_set_sqlite_pragmas` afterwards, or every FK in the
    schema would be advisory for the life of the process."""
    with migrated_engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1


def test_migration_refuses_when_an_orphan_row_is_present(migrated_engine: sa.Engine) -> None:
    """With enforcement off for the whole run, `PRAGMA foreign_key_check` is the compensating
    net: `env.py::_assert_no_fk_violations` raises rather than finishing a migration over a
    database with dangling references. Seeded through raw `sqlite3`, whose connections default
    to `foreign_keys=OFF`, so the orphan can be written at all."""
    journal_id = _seed_journal_id()
    cfg = _alembic_config()
    db.reset_engine()
    command.downgrade(cfg, "e5b1c93a72d4")

    db_path = get_settings().data_dir / "evertold.db"
    raw = sqlite3.connect(db_path)
    try:
        raw.execute(
            "INSERT INTO prompt "
            "(id, journal_id, source, template_text, rendered_text, render_context, "
            "parent_prompt_id, state, position, rev, created_at, updated_at) "
            "VALUES (?, ?, 'followup', 't', 't', '{}', ?, 'pile', 0, 0, ?, ?)",
            (new_id(), journal_id, new_id(), "2026-01-01T00:00:00+00:00",
             "2026-01-01T00:00:00+00:00"),
        )
        raw.commit()
    finally:
        raw.close()

    db.reset_engine()
    with pytest.raises(RuntimeError, match="foreign-key violation"):
        command.upgrade(cfg, "head")
```

If `get_settings` is not already imported at module level in this file, import it from
`evertold.config` alongside the existing `from evertold import db`.

### Step 4 — Close BACKLOG #8
**Model:** sonnet — small prose edit that must match the file's established closed-item convention.

File: `c:\Users\localuser\dev\evertold\docs\BACKLOG.md`.

1. Delete the whole `## P1 — Safety-invariant risk` section (heading, the `### 8.` entry, and its
   trailing `---` separator), leaving `## P3 — Missing affordance, or friction` as the first
   severity section.
2. Append to the closed-items paragraph in the intro (the one that currently ends "…via the new
   shared `personRelationshipLines`. Renumbered 2026-08-14."), immediately before the
   `Renumbered` sentence:

```
Item 8, `819bec268b5c`'s downgrade failing against real fan-out data, has since landed and
closed too — the `PRAGMA foreign_keys=OFF`/`ON` bracket that `c9a2f61d8e34` carried per-migration
now wraps the whole run once in `backend/alembic/env.py::run_migrations_online`, with a post-run
`PRAGMA foreign_key_check` (`_assert_no_fk_violations`) that refuses rather than finish over a
database with dangling references, so any future `batch_alter_table` on a self-referencing table
is covered without its author remembering.
```

Do not renumber the remaining items — the file's own convention records renumbering explicitly
and #7 keeps its number.

## Tests

Shared fixtures live in `backend/tests/conftest.py`; this module's own `migrated_engine` fixture
and `_alembic_config()` helper are at `backend/tests/test_migrations.py:26-46`.

| Test name | Setup | Expected result |
|---|---|---|
| `test_downgrade_past_reservoir_fk_survives_fanout_self_reference` (happy path / the actual bug) | Migrate to head; insert a `state='pile'` parent prompt and a child whose `parent_prompt_id` points at it; `command.downgrade(cfg, "c34b347640a4")` then `command.upgrade(cfg, "head")` | Downgrade completes without `FOREIGN KEY constraint failed`; `reservoir_prompt_id` is gone at `c34b347640a4`; both prompt rows survive the round trip |
| `test_migrations_leave_foreign_keys_enforced_for_the_app` (edge: guard scope) | Migrate to head via the fixture; open an ordinary app connection | `PRAGMA foreign_keys` reads `1` — the run-wide OFF never leaks to application connections |
| `test_migration_refuses_when_an_orphan_row_is_present` (edge: compensating check) | Downgrade to `e5b1c93a72d4`; via raw `sqlite3` (FKs default off) insert a prompt whose `parent_prompt_id` is a random non-existent id; `command.upgrade(cfg, "head")` | Raises `RuntimeError` matching `"foreign-key violation"` |
| `test_migration_upgrade_survives_existing_fanout_self_reference` (existing, `:589`) | Unchanged | Still passes — proves the env.py guard fully replaces the bracket removed from `c9a2f61d8e34` in Step 2a |
| `test_downgrade_then_upgrade_round_trips`, `..._with_real_rows`, `test_migration_downgrade_refuses_with_template_rows`, `test_migration_round_trips_when_clean`, `test_migration_backfills_private`, `test_life_fact_role_status_round_trips` (existing) | Unchanged | Still pass — the guard must not change any existing migration outcome, and `f3a9c1d84b27`'s template refusal must still fire |

## Verification

Run from `c:\Users\localuser\dev\evertold\backend`:

```
uv run pytest tests/test_migrations.py -x -q
uv run pytest tests/test_checkpoint_store.py tests/test_ops_migrate.py tests/test_models.py -q
uv run pytest -n auto -q
uv run ruff check src alembic tests
uv run ruff format --check src alembic tests
```

Manual smoke test (proves the guard on a real file, not just the suite) — from `backend`:

```
EVERTOLD_DATA_DIR=/tmp/evertold-fk-smoke uv run alembic upgrade head
EVERTOLD_DATA_DIR=/tmp/evertold-fk-smoke uv run alembic downgrade c34b347640a4
EVERTOLD_DATA_DIR=/tmp/evertold-fk-smoke uv run alembic upgrade head
```

On PowerShell use `$env:EVERTOLD_DATA_DIR = "$env:TEMP\evertold-fk-smoke"` once, then the three
bare `uv run alembic ...` commands. All three must exit 0.

Regression proof (optional but recommended): stash Step 1 only, confirm
`test_downgrade_past_reservoir_fk_survives_fanout_self_reference` fails with `FOREIGN KEY
constraint failed`, then restore. A test that passes before the fix is not testing BACKLOG #8.
