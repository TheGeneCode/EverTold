# Plan: Prompt Engine — Phase 2: Prompt service (pile, draw, transitions)

## Notes for future plans (from Phase 1)

- **`load_reservoir` is upsert-by-id, not sync.** Rows in `reservoir_prompt` whose id is no
  longer in the fixture are left untouched (never deleted) — a retired reservoir prompt must
  be handled by an explicit state change, never by dropping the row, because a
  `Prompt.reservoir_prompt_id` FK may still point at it.
- **`prompt.reservoir_prompt_id`** is a nullable, indexed real FK to `reservoir_prompt.id`.
  The draw sets it on the created `offered` prompt and uses it for the no-repeat exclusion.
- **Variable-bearing reservoir rows exist in the fixture** — those with a `{…}` token in
  `text` or a non-empty `requires_facts`. The draw must exclude them until phase 7 (per the
  strategy doc); the fixture already keeps them a small minority.
- **Boot-time reservoir load catches only `OperationalError`** (the unmigrated-DB degraded
  case). Fixture integrity is enforced by the seed-lint tests (`tests/test_reservoir_seed.py`),
  not at runtime — keep that lint as the gate; do not broaden the boot guard to swallow
  content-integrity errors, which would let the app boot with an empty reservoir.

## Phase Context

Phase 2 of 7. Phase 1 established the reservoir content, the boot loader, and the
`prompt.reservoir_prompt_id` column. This phase adds the pure domain service: how the pile is
ordered, how a new question is chosen (`offer_next` + reservoir `draw` with no-repeat and
category rotation), and every prompt state transition (offer / answer / skip / snooze /
compose / reorder / retire). No HTTP, no sync, no scheduler yet — those wrap this service in
phases 3–4. See `strategy-prompt-system.md` for cross-phase decisions (esp. shuffle→pile and
draw precedence). Sized for one `/implement-plan` session; re-run on interrupt.

## Context

Everything the engine *does* is a state change on `prompt` rows plus a choice of which
reservoir prompt to surface next. Isolating that here — plain functions raising domain
exceptions, no framework — keeps it unit-testable against timezones/rotation and lets both the
sync push path and the REST endpoints reuse it, exactly as `journals/service.py` is reused by
the entry sync path.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Prompt / enums | `backend/src/evertold/models/prompt.py` (`Prompt`, `PromptSource`, `PromptState`, `ReservoirPrompt`) |
| Soft-delete / restore (retire) | `backend/src/evertold/sync/revision.py` `soft_delete`, `restore` |
| Journaler guard pattern | `backend/src/evertold/journals/service.py` `_require_journaler`, domain exceptions |
| Rev stamping (automatic) | `backend/src/evertold/sync/revision.py` `stamp_sync_columns` (before_flush; no manual rev) |
| Categories | `backend/src/evertold/prompts/categories.py` |
| Time | `backend/src/evertold/models/base.py` `utcnow` |
| Factories | `backend/tests/factories.py` (extend with `make_prompt`, `make_reservoir_prompt`) |

## Approach

One module, `prompts/service.py`, of pure functions taking a `Session`. Reuse the
`journals/service.py` conventions verbatim: `NotFoundError`/`ForbiddenError`/
`ConflictStateError` (import them — do not redefine), a `_require_journaler`-style guard, and
never a hard delete (retire = `soft_delete`). The rev/updated_at stamping is automatic via the
before_flush listener, so functions only mutate fields and `commit()`. Two subtle rules from
the strategy: **shuffle returns the current question to the pile** (not skip), and the
replacing `offer_next` **excludes** the just-returned id; **draw precedence** is custom-pile →
reservoir-pile → fresh-reservoir.

## Implementation Steps

### Step 1 — Factories for prompts
**Model:** haiku — mechanical test builders mirroring `make_entry`.
Add to `backend/tests/factories.py`:
```python
def make_reservoir_prompt(session, *, id="res-test-0001", text="A test question?",
                          category="childhood", era_min_age=None, era_max_age=None): ...
def make_prompt(session, journal, *, source=PromptSource.custom, state=PromptState.pile,
                template_text="Your question?", rendered_text=None, category=None,
                position=0, reservoir_prompt_id=None, author_person_id=None): ...
```
`rendered_text` defaults to `template_text`. Import `PromptSource`/`PromptState` from
`evertold.models`.

### Step 2 — Pile query + current offered
**Model:** opus — ordering is the spec's core invariant and a named test target.
In new `backend/src/evertold/prompts/service.py`:
- `list_pile(session, journal_id) -> list[Prompt]`: non-deleted, non-answered, non-skipped
  prompts for the journal, ordered **custom before reservoir**, then:
  custom by `position` asc then `created_at`; reservoir by `created_at`. Include `pile` and
  `snoozed` (snoozed shown but flagged by caller); **exclude** `offered` from the pile list
  (the offered one is "today's question", surfaced separately).
- `current_offered(session, journal_id) -> Prompt | None`: newest `state=offered`,
  `deleted_at is None`, `snooze_until` null-or-past, by `offered_at desc`.
- `_require_journaler` local guard (copy the shape from `journals/service.py`; a prompt write
  is journaler-or-Steward — but the *sync* path is journaler-only, so this guard takes a
  `journal_id` and checks `journaler_person_id`; Steward-authored compose in phase 3 bypasses
  via a separate admin entry point).

