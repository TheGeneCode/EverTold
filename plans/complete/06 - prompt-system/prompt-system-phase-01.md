# Plan: Prompt Engine — Phase 1: Reservoir content, loader, schema, lint

## Phase Context

Phase 1 of 7. No prior prompt-engine phases exist; the `prompt` and `reservoir_prompt`
tables already exist (v1 migration `1312f37a0f4b`). This phase authors the reservoir content,
adds an idempotent loader that runs on boot, and adds the one schema change the whole engine
needs (`prompt.reservoir_prompt_id`). It ships no behaviour beyond "a fresh instance has ~200
curated questions and can link a drawn prompt back to its reservoir source." See
`strategy-prompt-system.md` for cross-phase decisions. Sized for one `/implement-plan`
session; if interrupted, re-run `/implement-plan` — it resumes from its checkpoint.

## Context

The engine needs a body of warm, concrete questions to draw from, stable ids so re-seeding is
idempotent and the no-repeat FK is meaningful, and a category vocabulary shared by the seed,
the draw's rotation, and the lint. This phase delivers exactly that plus the migration.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| ReservoirPrompt model | `backend/src/evertold/models/prompt.py` (`ReservoirPrompt`, `Prompt`) |
| Migration style (autogen shape, `evertold.models.base.UTCDateTime`) | `backend/alembic/versions/1312f37a0f4b_v1_schema.py` |
| Boot lifespan hook | `backend/src/evertold/main.py` `_lifespan` (already calls `ensure_dev_fixture`) |
| Session scope | `backend/src/evertold/db.py` `session_scope()` |
| Test factories / conftest fixtures | `backend/tests/factories.py`, `backend/tests/conftest.py` |

## Approach

Store the ~200 prompts as a **JSON fixture** (`reservoir_seed.json`) rather than Python: it is
product content, not code, and a JSON array is trivially lint-checkable and diff-friendly. A
small `categories.py` holds the canonical category slugs so the seed, the future draw, and the
lint all agree on one list. `reservoir.py` upserts the fixture by stable id on every boot
(idempotent, wired unconditionally into the lifespan — the reservoir is product content, not a
dev convenience). Add `prompt.reservoir_prompt_id` now so later phases build on stable schema.

## Implementation Steps

### Step 1 — Category vocabulary
**Model:** haiku — a single constant list with a membership helper, fully specified.
Create `backend/src/evertold/prompts/__init__.py` (empty) and
`backend/src/evertold/prompts/categories.py`:

```python
"""The canonical reservoir categories. One source of truth for seed, draw, and lint."""

CATEGORIES: frozenset[str] = frozenset(
    {
        "childhood",
        "family",
        "love_and_marriage",
        "work",
        "places",
        "historical_moments",
        "food_and_traditions",
        "hard_times",
        "joys",
        "wisdom",
    }
)
```

### Step 2 — Author the reservoir fixture (~200 prompts)
**Model:** opus — this is product content; warmth, concreteness, and coverage are judgment.
Create `backend/src/evertold/prompts/reservoir_seed.json` — a JSON array of ~200 objects:

```json
{
  "id": "res-childhood-0001",
  "text": "What did your street look like when you were small — who lived next door?",
  "category": "childhood",
  "era_min_age": 5,
  "era_max_age": 12,
  "requires_facts": []
}
```

