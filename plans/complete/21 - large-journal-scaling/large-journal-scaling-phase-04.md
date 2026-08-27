# Plan: Large-journal scaling — Phase 4: Seeded perf budgets

## Phase Context

Phase 4 of 4. Phases 1–3 bounded the growing REST lists and caught the clients up. This phase is
the part that keeps it true: a pytest module that seeds a 3,000-entry journal and gates
list / search / sync-pull latency, running inside the ordinary backend gate (`just test-api`) so
a regression is caught on the push that causes it rather than by somebody noticing the app got
slow a year later.

Run this after `large-journal-scaling-phase-03.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

Strategy index: `plans/large-journal-scaling/strategy-large-journal-scaling.md`.

## Context

`ENGINEERING-IMPROVEMENTS.md` item 5 ends with "the perf smoke test is the part that keeps it
true". `frontend/e2e/perf.spec.ts` already covers throttled *browser* timings at 500 entries,
but it is nightly-only (`e2e.yml` runs on a cron, deliberately not on push) and cannot measure
sync-pull in isolation. `ci.yml` is pinned by
`backend/tests/test_ci_workflow.py::test_ci_workflow_runs_the_local_gate` to exactly five `just`
recipes, so a new CI job would mean changing that guard — a pytest module inside the existing
suite gates on every push and PR with no workflow change at all.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The deterministic filler corpus (`BULK_SEED = 1979`, `_SUBJECTS`/`_PLACES`/`_OBJECTS`) | `backend/src/evertold/demo_seed/bulk.py` |
| Timing-test house style: `time.perf_counter()`, a `logger.info` with the figures, a slack bound with a comment saying why a tight one flakes | `backend/tests/test_sync_push_bulk.py` |
| The paged entry list under test | `backend/src/evertold/journals/service.py::list_entries` (phases 1–2) |
| Search under test (already bounded: `MAX_HITS = 50`, `MAX_CANDIDATES = 500`) | `backend/src/evertold/search/service.py::search` |
| Sync pull under test (already paged on `rev`) | `backend/src/evertold/sync/service.py::pull` |
| rev stamping — the reason seeding must go through the ORM | `backend/src/evertold/db.py` (registers `before_flush`) → `backend/src/evertold/sync/revision.py::stamp_sync_columns` |
| FTS index population — trigger-driven, so an ORM insert is enough | `backend/alembic/versions/1312f37a0f4b_v1_schema.py` (`entry_fts_ai`) |
| Fixtures and factories | `backend/tests/conftest.py` (`db_session`), `backend/tests/factories.py` (`make_person`, `make_journal`, `make_audience`, `make_grant`) |
| The word the corpus guarantees a search hit on | `"quilt"` — `_SUBJECTS` contains `"grandma's quilt"` (`frontend/e2e/perf.spec.ts` relies on the same fact) |

## Approach

Extract `bulk.py`'s row-building loop into a `bulk_entry_fields(count)` generator returning plain
field values, so the service-layer seeder and the test seeder share one corpus rather than two
that drift. The test seeder then builds `Entry` ORM objects and `session.add_all`s them in chunks
— **not** a Core `insert()`, because Core bypasses the `before_flush` listener that stamps `rev`,
and an unstamped row is invisible to `sync/service.py::pull` (`rev > cursor`), which would make
the pull budget pass vacuously against an empty page.

Two kinds of assertion, because either alone is weak. Absolute budgets are what the item asks for
and are set with the same generous slack `test_sync_push_bulk.py` argues for — a flaky perf gate
gets deleted within a month, which is worse than no gate. A **flatness** ratio (page-1 cost at
3,000 rows against page-1 cost at 250) is the assertion that actually catches the regression this
work exists to prevent: an unbounded list scales with the journal, a bounded one does not.

Every timing assertion is preceded by a non-vacuity assertion — the page really holds 100 items,
the search really found hits, the pull really returned rows. A perf test that measures nothing
and passes is the standard failure mode for this kind of module.

## Implementation Steps

**Model profile:** 1 opus · 3 sonnet · 0 haiku — assumes `/implement-plan` runs on Sonnet;
the `opus` step escalates to a subagent.

### Step 1 — Extract the corpus generator from `bulk.py`

**Model:** sonnet — a mechanical extraction with existing tests (`test_demo_seed.py`,
`test_demo_seed_content.py`) pinning the output byte-for-byte.

File: `backend/src/evertold/demo_seed/bulk.py`.

Add above `seed_bulk`:

```python
@dataclass(frozen=True)
class BulkEntryFields:
    """One filler entry's field values, before anything decides how to persist them."""

    title: str
    body: str
    occurred_precision: OccurredPrecision
    occurred_start: date


