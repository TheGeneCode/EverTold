# Plan: Life facts & personalization — Phase 5: Personalized, era-aware draws

## Phase Context

Phase 5 of 8. Phase 2 finished the engine (`render`, `expand`); phase 3 gave facts a service
and `confirmed_facts(session, journal_id)`. The reservoir still refuses every variable-bearing
prompt: `prompts/service.py::_is_variable_bearing` (lines 195–201) excludes anything with a
`requires_facts` entry or a `{` in its text, and `draw_reservoir` copies `text` straight into
both `template_text` and `rendered_text`.

This phase replaces that placeholder with real eligibility and real rendering, freezes
`rendered_text` at queue time with provenance, and adds the schema fan-out needs in phase 6.

Run this after `life-facts-personalization-phase-02.md` and `-phase-03.md` are complete and all
their tests pass. Sized for one `/implement-plan` session; if a limit interrupts the run, just
re-run `/implement-plan` — it resumes from its checkpoint file.

## Context

This is the phase where the feature becomes visible: an elder asks for a question and gets
"When you were a teenager — around 1955–1961 — what music mattered?" instead of a generic one,
and never gets a question about sisters they do not have. It is also where the "memories are
sacred" invariant is enforced against the personalization engine itself — a fact edited in 2027
must not rewrite a question answered in 2026.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Draw rotation, no-repeat exclusion, the placeholder to replace | `backend/src/evertold/prompts/service.py:195-265` |
| `Prompt`, `PromptState`, `ReservoirPrompt` (`era_min_age`, `era_max_age`, `requires_facts`) | `backend/src/evertold/models/prompt.py` |
| Engine entry points | `from evertold.prompts.template import RenderResult, is_fanout, render` |
| Context builder | `from evertold.prompts.facts import build_context` |
| Era math | `from evertold.prompts.agemath import era_range, is_plausible_birth_year` |
| Eligible facts for a journal | `from evertold.facts.service import confirmed_facts` (phase 3) |
| Migration pattern (named constraints under SQLite batch alter) | `backend/alembic/versions/819bec268b5c_add_prompt_reservoir_prompt_id.py` |
| Seed loader (upserts by id, so wording edits propagate on boot) | `backend/src/evertold/prompts/reservoir.py` |
| Seed lint test to extend | `backend/tests/test_reservoir_seed.py` |
| Draw/cadence tests that must keep passing | `backend/tests/test_prompt_service.py`, `test_cadence_tick.py` |

## Approach

`draw_reservoir` builds the journal's `FactContext` **once** per call, then filters candidates
through a new `_is_drawable(reservoir, context)` that answers three questions: are the facts
named in `requires_facts` present, does the era band resolve if the text asks for `{era}`, and
does a trial render come back `resolved`? A trial render is the honest test — it is the same
code that will produce the text, so a prompt can never pass the filter and then render badly.

Rendering happens at queue time and the result is frozen: `template_text` keeps the authored
template, `rendered_text` keeps the concrete sentence, and a new `render_context` JSON column
keeps the fact ids that contributed. Later fact edits change future draws and nothing else.

The `{era}` clause is opt-in per seed row rather than positionally injected: appending or
prefixing a band into 56 hand-authored sentences would produce awkward copy, whereas
`[[ — around {era} — ]]` written into a curated subset reads exactly as the brief's example
does, and every untouched row keeps its current behaviour precisely.

## Implementation Steps

### Step 1 — Add fan-out provenance columns and `PromptState.template`
**Model:** opus — a new enum member on a CHECK-constrained column plus a self-referencing FK; getting the batch-alter order wrong corrupts an existing table.

`backend/src/evertold/models/prompt.py`:

```python
class PromptState(StrEnum):
    pile = "pile"
    offered = "offered"
    answered = "answered"
    skipped = "skipped"
    snoozed = "snoozed"
    # A fan-out parent: holds the template, is never offered, never sits in a pile, and is
    # hidden from every list. Its children point at it via `parent_prompt_id`, which is what
    # lets a later re-run of the same fan-out pick up siblings added since (phase 6).
    template = "template"
```

Add to `Prompt`, after `reservoir_prompt_id`:

