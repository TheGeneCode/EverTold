# Plan: Life facts & personalization — Phase 6: Fan-out composition, preview & queue API

## Phase Context

Phase 6 of 8. Phase 2 built `expand()` and `FanoutPlan`; phase 5 added
`prompt.source_fact_id`, `prompt.render_context`, and `PromptState.template`, and made
`compose_custom` reject a fan-out template outright.

This phase is the answer to that rejection: services that preview and then queue a fan-out, and
the REST endpoints both the Journaler and the Steward call. After it, "a memory of each
sibling" becomes four real pile prompts, each linked to its sibling and its parent template.

Run this after `life-facts-personalization-phase-05.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `plans/life-facts-personalization/strategy-life-facts-personalization.md` for why fan-out
queueing is online-only.

## Context

Fan-out is the one composer action that creates more than it shows, so it must never surprise
anyone: the preview says exactly how many questions and exactly which ones, and only then does
anything land in an elder's pile. Freezing each child's `rendered_text` at that moment is what
makes "collections update later fan-outs, not already-queued ones" true by construction.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| `expand`, `FanoutPlan`, `FanoutInstance`, `is_fanout`, `render` | `backend/src/evertold/prompts/template.py` (phases 1–2) |
| `build_context` | `from evertold.prompts.facts import build_context` |
| Eligible facts | `from evertold.facts.service import confirmed_facts` |
| Position-at-the-bottom rule, `prompt_id` passthrough, logging shape | `backend/src/evertold/prompts/service.py::compose_custom` |
| Guards | `from evertold.journals.service import ConflictStateError, _require_journaler` |
| Journaler prompt router | `backend/src/evertold/api/prompts.py` |
| Steward-writes-as-journaler pattern | `backend/src/evertold/api/admin.py:303-366` |
| Text length cap that the composer already matches (280) | `backend/src/evertold/api/schemas.py::PromptComposeIn` |
| Online-only Steward REST client | `frontend/src/lib/api/adminPrompts.ts` |
| Journaler online REST client | `frontend/src/lib/api/prompts.ts` |

## Approach

`preview_fanout` is a read-only function returning the phase-2 `FanoutPlan` — no writes, no
lock, safe to call on every keystroke behind a debounce. `compose_fanout` takes the same input
and does the writing: one parent in `state=template`, then one child per instance, all inside a
single `session.commit()` so a fan-out is atomic — four questions or none, never two.

Children are appended to the bottom of the custom pile in the plan's order (oldest sibling
first, per phase 1's `_sort_key`), so the elder meets them in a natural sequence.

A non-fan-out template passed to `compose_fanout` falls through to `compose_custom` rather than
erroring: the composer UI decides which to call from the same text box, and a boundary that
raises on the common case would be a trap.

## Implementation Steps

### Step 1 — Add the fan-out services to `backend/src/evertold/prompts/service.py`
**Model:** opus — atomicity across N rows, the parent's own field values, and the fall-through rule are all design calls.

```python
@dataclass(frozen=True)
class FanoutPreview:
    """What a fan-out would queue, ready to serialize. Writes nothing."""

    is_fanout: bool
    relation: str | None
    count: int
    instances: tuple[FanoutInstance, ...]
    resolved: bool
    missing: frozenset[str]
    # The plain render, for a template that turns out not to be a fan-out at all — the
    # composer shows one preview box either way.
    rendered_text: str


def journal_context(session: Session, journal_id: str) -> FactContext:
    """The `FactContext` for one journal. The single place facts become a render input."""


def preview_fanout(session: Session, journal_id: str, *, template_text: str) -> FanoutPreview:
    """Plan a composition without writing anything. Safe to call on every keystroke.

    System function with no guard: the routers guard, exactly as `list_pile` and
    `draw_reservoir` do.
    """


def compose_fanout(
    session: Session,
    person_id: str,
    journal_id: str,
    *,
    template_text: str,
    author_person_id: str,
) -> list[Prompt]:
    """Queue one question per collection member, plus the parent that produced them.

    A non-fan-out template falls through to `compose_custom`, which returns a single-item
    list — the composer calls one endpoint regardless of what was typed.

    Everything lands in one transaction: an interrupted fan-out that queued two of four
    siblings would be a pile an elder cannot make sense of and a Steward cannot repair.

    Each child freezes `rendered_text` at this instant and records its source fact, so a
    sibling added tomorrow appears in tomorrow's fan-out and nowhere else. That is the whole
    of "collections update later fan-outs, not already-queued ones" — there is no
    re-rendering path to guard.
    """