def bulk_entry_fields(count: int) -> list[BulkEntryFields]:
    """The deterministic filler corpus, as plain values.

    Split out from `seed_bulk_for_journal` so the perf suite can persist the *same* corpus by a
    much faster route (`backend/tests/test_large_journal_perf.py`) without a second generator
    drifting away from this one. The RNG contract is unchanged: a fresh `random.Random(BULK_SEED)`
    per call, so two runs produce byte-identical output and no RNG state leaks to any caller.
    """
    if count <= 0:
        return []

    rng = random.Random(BULK_SEED)
    rows: list[BulkEntryFields] = []
    for i in range(count):
        ...  # the exact body of the existing loop, up to and including `occurred_start`
        rows.append(
            BulkEntryFields(
                title=title,
                body=body,
                occurred_precision=OccurredPrecision.year,
                occurred_start=occurred_start,
            )
        )
    return rows
```

Move the loop body from `seed_bulk_for_journal` verbatim — the `title`, `sentence_count`,
`sentences`, `body`, `year` and `occurred_start` computations, in that exact order, because the
RNG draw order **is** the corpus. Then rewrite `seed_bulk_for_journal`'s loop as:

```python
    for fields in bulk_entry_fields(count):
        entry = create_entry(
            session,
            person_id,
            journal_id,
            title=fields.title,
            body=fields.body,
            occurred_precision=fields.occurred_precision,
            occurred_start=fields.occurred_start,
        )
        publish_entry(session, person_id, entry.id)
```

Keep the `if count <= 0: return 0` guard, the `logger.info("Seeded %d bulk entries", count)` line
and the return value exactly as they are. Add `from dataclasses import dataclass` to the imports.

**Acceptance:** `cd backend && uv run pytest tests/test_demo_seed.py tests/test_demo_seed_content.py -x -q`
passes unchanged. Those suites assert on generated content, so any drift in the RNG draw order
fails here rather than silently changing what `just demo-seed -Bulk` produces.

### Step 2 — The perf module's seeding harness

**Model:** opus — the correctness of every budget below rests on this helper, and its failure
modes are all silent: an unstamped `rev` makes the pull budget measure an empty page and pass, a
missing grant makes the viewer-visibility budget measure the journaler's cheap predicate branch,
and a bypassed FTS trigger makes the search budget measure a miss.

Create `backend/tests/test_large_journal_perf.py`. Module docstring:

```python
"""Latency budgets for a journal that outgrew its first year.

`docs/ENGINEERING-IMPROVEMENTS.md` item 5: every REST list used to be "the whole journal in one
JSON response". Now that they page, this module is what keeps that true — it seeds a
multi-thousand-entry journal and gates the three reads whose cost scales with journal size:
the entry list, search, and the sync pull.

Budgets, not benchmarks. Each bound is generous on purpose, for the reason
`test_sync_push_bulk.py` spells out: a tight threshold on a box sharing `-n auto`'s worker pool
flakes, and a flaky perf gate gets deleted within a month — which is worse than no gate. The
assertion that actually catches the regression this module exists for is
`test_first_page_cost_is_flat_as_the_journal_grows`: an unbounded list scales with the journal,
a bounded one does not.

Every timing assertion is preceded by a non-vacuity assertion. A perf test that measures an
empty result set and passes is the standard way this kind of module rots.

Cost note: seeding runs once per test that needs it and is the only place the suite pays for
this module. Seeding goes through the ORM (`session.add_all`), never Core `insert()` — Core
bypasses the `before_flush` listener in `db.py` that stamps `rev`, and a row with `rev = 0` is
invisible to `sync/service.py::pull`'s `rev > cursor`, which would make the pull budget pass
against nothing at all.
"""
```

Constants and helpers:

```python
#: A journal well past the point where an unpaged list stops being defensible. Large enough that
#: an O(journal) read is unmistakably slower than an O(page) one, small enough that seeding stays
#: a few seconds of the gate. Dial down only with the flatness test's ratio in mind.
_LARGE = 3000