```python
    # The life fact this fan-out instance is *about*. Null for every non-fan-out prompt.
    source_fact_id: Mapped[str | None] = mapped_column(ForeignKey("life_fact.id"), index=True)
    # Provenance for the frozen `rendered_text`: which facts fed it, and what the engine
    # could not resolve. Kept so a Steward can answer "why does this question say Dayton?"
    # years later, and so a future re-render can be reasoned about. Shape:
    # {"fact_ids": [...], "missing": [...], "era": [1955, 1961] | None, "engine": 1}
    render_context: Mapped[dict[str, Any]] = mapped_column(sa.JSON, nullable=False, default=dict)
```

### Step 2 — Create the migration
**Model:** opus — the CHECK rewrite must enumerate every state value or existing rows become unwritable.

`backend/alembic/versions/<rev>_add_prompt_fanout_provenance.py`, chained from phase 3's
revision (confirm with `uv run alembic heads`).

`upgrade()`:
- `op.add_column("prompt", sa.Column("source_fact_id", sa.String(length=36), nullable=True))`
- `op.create_index(op.f("ix_prompt_source_fact_id"), "prompt", ["source_fact_id"], unique=False)`
- `op.add_column("prompt", sa.Column("render_context", sa.JSON(), nullable=False, server_default="{}"))`
- one `with op.batch_alter_table("prompt") as batch:` block that:
  - `batch.create_foreign_key("fk_prompt_source_fact_id", "life_fact", ["source_fact_id"], ["id"])`
  - drops the existing state CHECK by its generated name and recreates it as
    `"state IN ('pile', 'offered', 'answered', 'skipped', 'snoozed', 'template')"`.

> The generated CHECK name comes from `enum_type()`'s `create_constraint=True`. Determine it
> before writing the migration:
> ```powershell
> cd backend; uv run python -c "import sqlite3,os; p=os.path.join(os.environ.get('EVERTOLD_DATA_DIR','data'),'evertold.db'); c=sqlite3.connect(p); print(c.execute(\"select sql from sqlite_master where name='prompt'\").fetchone()[0])"
> ```
> If the constraint is unnamed, `batch_alter_table` with `recreate="always"` and the model's
> current `Table` object is the reliable path — SQLAlchemy regenerates every constraint from
> the metadata.

`downgrade()`: restore the five-value CHECK, drop the FK, index, and both columns. Docstring
must note that downgrading with any `state='template'` row present would violate the restored
CHECK, and that the downgrade therefore first `UPDATE prompt SET deleted_at = ... WHERE state
= 'template'` → no: instead it must **fail loudly** rather than silently mutate memories.
Write the downgrade to raise a clear `RuntimeError` when such rows exist, telling the operator
to retire the fan-out parents first.

### Step 3 — Replace `_is_variable_bearing` with real eligibility
**Model:** opus — the eligibility rule decides what an elder is ever asked; a false positive shows a raw token, a false negative silently shrinks the reservoir.

`backend/src/evertold/prompts/service.py`. Delete `_is_variable_bearing` and add:

```python
# `requires_facts` vocabulary in reservoir_seed.json -> the context attribute that satisfies
# it. Kept as a map rather than matching attribute names directly so the seed's human-facing
# wording ("spouse_name") never has to track a refactor of `FactContext`.
_REQUIRED_FACT_FIELDS: dict[str, str] = {
    "name": "name",
    "birth_year": "birth_year",
    "hometown": "hometown",
    "spouse": "spouse",
    "spouse_name": "spouse",
}
_REQUIRED_FACT_COLLECTIONS: dict[str, str] = {
    "sibling": "sibling",
    "siblings": "sibling",
    "child": "child",
    "children": "child",
}


def _era_for(reservoir: ReservoirPrompt, context: FactContext) -> tuple[int, int] | None:
    """The calendar band this prompt's age tags name for this journal, if computable."""
    if context.birth_year is None or not is_plausible_birth_year(context.birth_year):
        return None
    return era_range(context.birth_year, reservoir.era_min_age, reservoir.era_max_age)


def _drawable(reservoir: ReservoirPrompt, context: FactContext) -> RenderResult | None:
    """The render to queue, or None when this prompt is not drawable for this journal.

    Three gates, cheapest first:

    1. Every name in `requires_facts` is satisfied by the context. This is the seed author's
       explicit declaration and it is checked even when the text happens to render without
       it — "tell me about your sisters" needs sisters whether or not it interpolates one.
    2. A `{era}` token needs a computable band.
    3. A trial render comes back `resolved`. This is the honest gate: it runs the exact code
       that will produce the stored text, so nothing can pass here and render badly later.

    Fan-out templates never appear in the reservoir and are refused outright — a draw offers
    one question, not four.
    """
```

