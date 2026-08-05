# Plan: Demo / Test Environment Seeder — Phase 2: Content Matrix

## Phase Context

Phase 2 of 3. Phase 1 established the `evertold.demo_seed` package — the reset/backup guard,
the cast (Steward, 2 Journalers, 4 Viewers, audiences, grants, claim links, device sessions),
the life facts, and the console/JSON report.
This phase fills the journals with content: entries covering every combination of status,
visibility, trash state and date precision, a conflict-copy pair, prompts in every `PromptState`
including a fan-out, and a `--bulk N` generator for paging and search volume.
Run this after `demo-seed-phase-01.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `plans/demo-seed/strategy-demo-seed.md` for stack decisions and the full architecture tree.

## Context

A seeded cast with empty journals proves only that sign-in works. The point of the demo
environment is to click through *sharing*: to open Ruth's feed and confirm she cannot see the
private entry, to find the trashed entry in the Journaler's trash and nowhere else, to see a
fan-out question about each sibling sitting in the pile. This phase produces exactly that data,
written through the same service functions the API calls, so `entry_fts` is populated, `rev` is
stamped, and answer links between prompts and entries are atomic.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Entry lifecycle | `from evertold.journals.service import create_entry, publish_entry, set_visibility, trash_entry, create_conflict_copy` |
| Entry enums | `from evertold.models import EntryStatus, Visibility, OccurredPrecision` |
| Prompt lifecycle | `from evertold.prompts.service import draw_reservoir, return_to_pile, ensure_offered, compose_custom, compose_viewer_prompt, compose_fanout, snooze_prompt, skip_prompt, retire_prompt` |
| Prompt enums | `from evertold.models import PromptState, PromptSource` |
| Time | `from evertold.models.base import utcnow` |
| The world container filled in phase 1 | `from evertold.demo_seed.personas import DemoWorld` (`entry_ids`, `prompt_ids` dicts are already declared and empty) |
| Where the CLI wires new stages | `backend/src/evertold/demo_seed/__main__.py` (`main()` step 4) |
| Where counts are printed | `backend/src/evertold/demo_seed/report.py` (`print_report`) |

## Approach

Two new modules — `entries.py` and `prompts.py` — each exposing one `seed_*(session, world)`
function that walks a table of specs and calls the service layer in lifecycle order
(`create_entry` → `publish_entry` → `set_visibility` → `trash_entry`). Every seeded row is
recorded in `world.entry_ids` / `world.prompt_ids` under a stable key so the tests assert on
named rows rather than positions. `bulk.py` is separate because it is optional volume, not
fixture semantics, and uses a fixed-seed `random.Random(1979)` so two runs produce identical
filler. Prompt piling deserves a note: `draw_reservoir` *offers* the question it draws, and
`current_offered` / `_journal_offer_lock` treat "offered" as a per-journal singleton — so a pile
of reservoir questions is built by drawing and immediately calling `return_to_pile`, with a
single `ensure_offered` at the very end leaving exactly one live "today's question".

## Implementation Steps

### Step 1 — `backend/src/evertold/demo_seed/entries.py` (new), Marjorie's matrix
**Model:** opus — visibility and trash ordering is the security-relevant part of the fixture; a wrong order silently produces a share that does not exist.

`seed_entries(session: Session, world: DemoWorld) -> None`. All calls use
`world.person_ids["marjorie"]` as `person_id` — entry writes are journaler-only
(`_require_journaler`), so the Steward cannot author these.

Write a module-level tuple of specs and a loop, rather than 17 hand-copied call sites:

```python
@dataclass(frozen=True)
class EntrySpec:
    key: str
    title: str | None
    body: str
    publish: bool = True
    visibility: Visibility = Visibility.standing
    share_audiences: tuple[str, ...] = ()   # audience *names* on this journal
    share_people: tuple[str, ...] = ()      # persona keys
    trash: bool = False
    occurred_precision: OccurredPrecision = OccurredPrecision.unknown
    occurred_start: date | None = None
    occurred_end: date | None = None
    era_label: str | None = None
