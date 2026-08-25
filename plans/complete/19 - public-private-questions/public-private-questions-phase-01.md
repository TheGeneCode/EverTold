# Plan: Public and Private Questions — Phase 1: The column

## Phase Context

Phase 1 of 5. Nothing prior — this is the first phase of the feature described in
`plans/public-private-questions/strategy-public-private-questions.md` (read its Stack Decisions
before starting; they are not repeated here).

This phase gives `Prompt` a `visibility` column and carries it end to end on the server: the ask
API accepts it, the sync push op accepts it, the archive round-trips it. **Nothing changes on
screen and nothing changes for any existing row** — every prompt already in a database becomes
`private`, which is exactly what it already effectively was.

Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

`sync/service.py::pull` sends a prompt to the journal's Journaler and to its author, nobody else,
so a Viewer's question is invisible to every other Viewer and there is no way to mark one as
either shareable or confidential. A `visibility` column is the fact everything else in this
feature reads. It lands first, alone, so that the schema change and the archive-compatibility
change are one small reviewable commit rather than noise inside a UI phase.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Portable TEXT enum with a real CHECK constraint | `backend/src/evertold/models/base.py::enum_type` |
| Migration shape for a NOT NULL add on SQLite | `backend/alembic/versions/b7e39f53c68e_add_person_notify_asked.py` |
| Current Alembic head (this migration's `down_revision`) | `e5b1c93a72d4` (`..._add_person_removed_at_journal_retired_at.py`) |
| The Viewer ask service | `backend/src/evertold/prompts/service.py::compose_viewer_prompt` (line ~621) |
| The single door for REST + sync asks | `backend/src/evertold/prompts/service.py::compose_question` (line ~691) |
| Sync prompt create op | `backend/src/evertold/sync/service.py::_apply_prompt_op` (line ~459) |
| Archive record + import row | `backend/src/evertold/export/canonical.py::prompt_record`, `backend/src/evertold/importer/apply.py::_prompt_row` |
| Test client / session fixtures | `backend/tests/conftest.py` (`client`, `db_session`, `app_db`) |

## Approach

Add `PromptVisibility(StrEnum)` with `public` and `private` beside `PromptSource`/`PromptState` in
`models/prompt.py`, and a non-null `Prompt.visibility` column defaulting to `private`. The **model
default is private** so that every non-Viewer creation path — reservoir draws, `compose_custom`,
fan-out children, the `template` parent — is invisible to Viewers with no per-path rule to
remember. Only `compose_viewer_prompt` takes a `visibility` parameter, and only it defaults to
`public`. The migration uses `server_default="private"` so existing rows keep the privacy they
were asked under.

`visibility` is write-once: it is set at creation and no update path accepts it. That immutability
is what keeps phase 4's sync arm narrow, so this phase must not add a PATCH field, an admin
control, or a sync `update` key for it.

## Implementation Steps

**Model profile:** 1 opus · 5 sonnet · 1 haiku — assumes `/implement-plan` runs on Sonnet;
`opus` steps escalate to a subagent.

### Step 1 — `PromptVisibility` and the column

**Model:** sonnet — a single-file model addition following two enums already in the file.

In `backend/src/evertold/models/prompt.py`:

Add after `class PromptState(StrEnum)`:

```python
class PromptVisibility(StrEnum):
    """Who, besides the Journaler, may see a question.

    `private` — the asker and the Journaler alone. This is the column default, and it is the
    default deliberately: a reservoir draw, a Journaler's own composed question, a Steward's
    `compose_custom`, and every fan-out child must be invisible to Viewers, and a default of
    `private` guarantees that structurally instead of asking each creation path to remember.
    Only `prompts/service.py::compose_viewer_prompt` — the one door a *Viewer's* question goes
    through — passes `public`, and it is that function's parameter default, not the column's.

    Write-once. No update op, no PATCH field and no admin control accepts this, which is what
    lets `sync/service.py::pull`'s prompt arm stay narrow and still tombstone correctly
    (see `plans/public-private-questions/strategy-public-private-questions.md`).
    """

    public = "public"
    private = "private"
```

Add to `class Prompt`, immediately after the `state` column:

```python
    visibility: Mapped[PromptVisibility] = mapped_column(
        enum_type(PromptVisibility),
        nullable=False,
        default=PromptVisibility.private,
    )
```

In `backend/src/evertold/models/__init__.py`, add `PromptVisibility` to the `from
evertold.models.prompt import (...)` list and to `__all__`, keeping both alphabetical alongside
`PromptSource` / `PromptState`.

### Step 2 — The migration

**Model:** opus — Alembic on SQLite is a known silent-failure surface in this codebase, and
`backend/tests/test_migrations.py` compares the migrated schema against the models.

Create `backend/alembic/versions/c9a2f61d8e34_add_prompt_visibility.py`. It must be
self-contained; the exact required content:

```python
"""add prompt visibility

Who, besides the Journaler, may see a question: `public` or `private`.

`server_default="private"` is not a neutral choice — it is the whole compatibility story.
Every prompt that already exists was asked when the only possible audience was the Journaler
and the asker, so backfilling anything else would retroactively publish a question somebody
asked in confidence. New *Viewer* asks default to `public`, but that default lives on
`prompts/service.py::compose_viewer_prompt`, not on the column, so that reservoir draws,
`compose_custom` and fan-out children stay private with no per-path rule.

SQLite cannot ADD COLUMN NOT NULL without a server default, which is the same constraint
`b7e39f53c68e_add_person_notify_asked.py` works within.

Revision ID: c9a2f61d8e34
Revises: e5b1c93a72d4
Create Date: 2026-08-24 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c9a2f61d8e34"
down_revision: str | Sequence[str] | None = "e5b1c93a72d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "prompt",
        sa.Column(
            "visibility",
            sa.Enum(
                "public",
                "private",
                name="promptvisibility",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
            server_default="private",
        ),
    )


def downgrade() -> None:
    op.drop_column("prompt", "visibility")
```

Two things to verify rather than assume, because `test_migrations.py` compares names:

1. Run the existing migration-comparison test and, if it reports a CHECK-constraint or type
   mismatch against the model, adjust the `sa.Enum(...)` arguments in this file until the
   migrated schema matches what `enum_type(PromptVisibility)` produces. Do **not** change
   `enum_type` or the model to match the migration.
2. `op.add_column` with a CHECK constraint on SQLite runs inside Alembic's batch/ALTER handling.
   If the CHECK cannot be emitted by a plain `add_column` in this project's Alembic
   configuration, wrap it as `with op.batch_alter_table("prompt") as batch: batch.add_column(...)`
   and keep the same column definition.

### Step 3 — The Viewer ask carries a choice

**Model:** sonnet — a well-specified parameter addition to two adjacent functions.

In `backend/src/evertold/prompts/service.py`:

- Import `PromptVisibility` from `evertold.models` alongside the existing `PromptSource` /
  `PromptState` imports.
- `compose_viewer_prompt(...)`: add keyword-only parameter
  `visibility: PromptVisibility = PromptVisibility.public` and pass
  `visibility=visibility` into the `Prompt(...)` construction.
- Extend that function's docstring: after the existing "Three things differ, and only three"
  list, add a fourth bullet:

  > * **A Viewer's question carries a visibility, and it defaults to `public`.** The column
  >   default is `private` (see `models/prompt.py::PromptVisibility`) precisely so that every
  >   *other* creation path stays invisible to Viewers; this door is the one place a family
  >   member is choosing an audience, and public is what stops three grandchildren asking the
  >   same thing in the same week. The choice is made once, at ask time, and never changes.

- `compose_question(...)`: add the same keyword-only parameter with the same default and forward
  it to `compose_viewer_prompt`.
- Leave `compose_custom` and every draw/fan-out path untouched — they take the column default.
- Add `logger.info`'s existing "Composed %s prompt %s in journal %s by %s" call a fifth
  placeholder for `prompt.visibility`, so an operator reading logs can see the audience.

### Step 4 — The wire: ask API and sync push

**Model:** sonnet — two small, well-specified edits with an existing validation pattern to copy.

In `backend/src/evertold/api/schemas.py`:

- Import `PromptVisibility` alongside the existing `PromptSource` / `PromptState` imports.
- `class ViewerAskIn`: add after `about_entry_id`:

  ```python
      # Public by default: the asker's composer states the choice in plain words while they
      # type, and public is the only default that stops duplicate questions. Immutable once
      # sent — there is no PATCH for this.
      visibility: PromptVisibility = PromptVisibility.public
  ```

- `class PromptOut`: add `visibility: PromptVisibility` immediately after `state`, with the
  comment `# Who else may see this question. Write-once; see models/prompt.py.`

In `backend/src/evertold/api/viewer.py`, `ask_question`: pass `visibility=payload.visibility`
into the `service.compose_question(...)` call.

In `backend/src/evertold/sync/service.py`, `_apply_prompt_op`'s `create` branch — after the
existing `about_entry_id` type check and before the `compose_question` call:

```python
        raw_visibility = op.payload.get("visibility", PromptVisibility.public.value)
        if raw_visibility not in {member.value for member in PromptVisibility}:
            return OpOutcome("rejected", detail="We couldn't read that question.")
        visibility = PromptVisibility(raw_visibility)
```

and pass `visibility=visibility` into `prompts_service.compose_question(...)`. Import
`PromptVisibility` from `evertold.models` at the top of the module. An **absent** key means an
older client that predates the choice, and public is what its user would have got from the
composer, so the default matches the REST route rather than the column.

Do **not** add `visibility` to `_PROMPT_ACTIONS`, to any update branch, or to `EntryPatch`-style
partial shapes: it is write-once.

### Step 5 — The archive round-trips it

**Model:** sonnet — two one-line edits, but the importer default is a judgment call that must be
written down.

In `backend/src/evertold/export/canonical.py::prompt_record`, add after the `"state"` key:

```python
        "visibility": prompt.visibility.value,
```

In `backend/src/evertold/importer/apply.py::_prompt_row`, add to the returned dict:

```python
        # `.get`, not `[...]`: an archive taken before this column existed has no key, and a
        # question asked then was asked when the only audience was the Journaler and the asker.
        # Importing it as anything but private would publish it retroactively.
        "visibility": record.get("visibility", PromptVisibility.private.value),
```

importing `PromptVisibility` from `evertold.models` in that module. Because `prompt_record` is
also the comparison record in `importer/plan.py` (`_RECORD_BUILDERS["data/prompts.json"]`), no
change is needed there — but confirm the round-trip test in `backend/tests/` that compares an
exported archive to a re-imported one still passes, since the record now has one more key.

### Step 6 — Tests

**Model:** haiku — bodies transcribed from the Tests table below, verified by pytest.

Create `backend/tests/test_prompt_visibility.py` with the cases in the Tests table, using the
`client` and `app_db` fixtures from `backend/tests/conftest.py` and following the arrangement
style of `backend/tests/test_viewer_asks.py` (which already builds a journal, a grant and a
Viewer session). Add the archive round-trip case to the existing export/import test module rather
than creating a second one.

### Step 7 — Migration verification

**Model:** sonnet — a real verification step, not a formality; the result decides whether step 2
needs adjusting.

Run `cd backend; uv run alembic upgrade head` against a scratch copy of a database that predates
this column (the checkpoint recipes in `backend/src/evertold/checkpoint/` can produce one), then
`uv run alembic downgrade -1` and `upgrade head` again. Confirm: no error, existing prompt rows
read back as `private`, and `backend/tests/test_migrations.py` passes. If the CHECK constraint
name differs from what the model produces, fix step 2's migration, not the model.

## Tests

Shared fixtures: `backend/tests/conftest.py` (`client`, `db_session`, `app_db`).

| Test name | Setup | Expected result |
|---|---|---|
| `test_ask_defaults_to_public` | Viewer with a grant POSTs `/api/journals/{id}/asks` with `{"text": "..."}` and no `visibility` | 201; response `visibility == "public"`; the row in `app_db` is `PromptVisibility.public` |
| `test_ask_accepts_private` | Same, with `{"visibility": "private"}` | 201; response and row are `private` |
| `test_ask_rejects_unknown_visibility` | Same, with `{"visibility": "everyone"}` | 422 from Pydantic; no `Prompt` row created |
| `test_reservoir_draw_is_private` | Journaler draws today's question through the existing draw endpoint | The drawn prompt's `visibility` is `private` — the column default, untouched by the draw path |
| `test_compose_custom_is_private` | Steward composes a question via `compose_custom` | Row is `private`; the Steward path never publishes to Viewers |
| `test_fanout_children_are_private` | Journaler composes a fan-out template over two facts | The `template` parent and both children are all `private` |
| `test_sync_create_op_defaults_public` | Viewer pushes a prompt `create` op whose payload omits `visibility` | Applied; row is `public` — matches what that client's composer would have shown |
| `test_sync_create_op_honours_private` | Same, payload `{"visibility": "private"}` | Applied; row is `private` |
| `test_sync_create_op_rejects_garbage` | Same, payload `{"visibility": "sideways"}` | `rejected` outcome with the "We couldn't read that question." detail; no row created |
| `test_visibility_survives_export_import` | Journal with one public and one private ask; export, wipe, import | Both prompts return with the visibility they had |
| `test_import_of_pre_column_archive_is_private` | Archive JSON with a prompt record lacking the `visibility` key | Imported row is `private` |
| `test_migration_backfills_private` | Migrate a database created at `e5b1c93a72d4` that already holds prompts | Every pre-existing prompt reads `private` after `upgrade head` |

## Verification

```powershell
cd backend; uv run pytest tests/test_prompt_visibility.py tests/test_viewer_asks.py tests/test_sync_prompts.py tests/test_migrations.py -x -q
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
```

Manual smoke test (step 7): `cd backend; uv run alembic upgrade head` then
`uv run alembic downgrade -1` then `uv run alembic upgrade head` against a pre-column database
copy — no error, and existing prompts read back `private`.