Then in `draw_reservoir`:
- build the context once: `context = build_context(confirmed_facts(session, journal_id))`
- replace the `not _is_variable_bearing(reservoir)` filter with a dict comprehension that
  keeps `(reservoir, result)` pairs where `_drawable` returned non-None, preserving the
  existing category-rotation and lowest-id tie-break over that filtered set
- construct the `Prompt` with `template_text=chosen.text`,
  `rendered_text=result.text`, and
  ```python
  render_context={
      "fact_ids": list(result.used_fact_ids),
      "missing": sorted(result.missing),
      "era": list(era) if era is not None else None,
      "engine": 1,
  }
  ```
- extend the docstring: the phase-7 note about excluding variable-bearing prompts is replaced
  by the three-gate rule, and it must say explicitly that `rendered_text` is frozen here.

Update `compose_custom` the same way: render the composed text against the journal's context
so a Steward's `{name}` in a hand-written question works, storing `template_text=text` and
`rendered_text=result.text`. When the render is **unresolved**, store the degraded text and
record `missing` in `render_context` rather than refusing — the words were deliberately typed
and must not be thrown away (CLAUDE.md). Fan-out templates are rejected here with
`ConflictStateError("That question asks about each person — use the preview to add them.")`,
which phase 6's endpoint is the answer to.

### Step 4 — Hide `template` parents from every listing
**Model:** opus — a missed query leaks a non-question into an elder's pile; each of the five call sites needs a judgment call, not a mechanical edit.

In `backend/src/evertold/prompts/service.py`:
- `list_all_prompts` — add `Prompt.state != PromptState.template` to the `where` and explain in
  the docstring that a fan-out parent is scaffolding, not a question a Steward curates.
- `list_pile`, `current_offered`, `_offer_existing`, `_category_last_offered` — already filter
  by state or `offered_at`; add a one-line comment at `list_pile` noting that `template` is
  excluded by the existing `state.in_((pile, snoozed))` so a future edit does not widen it
  accidentally.
- `_require_prompt` — reject a `template` row for journaler actions with
  `ConflictStateError("That's the template behind a set of questions, not a question.")`.