```

Marjorie's specs (`world.journal_ids["marjorie"]`), keys exactly as written — the tests use them:

| key | status | visibility | shares | trash | dates |
|---|---|---|---|---|---|
| `draft_standing` | draft | standing | — | no | unknown |
| `draft_private` | draft | private | — | no | unknown |
| `published_standing` | published | standing | — | no | exact `1959-08-14` |
| `published_private` | published | private | — | no | year `1961-01-01` |
| `custom_audience` | published | custom | audience `Grandchildren` | no | unknown |
| `custom_person` | published | custom | person `ruth` | no | unknown |
| `custom_audience_and_person` | published | custom | audience `Just Ruth` + person `alan` | no | unknown |
| `trashed_published` | published | standing | — | **yes** | unknown |
| `trashed_draft` | draft | standing | — | **yes** | unknown |
| `dated_range` | published | standing | — | no | range `1968-06-01` → `1972-09-30` |
| `dated_era` | published | standing | — | no | era, `era_label="When the children were small"` |
| `untitled` | published | standing | — | no | unknown (`title=None`) |
| `long_read` | published | standing | — | no | unknown (body ≈ 900 words, see below) |
| `conflict_parent` | published | standing | — | no | unknown |

Bodies: three to six plain sentences each, in Marjorie's voice, and **distinct enough to be
searchable** — give each one an unusual noun (`"the icebox"`, `"the Ferris wheel"`,
`"Biscuit"`) so FTS queries in the Find screen return one obvious hit. `long_read` is a single
long paragraph built as a module constant, not generated, so it is stable across runs.

Per-spec order of operations — getting this wrong is the failure mode:

1. `entry = create_entry(session, marjorie_id, journal_id, title=..., body=..., visibility=spec.visibility, occurred_precision=..., occurred_start=..., occurred_end=..., era_label=...)`
   — note `create_entry` always produces a **draft** regardless of anything else.
2. If `spec.publish`: `publish_entry(session, marjorie_id, entry.id)`.
3. If `spec.visibility is Visibility.custom`: `set_visibility(session, marjorie_id, entry.id, visibility=Visibility.custom, audience_ids=[world.audience_ids[("marjorie", n)] for n in spec.share_audiences], person_ids=[world.person_ids[k] for k in spec.share_people])`.
   `set_visibility` calls `_require_writable_entry`, which **rejects a trashed entry** — so this
   must run before step 4, never after.
4. If `spec.trash`: `trash_entry(session, marjorie_id, entry.id)`.
5. `world.entry_ids[spec.key] = entry.id`.

Then, outside the loop, the conflict pair:

```python
parent = session.get(Entry, world.entry_ids["conflict_parent"])
copy = create_conflict_copy(
    session,
    parent,
    fields={"body": parent.body + "\n\nI wrote this again on the iPad before it synced."},
)
world.entry_ids["conflict_copy"] = copy.id
```

The copy lands `draft` + `private` by construction — that is deliberate in
`create_conflict_copy` and must not be "fixed" here.

### Step 2 — `backend/src/evertold/demo_seed/entries.py`, Harold's journal
**Model:** sonnet — the same loop against a second, much smaller spec table.

Four specs on `world.journal_ids["harold"]`, authored as `world.person_ids["harold"]`, keys
prefixed `harold_`:

| key | status | visibility | shares |
|---|---|---|---|
| `harold_published_standing` | published | standing | — |
| `harold_published_second` | published | standing | — |
| `harold_draft` | draft | standing | — |
| `harold_custom_person` | published | custom | person `sam` |

Reuse the same loop by parameterising it on `(journaler_key, specs)`; do not copy the loop body.

### Step 3 — `backend/src/evertold/demo_seed/prompts.py` (new)
**Model:** opus — the offered/pile singleton dance and the atomic answer link are both easy to get subtly wrong.

`seed_prompts(session: Session, world: DemoWorld) -> None`, on Marjorie's journal unless noted.

In this order:

1. **Reservoir pile (3).** Three times: `prompt = draw_reservoir(session, journal_id)`; if not
   `None`, `return_to_pile(session, marjorie_id, journal_id, prompt.id)` and record it. Drawing
   *offers*, so returning to the pile immediately is what builds a pile rather than a queue of
   offered questions. Guard for `None` (the reservoir can run dry against a small fact set) and
   simply stop early rather than raising.
2. **Journaler-written custom.** `compose_custom(session, marjorie_id, journal_id, text="What did the kitchen in {hometown} smell like on a Sunday?", author_person_id=marjorie_id)` → key `custom_by_journaler`. The `{hometown}` token exercises rendering; phase 1 seeded the fact.
3. **Steward-composed on the Journaler's behalf.** Same call with
   `person_id=marjorie_id` but `author_person_id=world.steward_id` → key `custom_by_steward`.
   (`compose_custom` guards on `_require_journaler(person_id)`; the *author* is who the pile
   shows as "From …". This is the Steward path the admin composer uses.)
4. **Viewer follow-up on an entry.**
   `compose_viewer_prompt(session, world.person_ids["ruth"], journal_id, text="You mentioned the Ferris wheel — how old were you that summer?", about_entry_id=world.entry_ids["published_standing"])` → key `followup_from_ruth`. Its `source` becomes `followup` automatically. The entry **must be published and visible to Ruth**, or `get_entry` raises `NotFoundError` — `published_standing` qualifies, a draft or private one would not.
5. **Viewer free-standing ask.**
   `compose_viewer_prompt(session, world.person_ids["alan"], journal_id, text="What was Grandad like when you first met him?")` → key `ask_from_alan`.
6. **Snoozed.** Compose one more custom, then
   `snooze_prompt(session, marjorie_id, journal_id, prompt.id, until=utcnow() + timedelta(days=3))` → key `snoozed`. `until` must be aware and in the future or `ConflictStateError` is raised.
7. **Skipped.** Compose one more custom, then `skip_prompt(...)` → key `skipped`.
8. **Retired (trashed).** Compose one more custom, then `retire_prompt(...)` → key `retired`.
9. **Fan-out.**
   `children = compose_fanout(session, marjorie_id, journal_id, template_text="What do you remember most about {each sibling}?", author_person_id=marjorie_id)`. Phase 1 seeded two siblings (Alan, Ruth), so this queues a `PromptState.template` parent plus two children. Record the child ids under `fanout_child_0` / `fanout_child_1` and the parent (via `children[0].parent_prompt_id`) under `fanout_parent`.
10. **Answered.** Compose one more custom → then create the answering entry through
    `create_entry(session, marjorie_id, journal_id, title="Answering that question", body=..., answered_prompt_id=prompt.id)` and `publish_entry(...)`. `create_entry` flips the prompt to
    `answered` in the same commit — do **not** also call `answer_prompt`. Record the prompt as
    `answered` and the entry as `answered_entry`. Publishing is also what raises the Viewer
    notification via `notifications.record_answer`, so Ruth and Alan get real bells.
11. **Today's question.** Finally `ensure_offered(session, journal_id)` → key `offered`. Run it
    last so the journal ends with exactly one live offered question.

Harold's journal: `ensure_offered` only, so his home screen is not blank.

### Step 4 — `backend/src/evertold/demo_seed/bulk.py` (new)
**Model:** sonnet — self-contained generator with a fixed seed, verified by a count assertion.

`seed_bulk(session: Session, world: DemoWorld, count: int) -> int` — returns how many entries
were written. No-op returning `0` when `count <= 0`.

- `rng = random.Random(1979)` — module-level constant `BULK_SEED = 1979`, so reruns match.
- Word pools as module constants: `_SUBJECTS`, `_PLACES`, `_OBJECTS` (10–15 entries each, plain
  domestic nouns fitting the product's voice).
- For each `i in range(count)`:
  - `title = f"{rng.choice(_SUBJECTS).capitalize()} at {rng.choice(_PLACES)}"`
  - `body` = 4–8 sentences assembled from the pools; include the index (`f"(memory {i + 1})"`)
    so a search for a specific one is possible.
  - `year = rng.randint(1948, 2004)`; `occurred_precision=OccurredPrecision.year`,
    `occurred_start=date(year, rng.randint(1, 12), 1)`.
  - `create_entry(...)` then `publish_entry(...)` on Marjorie's journal as Marjorie — going
    through the service is what populates `entry_fts`, which is the whole point of bulk data.
- Commit is handled per call by the service functions; do not add another.
- Log once at the end: `logger.info("Seeded %d bulk entries", count)`.

### Step 5 — Wire into the CLI and the report
**Model:** opus — small but cross-cutting; a wrong call order here yields a half-seeded database.

In `backend/src/evertold/demo_seed/__main__.py`, extend `main()` step 4 to:

```python
with db.session_scope() as session:
    world = seed_people(session)
    seed_facts(session, world)
    seed_entries(session, world)
    seed_prompts(session, world)
    bulk_written = seed_bulk(session, world, args.bulk)