```

Behaviour `compose_fanout` must implement:

1. `_require_journaler(session, person_id, journal_id)` first.
2. `plan = preview_fanout(...)`. If `plan.relation is None and not plan.is_fanout`, return
   `[compose_custom(...)]`.
3. `plan.relation is None and plan.missing == {"multiple_collections"}` →
   `ConflictStateError("A question can ask about one group at a time — try just siblings, or just children.")`
4. `plan.count == 0` →
   `ConflictStateError("We don't know about anyone in that group yet — add them first and try again.")`
5. Otherwise: read `max_position` for this journal's live custom prompts once (the same query
   `compose_custom` uses), then build the parent
   ```python
   parent = Prompt(
       journal_id=journal_id,
       author_person_id=author_person_id,
       source=PromptSource.custom,
       state=PromptState.template,
       template_text=template_text,
       rendered_text=template_text,   # a template is its own display text; never blank
       position=0,
       render_context={"relation": plan.relation, "count": plan.count, "engine": 1},
   )
   ```
   `session.add(parent)`, `session.flush()` for the id, then one child per instance with
   `state=PromptState.pile`, `parent_prompt_id=parent.id`,
   `source_fact_id=instance.fact_id`, `template_text=template_text`,
   `rendered_text=instance.text`, `position=max_position + 1 + index`, and
   `render_context={"fact_ids": list(instance.used_fact_ids), "missing": sorted(plan.missing), "engine": 1}`.
6. One `session.commit()` after every child is added, then a single `logger.info` naming the
   parent id, the relation, and the count.
7. Return `[parent, *children]`.

Note for the implementer: the flush-then-add ordering matters. The `before_flush` rev-stamping
listener assigns each row its own rev (see `test_sync_conventions.py::
test_multi_object_flush_gets_distinct_revs`), so parent and children get distinct revs and the
sync cursor pages them correctly. Do **not** try to batch them into one insert.

### Step 2 — Add the API schemas
**Model:** sonnet — four small Pydantic models directly modelled on the neighbouring prompt schemas.

`backend/src/evertold/api/schemas.py`, after `PromptReorderIn`:

- `PromptPreviewIn` — `template_text: str = Field(min_length=1, max_length=280)` with the same
  strip-then-validate validator `PromptComposeIn` uses.
- `FanoutInstanceOut` — `fact_id: str`, `fact_name: str`, `text: str`.
- `PromptPreviewOut` — `is_fanout: bool`, `relation: str | None`, `count: int`,
  `instances: list[FanoutInstanceOut]`, `resolved: bool`, `missing: list[str]`,
  `rendered_text: str`. Docstring must state that `count` is what the composer renders as
  "This will become 4 questions".
- `FanoutComposeIn` — same single field as `PromptPreviewIn` (a separate model so the two
  endpoints can diverge without a breaking change).
- `FanoutComposeOut` — `parent: PromptOut | None`, `prompts: list[PromptOut]`. `parent` is
  `None` when the template turned out not to be a fan-out.

### Step 3 — Journaler endpoints
**Model:** sonnet — two routes following the exact shape of the existing `draw_prompt` route in the same file.

`backend/src/evertold/api/prompts.py`:

- `POST /journals/{journal_id}/prompts/preview` → `PromptPreviewOut`. `_require_journaler`
  first (same reasoning as `todays_prompt`: a stranger must not learn a real journal id from
  the difference between 404 and a preview), then `preview_fanout`.
- `POST /journals/{journal_id}/prompts/fanout` → `FanoutComposeOut`, status 201.
  `compose_fanout` with `author_person_id=current.person.id`.

Both docstrings must say this path is online-only by design and point at the strategy doc's
reasoning, so a later reader does not "fix" it by adding an outbox verb.

### Step 4 — Steward endpoints
**Model:** sonnet — two routes copied from the `# --- prompts ---` block's established Steward pattern.

`backend/src/evertold/api/admin.py`, in the existing `# --- prompts ---` section:

- `POST /admin/journals/{journal_id}/prompts/preview` → `PromptPreviewOut`
- `POST /admin/journals/{journal_id}/prompts/fanout` → `FanoutComposeOut`, 201, calling
  `compose_fanout(db, journal.journaler_person_id, journal_id, template_text=…,
  author_person_id=current.person.id)` — the same "write as the journaler, record the real
  author" rule the surrounding routes already document.

### Step 5 — Front-end API clients
**Model:** haiku — four thin `request()` wrappers with no logic, mirroring the file's existing exports.

- `frontend/src/lib/api/prompts.ts`: add the `Prompt` interface's `source_fact_id`,
  `parent_prompt_id`, and `render_context` fields (they now arrive on the wire); export
  `previewPrompt(journalId, templateText)` and `composeFanout(journalId, templateText)`, plus
  the `PromptPreview` / `FanoutInstance` TypeScript interfaces mirroring the schemas.