### Step 3 — offer_next + reservoir draw (no-repeat, rotation)
**Model:** opus — the drawing algorithm; no-repeat + rotation + variable-exclusion are all
verifier-caught but interlocking judgment.
- `draw_reservoir(session, journal_id, *, exclude_ids=()) -> Prompt | None`:
  1. Collect `reservoir_prompt_id`s already **used** in this journal — any non-deleted
     `Prompt` linking a reservoir id in state ∈ {offered, answered, skipped} (a `pile`/
     `snoozed` reservoir prompt is *not* used-up; it can still be offered).
  2. Candidate reservoir prompts = all `ReservoirPrompt` whose id ∉ used and ∉ `exclude_ids`
     and that are **not variable-bearing** (`requires_facts == []` and no `{` in `text`).
  3. **Category rotation**: group candidates by category; pick from the category whose last
     `offered_at` in this journal is oldest (or never offered). Within it pick deterministically
     but varied — order by `ReservoirPrompt.id` and take the first (stable for tests; a seeded
     `random.Random(journal_id)` shuffle is acceptable if a test pins the seed).
  4. Create `Prompt(source=reservoir, state=offered, offered_at=utcnow(), journal_id=...,
     reservoir_prompt_id=chosen.id, category=chosen.category, template_text=chosen.text,
     rendered_text=chosen.text, position=0)`; `commit()`; return it. `None` if no candidate.
- `offer_next(session, journal_id, *, exclude_ids=()) -> Prompt | None`: **precedence** —
  1. Top custom pile prompt (`source=custom`, `state=pile`, id ∉ exclude) by `position` →
     flip to `offered`, set `offered_at`.
  2. Else oldest reservoir-sourced pile prompt (`state=pile`, id ∉ exclude) → flip to
     `offered`.
  3. Else `draw_reservoir(exclude_ids=exclude_ids)`.
  Returns the newly-offered prompt or `None`.

### Step 4 — State transitions
**Model:** opus — each guards a state invariant; wrong transitions corrupt the pile.
Add to `service.py` (all journaler-guarded, all `commit()`, all idempotent where noted):
- `answer_prompt(session, journal_id, prompt_id, entry_id) -> Prompt`: set
  `state=answered`, `about_entry_id`… no — the link lives on the entry
  (`answered_prompt_id`); here just set `state=answered`. Guard: prompt exists in journal,
  not deleted. Idempotent if already answered.
- `skip_prompt(session, journal_id, prompt_id) -> Prompt`: `state=skipped`. Idempotent.
- `snooze_prompt(session, journal_id, prompt_id, *, until: datetime) -> Prompt`: set
  `state=snoozed`, `snooze_until=until` (must be aware UTC future; reject naive/past with
  `ConflictStateError`). Waking a snooze back to `pile` is handled by the cadence job / a
  `wake_due_snoozes` helper (`state=snoozed AND snooze_until <= now → pile`).
- `return_to_pile(session, journal_id, prompt_id) -> Prompt`: **shuffle's move** — set
  `state=pile`, `offered_at=None`. Used by "a different question".
- `compose_custom(session, journal_id, *, text, author_person_id) -> Prompt`: create
  `source=custom, state=pile`, `template_text=text`, `rendered_text=text`,
  `position=(max position in journal's custom pile)+1`, `author_person_id`. Returns it.
- `reorder_custom(session, journal_id, prompt_id, *, position: int) -> Prompt`: set
  `position`; only for `source=custom`.
- `retire_prompt(session, journal_id, prompt_id) -> Prompt`: `soft_delete(prompt)` (30-day
  trash discipline; never hard delete). Idempotent.

### Step 5 — Shuffle composite
**Model:** opus — composes Step 3+4; the exclude-the-returned-id rule is the tricky bit.
- `shuffle_current(session, journal_id) -> Prompt | None`: read `current_offered`; if present,
  `return_to_pile` it and call `offer_next(exclude_ids=(returned.id,))` so the same question
  is not immediately re-offered; if absent, plain `offer_next()`. Returns the new offered
  prompt. This is what the phase-3 "a different question" endpoint calls.

## Tests

New `backend/tests/test_prompt_service.py`. Uses `session` fixture + Step 1 factories.

| Test | Setup | Expected result |
|---|---|---|
| `test_pile_custom_over_reservoir` | 1 reservoir-pile + 2 custom-pile prompts | `list_pile` returns both customs (by position) before the reservoir one |
| `test_pile_custom_position_order` | 3 custom prompts positions 2,0,1 | order is 0,1,2 |
| `test_draw_excludes_used_reservoir` | draw twice | second draw's `reservoir_prompt_id` ≠ first's |
| `test_draw_rotates_categories` | reservoir loaded, draw 3× | the 3 drawn categories are distinct (rotation) while categories remain |
| `test_draw_skips_variable_prompts` | reservoir row with `{name}` text | never chosen by `draw_reservoir` |
| `test_draw_none_when_exhausted` | tiny reservoir all used | returns `None` |
| `test_offer_next_precedence` | 1 custom-pile + reservoir available | offers the custom, not a draw |
| `test_shuffle_returns_old_to_pile` | offered reservoir prompt, then `shuffle_current` | old prompt is `state=pile`, `offered_at is None`; new offered ≠ old |
| `test_snooze_rejects_past` | `snooze_prompt(until=past)` | raises `ConflictStateError` |
| `test_wake_due_snoozes` | snoozed prompt `snooze_until` in past | after wake, `state=pile` |
| `test_answer_marks_answered` | offered prompt, `answer_prompt` | `state=answered`; idempotent on repeat |
| `test_retire_soft_deletes` | `retire_prompt` | `deleted_at` set; row still present |
| `test_non_journaler_forbidden` | prompt in another's journal | write raises `NotFoundError`/`ForbiddenError` per guard |

## Verification

```
cd backend && uv run pytest tests/test_prompt_service.py -x -q
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
```