```

`--bulk N` was accepted-and-ignored in phase 1; remove the "reserved" wording from its help text
and document it as "extra filler entries on Marjorie's journal, for paging and search testing".
Order matters: `seed_prompts` reads `world.entry_ids["published_standing"]` for the follow-up, so
it must run after `seed_entries`; `seed_bulk` runs last so filler never becomes a follow-up target.

In `backend/src/evertold/demo_seed/report.py`, extend `print_report` with a summary block above
the persona table:

```
  Seeded  18 entries (2 in the trash, 1 conflict copy), 12 questions, 14 life facts
          + 200 bulk entries
```

Counts come from querying the session (pass the counts into `print_report` as a small
`dict[str, int]` rather than re-opening a session inside the report module). Add the same counts
to the JSON manifest under a `"counts"` key so the phase-3 launcher can echo them.

### Step 6 — `backend/tests/test_demo_seed_content.py` (new)
**Model:** haiku — bulk test generation straight from the Tests table, against the existing `db_session` fixture.

Shared module-level fixture that seeds once per test module is *not* appropriate here (each test
needs its own `tmp_path` database) — use a plain helper:

```python
def _seeded(session: Session) -> DemoWorld:
    world = seed_people(session)
    seed_facts(session, world)
    seed_entries(session, world)
    seed_prompts(session, world)
    return world