- `frontend/src/lib/api/adminPrompts.ts`: `previewJournalPrompt` and `composeJournalFanout`
  hitting the `/admin/...` twins. Re-export the shared `PromptPreview` type from
  `$lib/api/prompts` rather than redeclaring it.

### Step 6 — Tests
**Model:** sonnet — a new service suite plus API cases, all enumerated below; the fan-out atomicity and ordering assertions need care.

New `backend/tests/test_prompt_fanout.py` (service, uses `db_session`) and additions to
`backend/tests/test_prompt_api.py` + `backend/tests/test_admin_prompts.py`.
New `frontend/src/lib/api/prompts.test.ts` cases (mock `fetch`, matching
`adminPrompts.test.ts`'s existing style).

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_preview_reports_count_and_instances` | 4 siblings, `"A memory of {each sibling}?"` | `is_fanout=True`, `count == 4`, instance texts name each sibling |
| `test_preview_writes_nothing` | same, then `list_all_prompts` | pile unchanged, no new rows |
| `test_preview_non_fanout_returns_rendered_text` | `"What was {hometown} like?"` | `is_fanout=False`, `count == 0`, `rendered_text` concrete |
| `test_preview_empty_collection_reports_missing` | no siblings | `count == 0`, `resolved=False`, `missing == {"sibling"}` |
| `test_preview_two_collections_reports_multiple` | `"{each sibling} and {each child}"` | `missing == {"multiple_collections"}` |
| `test_compose_fanout_queues_one_prompt_per_sibling` | 4 siblings | 4 pile prompts + 1 template parent |
| `test_compose_fanout_links_source_fact` | same | each child's `source_fact_id` matches its sibling |
| `test_compose_fanout_links_parent` | same | each child's `parent_prompt_id` is the parent's id |
| `test_compose_fanout_parent_is_template_state` | same | parent `state == template`, absent from `list_pile` and `list_all_prompts` |
| `test_compose_fanout_positions_are_sequential` | pile already holds 2 custom prompts | children take positions 2, 3, 4, 5 in oldest-sibling-first order |
| `test_compose_fanout_freezes_text` | queue, then rename a sibling | queued `rendered_text` unchanged |
| `test_compose_fanout_later_run_picks_up_new_sibling` | queue 4, add a 5th sibling, queue again | second run produces 5 children; the first 4 are untouched |
| `test_compose_fanout_is_atomic` | force a failure on the third child (monkeypatch `session.add`) | no parent and no children persist |
| `test_compose_fanout_empty_collection_refused` | no siblings | `ConflictStateError`, nothing written |
| `test_compose_fanout_two_collections_refused` | `"{each sibling} and {each child}"` | `ConflictStateError`, nothing written |
| `test_compose_fanout_falls_through_for_plain_text` | `"What was 1972 like?"` | one prompt returned, no parent, `state == pile` |
| `test_compose_fanout_requires_journaler` | another person | `ForbiddenError`/`NotFoundError` |
| `test_compose_fanout_rows_get_distinct_revs` | 4 siblings | parent and 4 children hold 5 distinct revs |
| `test_api_journaler_preview_returns_count` | `POST …/prompts/preview` | 200, `count == 4` |
| `test_api_journaler_preview_404_for_stranger` | unrelated person | 404 |
| `test_api_journaler_fanout_returns_201` | `POST …/prompts/fanout` | 201, `prompts` length 4, `parent` present |
| `test_api_preview_rejects_blank_template` | `{"template_text": "   "}` | 422 |
| `test_api_preview_rejects_overlong_template` | 281 characters | 422 |
| `test_api_admin_preview_and_fanout` | steward on someone else's journal | 200 / 201, children's `author_person_id` is the Steward, `journal_id` is the elder's |
| `test_api_admin_fanout_rejects_non_steward` | journaler hits the admin route | 403 |
| `previewPrompt posts the template text` (vitest) | mocked fetch | POSTs to `/journals/{id}/prompts/preview` with the right body |
| `composeFanout returns parsed prompts` (vitest) | mocked 201 response | returns `{ parent, prompts }` typed correctly |

Shared fixture paths: `backend/tests/conftest.py`, `backend/tests/factories.py`;
`frontend` uses the `server` Vitest project (`src/**/*.test.ts` outside `src/lib/sync`).

## Verification

```powershell
cd backend
uv run pytest tests/test_prompt_fanout.py tests/test_prompt_api.py tests/test_admin_prompts.py -x -q
uv run ruff check src/evertold tests
uv run ruff format --check src/evertold tests
uv run pytest -q
```

```powershell
cd frontend
npm run test:unit -- --run src/lib/api
npm run check
npm run lint
```