#: The comparison size for the flatness test.
_SMALL = 250

#: Seeded per flush. Big enough that the per-flush overhead is amortized, small enough that one
#: flush's `stamp_sync_columns` pass over `session.new` stays cheap.
_CHUNK = 500

#: Repeats per measurement; the median is what gets asserted. One sample on a contended runner
#: measures scheduler luck, not the query.
_SAMPLES = 5
```

```python
def _seed_entries(session: Session, journal_id: str, count: int) -> None:
    """Persist `count` filler entries on `journal_id`, published and standing.

    Uses `demo_seed.bulk.bulk_entry_fields` for the corpus (same text the demo seed and the
    Playwright suite search against, so `"quilt"` is guaranteed to hit) but persists through the
    ORM directly rather than through `journals.service.create_entry`: the service commits twice
    per entry and derives an answer audience it has no question to derive from, neither of which
    this module is measuring.

    ORM `add_all`, not Core `insert()`. The `before_flush` listener registered in `db.py`
    (`sync/revision.py::stamp_sync_columns`) is what assigns `rev`, and the `entry_fts_ai`
    trigger is what fills the search index — Core would skip the first and an ORM bulk-insert
    that disables events would skip both.
    """
    rows = bulk_entry_fields(count)
    for start in range(0, len(rows), _CHUNK):
        session.add_all(
            [
                Entry(
                    journal_id=journal_id,
                    title=fields.title,
                    body=fields.body,
                    status=EntryStatus.published,
                    visibility=Visibility.standing,
                    occurred_precision=fields.occurred_precision,
                    occurred_start=fields.occurred_start,
                )
                for fields in rows[start : start + _CHUNK]
            ]
        )
        session.commit()
```

```python
@dataclass(frozen=True)
class LargeJournal:
    """A seeded journal plus the two people who read it differently."""

    journal_id: str
    journaler_id: str
    #: Holds a grant AND membership in the journal's default audience, so `visible_entry_filter`
    #: runs its expensive branch (four correlated EXISTS subqueries) rather than the journaler's
    #: single one. Measuring the cheap branch would flatter every number here.
    viewer_id: str


def _large_journal(session: Session, count: int) -> LargeJournal:
    """A journaler, a granted viewer in the default audience, and `count` published entries."""
```

Build it with `make_person`, `make_journal`, `make_audience`, `make_grant` from
`backend/tests/factories.py`; set the journal's `default_audience_id` to the audience and add the
viewer as an `AudienceMember`, then commit before seeding. Read `factories.py` before writing
this — use its helpers' real signatures rather than constructing model rows by hand.

```python
def _median_seconds(operation: Callable[[], object]) -> tuple[float, object]:
    """Run `operation` `_SAMPLES` times; return the median elapsed time and the last result.

    Median, not mean: one scheduling stall on a contended runner skews a mean and is exactly the
    noise these bounds must survive.
    """