```

Visibility assertions must go through `journals.service.list_entries` or
`visible_entry_filter(person_id)` — never a hand-written query — so the test verifies the real
predicate.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_entry_matrix_covers_every_status_and_visibility` | `_seeded` | Marjorie's journal has ≥14 entries; the set of `(status, visibility)` pairs includes all of `(draft, standing)`, `(draft, private)`, `(published, standing)`, `(published, private)`, `(published, custom)` |
| `test_two_entries_are_in_the_trash` | `_seeded` | Exactly 2 entries on Marjorie's journal have `deleted_at` set; their keys are `trashed_published` and `trashed_draft` |
| `test_conflict_copy_is_draft_private_and_linked` | `_seeded` | The `conflict_copy` entry has `conflict_of_entry_id == entry_ids["conflict_parent"]`, `status == draft`, `visibility == private` |
| `test_journaler_sees_every_entry_including_trash` | `_seeded`, `visible_entry_filter(marjorie_id)` | Every seeded Marjorie entry is visible, trashed ones included |
| `test_ruth_sees_standing_and_her_shares_only` | `_seeded`, `visible_entry_filter(ruth_id)` | Includes `published_standing`, `custom_person`, `custom_audience_and_person`; excludes `draft_standing`, `draft_private`, `published_private`, `trashed_published`, `custom_audience`, `conflict_copy` |
| `test_dana_sees_no_standing_entries` | `_seeded`, `visible_entry_filter(dana_id)` | `published_standing` is **not** visible (grant without default-audience membership); `custom_audience` **is** |
| `test_alan_sees_both_journals` | `_seeded`, `list_journals(session, alan_id)` | Two journals returned |
| `test_sam_sees_only_harolds_journal` | `_seeded`, `visible_entry_filter(sam_id)` | `harold_published_standing` and `harold_custom_person` visible; no Marjorie entry visible |
| `test_no_viewer_can_reach_a_trashed_entry` | `_seeded`, loop every viewer through `visible_entry_filter` | Neither trashed entry appears for any viewer |
| `test_entries_are_indexed_for_search` | `_seeded`, `search.service` query for `"Ferris wheel"` as Marjorie | At least one hit, and it is `published_standing` |
| `test_prompt_matrix_covers_every_state` | `_seeded` | The set of `PromptState` values on Marjorie's journal includes `pile`, `offered`, `answered`, `skipped`, `snoozed`, `template`; exactly one prompt is `offered` |
| `test_fanout_queued_one_child_per_sibling` | `_seeded` | Two prompts share the `fanout_parent` id in `parent_prompt_id`; their `rendered_text` mentions Alan and Ruth respectively; the parent is `PromptState.template` |
| `test_followup_points_at_a_visible_published_entry` | `_seeded` | `followup_from_ruth` has `source == PromptSource.followup`, `about_entry_id == entry_ids["published_standing"]`, `author_person_id == ruth_id` |
| `test_answered_prompt_is_linked_to_its_entry` | `_seeded` | The `answered` prompt has `state == answered`, and the `answered_entry` has `answered_prompt_id` equal to it |
| `test_retired_prompt_is_soft_deleted_not_gone` | `_seeded` | The `retired` prompt row still exists with `deleted_at` set |
| `test_publishing_an_answer_notified_the_viewers` | `_seeded` | At least one `Notification` row exists for Ruth or Alan |
| `test_bulk_writes_the_requested_count` | `_seeded`, `seed_bulk(session, world, 25)` | Returns `25`; Marjorie's published entry count grows by exactly 25 |
| `test_bulk_is_deterministic` | `seed_bulk(..., 10)` into two separate `tmp_path` databases | The two sorted title lists are identical |
| `test_bulk_zero_is_a_no_op` | `seed_bulk(session, world, 0)` | Returns `0`; entry count unchanged |

## Verification

```powershell
cd backend; uv run pytest tests/test_demo_seed_content.py -x -q
cd backend; uv run pytest -x -q
cd backend; uv run ruff check src tests; uv run ruff format --check src tests
```

Manual smoke:

```powershell
cd backend; uv run python -m evertold.demo_seed --force --bulk 200 --json ../.demo/personas.json
just dev-api     # terminal 1
just dev-web     # terminal 2
```

Open Marjorie's `/join#…` link and confirm the journal shows drafts, published entries, a
non-empty trash, a "today's question", and a pile containing questions attributed to Ruth and
Alan plus two fan-out siblings. Then open Ruth's link in a private window and confirm her feed
omits every draft, private and trashed entry.