Rules for the content (enforced by Step 5's lint):
- **Stable ids** of the form `res-<category>-NNNN`, unique across the file.
- **~15–25 prompts per category**, all ten categories from Step 1 represented.
- `era_min_age` / `era_max_age`: optional (`null` allowed), but when both present
  `min <= max`; ages in `0..110`. These tag the life-stage a question is about, ready for
  phase-7 era math ("when you were a teenager").
- `requires_facts`: a list (usually `[]`). A non-empty list or any `{…}` token in `text`
  marks the prompt as **variable-bearing** — legal to author, but excluded from the draw until
  phase 7. Keep these a small minority; the majority must be self-contained concrete questions
  an elder can answer with no personalization.
- Warm, specific, answerable. Avoid yes/no phrasing; prefer "Tell me about…", "What do you
  remember about…", concrete sensory hooks (smells, sounds, a specific room, a first job).
- Cover the arc: childhood homes/games/school; parents and grandparents; courtship and
  wedding; first and best jobs; towns and journeys; public events lived through; recipes and
  holidays; losses and hard seasons handled with dignity; small joys; advice to descendants.

### Step 3 — Schema: `prompt.reservoir_prompt_id`
**Model:** opus — a migration + model change touching a synced table; get the FK/index right.
- Edit `backend/src/evertold/models/prompt.py`: add to `Prompt`, after `about_entry_id`:
  ```python
  # Which reservoir prompt this was drawn from, if any. A real FK: reservoir_prompt closes
  # no reference cycle (unlike answered_prompt_id), so SQLite can express it. Drives the
  # draw's no-repeat exclusion and phase-7 era math.
  reservoir_prompt_id: Mapped[str | None] = mapped_column(ForeignKey("reservoir_prompt.id"))
  ```
- Create the migration via `just revision "add prompt.reservoir_prompt_id"`, then fill:
  ```python
  def upgrade() -> None:
      op.add_column(
          "prompt",
          sa.Column("reservoir_prompt_id", sa.String(length=36), nullable=True),
      )
      op.create_index(
          op.f("ix_prompt_reservoir_prompt_id"), "prompt", ["reservoir_prompt_id"], unique=False
      )
      # Named FK so the downgrade can drop it; SQLite creates it via batch alter.
      with op.batch_alter_table("prompt") as batch:
          batch.create_foreign_key(
              "fk_prompt_reservoir_prompt_id", "reservoir_prompt", ["reservoir_prompt_id"], ["id"]
          )

  def downgrade() -> None:
      with op.batch_alter_table("prompt") as batch:
          batch.drop_constraint("fk_prompt_reservoir_prompt_id", type_="foreignkey")
      op.drop_index(op.f("ix_prompt_reservoir_prompt_id"), table_name="prompt")
      op.drop_column("prompt", "reservoir_prompt_id")
  ```
  `down_revision` = the current head (`c34b347640a4`). Confirm with
  `uv run alembic heads` before writing.

### Step 4 — Idempotent seed loader + lifespan wiring
**Model:** opus — boot-path code with an upsert; must be safe to run every start.
Create `backend/src/evertold/prompts/reservoir.py`:

```python
"""Load the reservoir fixture into the reservoir_prompt table. Idempotent by id."""

import json
from importlib.resources import files
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold.models import ReservoirPrompt

_SEED = files("evertold.prompts").joinpath("reservoir_seed.json")


def load_seed_rows() -> list[dict[str, Any]]:
    """The parsed fixture. Separated so the lint test can read it without a DB."""
    return json.loads(_SEED.read_text(encoding="utf-8"))


def load_reservoir(session: Session) -> int:
    """Upsert every fixture row by id. Returns the number of rows inserted or updated.

    Upsert (not insert-if-empty) so editing a prompt's wording in the fixture propagates on
    the next boot without a manual reset, while answered prompts keep their reservoir_prompt_id
    link intact (the id never changes).
    """
    rows = load_seed_rows()
    existing = {
        rp.id: rp
        for rp in session.execute(select(ReservoirPrompt)).scalars()
    }
    for row in rows:
        rp = existing.get(row["id"])
        if rp is None:
            session.add(ReservoirPrompt(**row))
        else:
            rp.text = row["text"]
            rp.category = row["category"]
            rp.era_min_age = row.get("era_min_age")
            rp.era_max_age = row.get("era_max_age")
            rp.requires_facts = row.get("requires_facts", [])
    session.commit()
    return len(rows)
```

Wire it into `backend/src/evertold/main.py` `_lifespan`, **before** the dev-seed block and
unconditional:
```python
with db.session_scope() as session:
    count = load_reservoir(session)
logger.info("Reservoir loaded (%d prompts)", count)
```
Also add the fixture to the wheel: `backend/pyproject.toml` `[tool.hatch.build]` —
`[tool.hatch.build.targets.wheel] packages = ["src/evertold"]` already includes it, but add
`[tool.hatch.build.targets.wheel.force-include]` only if a smoke build shows the `.json`
missing; otherwise no change (hatchling ships package data by default).

## Tests

New file `backend/tests/test_reservoir_seed.py` (pure fixture lint — no DB) and
`backend/tests/test_reservoir_loader.py` (loader). Use the existing `session` fixture from
`conftest.py`.

| Test | Setup | Expected result |
|---|---|---|
| `test_ids_unique` | `load_seed_rows()` | no duplicate `id`; count in `180..220` |
| `test_categories_valid` | each row's `category` | every value ∈ `categories.CATEGORIES`; all ten categories appear at least 10× |
| `test_era_bands_sane` | rows with both ages | `0 <= era_min_age <= era_max_age <= 110` |
| `test_text_wellformed` | each `text` | non-empty, stripped, ≤ 240 chars; braces balanced (`{`/`}` counts equal) |
| `test_variable_rows_flagged` | rows with `{…}` in text | `requires_facts` non-empty OR text has a `{name\|hometown\|age_in…}`-shaped token — no silently-broken variable prompts |
| `test_ids_match_category` | each `id` | `id` starts with `res-<category>-` |
| `test_load_is_idempotent` | `load_reservoir(session)` twice | second call inserts nothing new; `session.query(ReservoirPrompt).count()` equals the row count once |
| `test_load_updates_text` | seed, mutate a row's DB text, re-load | row text reset to the fixture value; id/link unchanged |

## Verification

```
cd backend && uv run alembic upgrade head
cd backend && uv run pytest tests/test_reservoir_seed.py tests/test_reservoir_loader.py tests/test_migrations.py -x -q
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
```
Also run `uv run alembic downgrade -1 && uv run alembic upgrade head` once to prove the new
migration is reversible (CLAUDE.md: migrations must be reversible).