In `backend/src/evertold/sync/service.py::pull`, leave facts/prompts as they are: template
parents *do* sync (they are the Journaler's rows and carry provenance), and
`frontend/src/lib/sync/mirror.ts::pilePrompts` already filters by state.

### Step 5 — Opt curated seed rows into the era clause
**Model:** haiku — bulk mechanical text edits to a JSON fixture, verified by the seed-lint test and the draw tests.

In `backend/src/evertold/prompts/reservoir_seed.json`, append `[[ — around {era} —]]` to
**exactly twelve** era-tagged rows, chosen as the four `childhood`, four
`historical_moments`, and four `love_and_marriage` rows with the tightest bands. Example
transformation:

```
"When you were a teenager, what music mattered most to you?"
->
"When you were a teenager[[ — around {era} —]], what music mattered most to you?"
```

Rules: the clause always goes *inside* the sentence before its punctuation, never at the end;
`era_min_age`/`era_max_age` must already be set on the row (they are); ids and categories are
untouched so the loader's upsert-by-id keeps every existing `reservoir_prompt_id` link intact.

Also normalise the four rows whose `requires_facts` uses `spouse_name` — leave the seed value
as-is (the `_REQUIRED_FACT_FIELDS` map handles it) and instead extend
`backend/tests/test_reservoir_seed.py` with `test_every_brace_token_is_known_grammar`,
asserting every `{…}` in every seed row parses to a token the engine knows.

### Step 6 — Tests
**Model:** sonnet — a substantial new service-test file whose cases are fully enumerated below, plus targeted edits to two existing suites.

New `backend/tests/test_prompt_personalization.py`; extend `backend/tests/test_prompt_service.py`
(the existing draw tests must still pass — a journal with no facts must behave exactly as
before for non-variable prompts) and `backend/tests/test_migrations.py`.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_draw_skips_prompt_needing_absent_hometown` | journal with no facts | no drawn prompt has `requires_facts` containing `hometown` |
| `test_draw_offers_prompt_once_hometown_exists` | add a `role=hometown` fact "Dayton" | the hometown prompt becomes drawable and its `rendered_text` contains "Dayton" |
| `test_draw_never_emits_a_raw_token` | draw repeatedly until the reservoir is exhausted, with a partial fact set | no `rendered_text` contains `{`, `}`, `[[`, or `]]` |
| `test_draw_renders_era_clause` | birth_year 1942, draw an era-clause row with band 13–19 | text contains "around 1955–1961" |
| `test_draw_skips_era_clause_row_without_birth_year` | no self fact | that row is not drawable |
| `test_draw_freezes_rendered_text` | draw a hometown prompt, then edit the hometown fact | the drawn prompt's `rendered_text` is unchanged |
| `test_draw_records_provenance` | draw a hometown prompt | `render_context["fact_ids"]` contains the hometown fact's id, `["engine"] == 1` |
| `test_draw_records_era_in_provenance` | draw an era-clause row | `render_context["era"] == [1955, 1961]` |
| `test_draw_keeps_category_rotation` | existing rotation test, unchanged inputs | same assertions as `test_prompt_service.py` today |
| `test_draw_keeps_no_repeat_rule` | draw the same reservoir id twice | second draw picks a different one |
| `test_draw_returns_none_when_nothing_drawable` | empty reservoir | `None`, no exception |
| `test_compose_custom_renders_variables` | journaler composes `"What was {hometown} like?"` with a hometown fact | `rendered_text` is concrete, `template_text` keeps the token |
| `test_compose_custom_keeps_unresolvable_words` | compose `"What was {hometown} like?"` with no hometown | prompt is still created, `render_context["missing"] == ["hometown"]`, no words lost |
| `test_compose_custom_rejects_fanout_template` | compose `"{each sibling}"` | `ConflictStateError` |
| `test_template_state_hidden_from_admin_list` | insert a `state=template` prompt | absent from `list_all_prompts` |
| `test_template_state_hidden_from_pile` | same | absent from `list_pile` |
| `test_template_state_never_offered` | same, then `offer_next` | the template row is never returned |
| `test_journaler_action_on_template_is_refused` | `skip_prompt` on a template row | `ConflictStateError` |
| `test_seed_every_brace_token_is_known_grammar` | `reservoir_seed.json` | every `{…}` parses to a known token |
| `test_seed_era_clause_rows_have_age_bands` | rows containing `{era}` | all have non-null `era_min_age` and `era_max_age` |
| `test_migration_adds_template_state` | upgrade head, insert `state='template'` | accepted by the CHECK |
| `test_migration_downgrade_refuses_with_template_rows` | a template row present, `downgrade -1` | raises with a plain-language message |
| `test_migration_round_trips_when_clean` | no template rows, `downgrade -1` then `upgrade head` | no error |
| `test_cadence_tick_still_offers` | existing `test_cadence_tick.py` scenarios | unchanged results |

Shared fixture path: `backend/tests/conftest.py` (`db_session`, `client`, `app_db`);
`backend/tests/factories.py` gains a `life_fact(...)` helper if one is not already added by
phase 3.

## Verification

```powershell
cd backend
uv run alembic upgrade head
uv run pytest tests/test_prompt_personalization.py tests/test_prompt_service.py tests/test_reservoir_seed.py tests/test_cadence_tick.py tests/test_migrations.py -x -q
uv run ruff check src/evertold tests
uv run ruff format --check src/evertold tests
uv run pytest -q
```

Manual smoke — draw the whole reservoir for a fact-rich journal and prove no token escapes:

```powershell
cd backend
uv run python -c "import re,json; rows=json.load(open('src/evertold/prompts/reservoir_seed.json',encoding='utf-8')); print(sum(1 for r in rows if '{era}' in r['text']), 'rows opted into the era clause')"
```