```

Verify the harness before trusting any budget:

```
cd backend && uv run pytest tests/test_large_journal_perf.py -x -q -s
```

and confirm the logged figures are non-zero and the row counts in the non-vacuity assertions are
what you expect.

### Step 3 — The three latency budgets

**Model:** sonnet — three tests against an exactly-specified harness, each with a stated bound.

Add to `backend/tests/test_large_journal_perf.py`. Every test logs its measurement with
`logger.info` before asserting, in `test_sync_push_bulk.py`'s style, so a CI run that passes
still leaves the numbers in the log.

```python
def test_entry_list_first_page_stays_within_budget(db_session: Session) -> None:
    """The Journaler's own list, default ordering — the in-memory `occurred` sort at scale."""
```

- Non-vacuity: `len(page.items) == DEFAULT_PAGE_SIZE` and `page.has_more is True`.
- Budget: median < **0.50s**.
- Also measure `order="written"` (the branch `ix_entry_journal_created` serves) and log both;
  assert the same bound.

```python
def test_entry_list_first_page_stays_within_budget_for_a_viewer(db_session: Session) -> None:
    """The expensive visibility branch: grant + default-audience membership, four correlated
    EXISTS subqueries per candidate row."""
```

- Non-vacuity: `len(page.items) == DEFAULT_PAGE_SIZE`.
- Budget: median < **1.0s**.

```python
def test_search_stays_within_budget(db_session: Session) -> None:
    """FTS pass plus the unindexed literal `LIKE` fallback over 3,000 bodies.

    The bound is deliberately loose. `ENGINEERING-IMPROVEMENTS.md` item 11 is the ticket for
    gating that literal pass, and this test exists to *measure* it, not to force item 11's hand
    — a bound tight enough to fail here would be pre-empting a decision that has its own session.
    """
```

- Non-vacuity: the result has at least one group with at least one hit for `"quilt"`.
- Budget: median < **2.0s**.

```python
def test_sync_pull_first_page_stays_within_budget(db_session: Session) -> None:
    """`pull(cursor=0, limit=200)` — the protocol that already paged correctly, held to it."""
```

- Non-vacuity: `len(page.entries) == 200` and `page.has_more is True` and
  `page.new_cursor > 0` (this last one is what proves `rev` really got stamped).
- Budget: median < **1.0s**.

### Step 4 — The flatness test

**Model:** sonnet — one test, but its assertion shape is the thing that must be written exactly.

```python
def test_first_page_cost_is_flat_as_the_journal_grows(db_session: Session) -> None:
    """The assertion this module exists for.

    Two journals in one database, 250 entries and 3,000. A bounded list costs about the same to
    open either one; an unbounded one costs twelve times as much. The bound is 4x rather than
    something near 1x because at these absolute magnitudes the measurement noise is a large
    fraction of the signal — and the regression being guarded against is an order of magnitude,
    not a percentage.

    The absolute floor matters as much as the ratio: below it the ratio is measuring scheduler
    jitter between two sub-millisecond queries, so a large ratio there means nothing. Above it,
    the ratio is real.
    """
    small = _large_journal(db_session, _SMALL)
    large = _large_journal(db_session, _LARGE)

    small_seconds, small_page = _median_seconds(lambda: list_entries(db_session, small.journaler_id, small.journal_id))
    large_seconds, large_page = _median_seconds(lambda: list_entries(db_session, large.journaler_id, large.journal_id))

    assert len(small_page.items) == DEFAULT_PAGE_SIZE
    assert len(large_page.items) == DEFAULT_PAGE_SIZE
    logger.info(
        "first page: %d entries=%.4fs, %d entries=%.4fs (ratio %.2f)",
        _SMALL, small_seconds, _LARGE, large_seconds,
        large_seconds / small_seconds if small_seconds else float("inf"),
    )

    # `max(..., 0.25)` is the floor described above, not slack bolted onto the ratio.
    assert large_seconds <= max(small_seconds * 4, 0.25)
```

Seeding two journals doubles this test's seed cost. If the module's total runtime is
uncomfortable after step 3, reduce `_LARGE` to 2000 before loosening any bound — the flatness
ratio survives a smaller `_LARGE`, and a loosened bound is a gate that no longer gates.

### Step 5 — Close out item 5 in the improvements queue

**Model:** sonnet — needs the *measured* figures from an actual run, and a judgment call about
what to say regarding item 11.

File: `docs/ENGINEERING-IMPROVEMENTS.md`.

Rewrite the heading of item 5 as `## 5. Large-journal scaling pass (server pagination + seeded
perf smoke test) — DONE (<date of the run>)` and add a summary block above the existing
`**Prompt:**` section, in the exact style item 1 uses (which records what landed, what differed
from the prompt, and the measured win). Cover:

- Which endpoints page and with what defaults (100 / cap 500 / 422 above), and the envelope shape.
- `limit`/`offset` chosen over keyset, one sentence on why (the `order="occurred"` `CASE` sort).
- Which lists the audit deliberately left unbounded and their bounds.
- That the frontend work was clients + the admin prompt panel only, because the two entry-list
  screens are mirror-backed and belong to item 10.
- The real measured figures from `uv run pytest tests/test_large_journal_perf.py -q -s` on this
  box — list, viewer list, search, pull, and the flatness ratio. Quote what you actually saw.
- One line on what the search figure implies for **item 11** (whether the literal `LIKE` pass is
  near its trigger yet), without changing item 11's status.

If phase 3 did not already add the `plans/large-journal-scaling/` pointer, note the plan folder
the way item 1 points at `plans/20 - sqlite-pragma-tuning/`.

## Tests

The module *is* the test surface. Summary of what lands in
`backend/tests/test_large_journal_perf.py`:

| Test name | Setup | Expected result |
|---|---|---|
| `test_entry_list_first_page_stays_within_budget` | 3,000-entry journal, journaler reads page 1 in both orderings | 100 items, `has_more` true, median < 0.50s each |
| `test_entry_list_first_page_stays_within_budget_for_a_viewer` | Same journal, granted viewer in the default audience | 100 items, median < 1.0s |
| `test_search_stays_within_budget` | Same journal, `search(..., "quilt")` | ≥1 hit, median < 2.0s |
| `test_sync_pull_first_page_stays_within_budget` | Same journal, `pull(cursor=0, limit=200)` | 200 entries, `has_more` true, `new_cursor > 0`, median < 1.0s |
| `test_first_page_cost_is_flat_as_the_journal_grows` | 250-entry and 3,000-entry journals side by side | `large <= max(small * 4, 0.25)` |
| `test_the_seed_helper_stamps_rev_and_fills_the_search_index` | Seed 10 entries, then query directly | Every row has `rev > 0`, and `entry_fts` holds 10 rows (`SELECT count(*) FROM entry_fts`) — the guard that stops every budget above from passing vacuously |
| `test_the_seed_helper_is_deterministic` | `bulk_entry_fields(5)` called twice | Identical field values both times — pins the shared-corpus contract step 1 depends on |

## Verification

```
cd backend && uv run pytest tests/test_large_journal_perf.py -q -s
cd backend && uv run pytest tests/test_demo_seed.py tests/test_demo_seed_content.py -x -q
cd backend && uv run pytest -x -q -n auto
cd backend && uv run ruff check src tests alembic
cd backend && uv run ruff format --check src tests alembic
```

Run the full suite **twice** and compare wall-clock. If this module adds more than ~20s, reduce
`_LARGE` rather than loosening a bound, and say so in the step-5 write-up.

Then the whole strategy's end-to-end gate:

```
just check
```

After the code changes, hand verification to the qa-boundary-tester agent per the user-global
workflow — this module's edge cases (a zero-entry journal, `_SMALL == _LARGE`, a seeded journal
with no grant) are exactly its brief.
