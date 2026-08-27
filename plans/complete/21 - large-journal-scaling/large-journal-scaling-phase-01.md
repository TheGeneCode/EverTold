# Plan: Large-journal scaling — Phase 1: Bounded `list_entries`

## Phase Context

Phase 1 of 4. Nothing precedes it. This phase makes `GET /journals/{journal_id}/entries` return
a bounded page (`{items, has_more, next_offset}`) instead of every visible entry in the journal,
and adds the composite index that keeps the `order="written"` page cheap as the journal grows.
Run this before `large-journal-scaling-phase-02.md`.

Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

Strategy index (wire-shape and mechanism rationale, do not restate it in code comments beyond a
sentence): `plans/large-journal-scaling/strategy-large-journal-scaling.md`.

## Context

`backend/src/evertold/journals/service.py::list_entries` returns `list(session.execute(query).scalars())`
with no limit — every visible entry in the journal, serialized into one JSON array by
`backend/src/evertold/api/entries.py::list_entries`. At family scale year one that is fine; after
a StoryWorth-style import or a `POST /dev/bulk-entries` run it is thousands of full entry bodies
per request. The sync protocol already pages correctly; this is the unpaged exception.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The `limit + 1` → detect → trim pattern and a service-owned page dataclass | `backend/src/evertold/sync/service.py::pull`, `PullPage` |
| A schema reading a service dataclass without inverting layering (`TYPE_CHECKING` import + `from_*` classmethod) | `backend/src/evertold/api/schemas/search.py::SearchOut.from_results` |
| "Cap at the boundary" `Query(...)` constraint style | `backend/src/evertold/api/search.py` (`MAX_QUERY_LEN`) |
| The visibility predicate (unchanged, still composed first) | `backend/src/evertold/journals/visibility.py::visible_entry_filter` |
| Schema re-export contract (enforced by a test) | `backend/src/evertold/api/schemas/__init__.py`, `backend/tests/test_schemas_package.py` |
| Test fixtures | `backend/tests/factories.py` (`make_person`, `make_journal`, `make_entry`, `make_grant`, `make_audience`), `backend/tests/conftest.py` (`client`, `app_db`, `db_session`) |
| Current Alembic head | `c9a2f61d8e34` (`backend/alembic/versions/c9a2f61d8e34_add_prompt_visibility.py`) |

## Approach

Add `limit`/`offset` to the service function and return a frozen `EntryPage` dataclass carrying
`items`, `has_more` and `next_offset`, exactly mirroring how `sync/service.py::pull` returns a
`PullPage`. The query fetches `limit + 1` rows so `has_more` is a fact rather than an inference
from page fullness. The router validates the caller's `limit` at the boundary (422 on out-of-range,
matching `search.py`'s cap-at-the-door rule) and the service clamps defensively because tests and
jobs call it directly. Keyset paging was considered and rejected: the default `order="occurred"`
sorts through a `CASE(occurred_start IS NULL)` expression, so a `created_at+id` cursor would give
one endpoint two paging contracts whose meaning changes with the `order` parameter.

A composite index on `entry (journal_id, created_at, id)` serves the `order="written"` sort
without a filesort. The `order="occurred"` sort is left to an in-memory sort on purpose — its
leading `CASE` expression blocks index use, and the journal-scoped row count it sorts is what
phase 4 measures.

## Implementation Steps

**Model profile:** 1 opus · 5 sonnet · 0 haiku — assumes `/implement-plan` runs on Sonnet;
the `opus` step escalates to a subagent.

### Step 1 — `EntryPage`, page-size constants, and a bounded `list_entries`

**Model:** opus — changes the signature of the app's most-composed read path, and a paging bug
here fails silently by *omitting memories* from a list rather than raising.

File: `backend/src/evertold/journals/service.py`.

Confirm `from dataclasses import dataclass` is imported at the top of the module; add it if not.

Immediately **above** the existing `def list_entries(` definition (currently at line 466), add:

```python
#: How many entries one list page returns when the caller does not ask for a size. A screen's
#: worth with room to spare, not a whole journal: the point of this number is that the cost of
#: rendering a journal's tenth year is the same as its first.
DEFAULT_PAGE_SIZE = 100

#: The largest page a caller may ask for. `api/entries.py` rejects anything above this with a
#: 422 rather than silently clamping — the same boundary rule `api/search.py::MAX_QUERY_LEN`
#: applies to an oversized query. The clamp below is for direct callers (tests, jobs), which do
#: not pass through that validation.
MAX_PAGE_SIZE = 500


@dataclass(frozen=True)
class EntryPage:
    """One page of a journal's visible entries, and whether more follow.

    `has_more` is a fact about the query, not an inference from a full page: the query fetches
    `limit + 1` rows and this is set from whether that extra row existed. A caller cannot
    distinguish "exactly one page of results" from "the first of many" any other way, and
    guessing wrong means a screen quietly stops at an arbitrary memory.
    """

    #: Named `items` rather than `entries` on purpose: phase 2 of this strategy extracts the
    #: identical shape into a generic `Page[T]` once a third list needs it, and a domain-specific
    #: field name would make that extraction a rename across call sites.
    items: list[Entry]
    has_more: bool
    #: The `offset` that fetches the next page, or None when this page is the last one.
    next_offset: int | None
```

Change the signature to add two keyword-only parameters after `order`:

```python
def list_entries(
    session: Session,
    person_id: str,
    journal_id: str,
    *,
    status: str | None = None,
    visibility: Visibility | None = None,
    occurred_from: date | None = None,
    occurred_to: date | None = None,
    order: str = "occurred",
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
) -> EntryPage:
```

Append to the existing docstring (keep every existing paragraph verbatim — the `status`, date-bound
and `order` paragraphs are load-bearing documentation):

```
    `limit` and `offset` bound the page. Pagination is applied *after* `visible_entry_filter`,
    never instead of it: a page is a window onto what this person may already read, so no
    combination of `limit`/`offset` can surface an entry the predicate excludes. Both are
    clamped rather than rejected here — the router validates them at the boundary and a direct
    caller passing something absurd should get a sane page, not a 500.
```

Replace the final `return list(session.execute(query).scalars())` with:

```python
    limit = max(1, min(limit, MAX_PAGE_SIZE))
    offset = max(0, offset)

    # limit + 1, so truncation is detectable rather than guessed — the same trick
    # `sync/service.py::pull` uses to set `has_more` across the merged pull page.
    rows = list(session.execute(query.limit(limit + 1).offset(offset)).scalars())
    has_more = len(rows) > limit
    entries = rows[:limit]
    return EntryPage(
        items=entries,
        has_more=has_more,
        next_offset=offset + len(entries) if has_more else None,
    )
```

**Invariants this step must not break:**
- `visible_entry_filter(person_id)` stays in the `WHERE` clause and is applied before any
  `LIMIT`/`OFFSET`. Do not move it, do not add a steward branch, do not replace it with a
  post-filter over a fetched page.
- The `NotFoundError` "no oracle" behavior at the top of the function is unchanged: an
  unreadable journal and a nonexistent one still both raise `NotFoundError`.
- Both `order_by` branches keep their existing tiebreaks exactly (`Entry.id.desc()` on the
  `written` branch is deliberate — `created_at` is second-resolution).

### Step 2 — `EntryPageOut` schema

**Model:** sonnet — a new Pydantic model closely modeled on the named `SearchOut` precedent.

File: `backend/src/evertold/api/schemas/entries.py`.

Add to the imports at the top:

```python
from typing import TYPE_CHECKING, Self

if TYPE_CHECKING:
    # Type-only, matching `schemas/search.py`: schemas describe the wire, and importing a
    # domain service at runtime would invert that layering (every router imports schemas,
    # not the other way round).
    from evertold.journals.service import EntryPage
```

(Keep the existing `from typing import Self` usage working — merge, do not duplicate the import.)

Add at the end of the module, after `EntryOut`:

```python
class EntryPageOut(BaseModel):
    """One page of entries plus the two facts a caller needs to ask for the next one.

    An envelope rather than a bare array, matching `SyncPullOut`: a full page and a final page
    are indistinguishable in a list, so "is there more" has to be said out loud.
    """

    items: list[EntryOut]
    has_more: bool
    #: The `offset` that fetches the next page; null when this page is the last one.
    next_offset: int | None

    @classmethod
    def from_page(cls, page: "EntryPage") -> "EntryPageOut":
        return cls(
            items=[EntryOut.model_validate(entry) for entry in page.items],
            has_more=page.has_more,
            next_offset=page.next_offset,
        )
```

### Step 3 — Re-export `EntryPageOut`

**Model:** sonnet — small but contract-bearing; `test_schemas_package.py` fails loudly if missed.

File: `backend/src/evertold/api/schemas/__init__.py`.

Add `EntryPageOut` to the `from evertold.api.schemas.entries import (...)` block (alphabetical:
after `EntryOut`, before `EntryPatch`), and add the string `"EntryPageOut"` to `__all__` in its
alphabetical position. `backend/tests/test_schemas_package.py::test_every_public_name_is_re_exported`
and `::test_all_entries_resolve` both enforce this.

### Step 4 — Route: accept `limit`/`offset`, return the envelope

**Model:** sonnet — thin wiring against an exact signature.

File: `backend/src/evertold/api/entries.py`.

Change the import line to bring in the new schema:

```python
from evertold.api.schemas import EntryCreate, EntryOut, EntryPageOut, EntryPatch, VisibilityUpdate
```

Add a module-level import of the service constants (the module already does `from evertold.journals import service`, so reference them as `service.DEFAULT_PAGE_SIZE` / `service.MAX_PAGE_SIZE` — do not re-import the names).

Replace the `list_entries` route body (currently lines 43–64) with:

```python
@router.get("/journals/{journal_id}/entries")
def list_entries(
    journal_id: str,
    current: CurrentPersonDep,
    db: SessionDep,
    status: Annotated[Literal["draft", "published", "trashed"] | None, Query()] = None,
    visibility: Annotated[Visibility | None, Query()] = None,
    occurred_from: Annotated[date | None, Query()] = None,
    occurred_to: Annotated[date | None, Query()] = None,
    order: Annotated[Literal["occurred", "written"], Query()] = "occurred",
    limit: Annotated[int, Query(ge=1, le=service.MAX_PAGE_SIZE)] = service.DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> EntryPageOut:
    """One bounded page of the journal's visible entries.

    The bounds are validated here rather than in the service, so an oversized `limit` is a 422
    at the door instead of a page somebody silently did not get — the same rule
    `api/search.py::MAX_QUERY_LEN` applies to an oversized query.
    """
    page = service.list_entries(
        db,
        current.person.id,
        journal_id,
        status=status,
        visibility=visibility,
        occurred_from=occurred_from,
        occurred_to=occurred_to,
        order=order,
        limit=limit,
        offset=offset,
    )
    return EntryPageOut.from_page(page)
```

### Step 5 — Composite index migration

**Model:** sonnet — mechanical Alembic file against a named head, but touches persisted schema.

Create `backend/alembic/versions/a4f21c7b9e03_add_entry_journal_created_index.py`, modeled on the
header/docstring style of `backend/alembic/versions/f1d74718b35f_add_reaction.py`:

```python
"""Composite index for the journal entry list's `written` ordering.

`journals/service.py::list_entries` pages a journal's entries ordered by
`created_at DESC, id DESC` under `order="written"`. Without this index SQLite sorts every
entry in the journal to hand back one hundred of them, which is exactly the cost paging was
added to remove.

The default `order="occurred"` deliberately gets no index: its sort leads with a
`CASE (occurred_start IS NULL)` expression, which no ordinary index can serve. The rows it
sorts are journal-scoped and bounded by `ix_entry_journal_id`, and
`backend/tests/test_large_journal_perf.py` is what holds that claim honest.

Revision ID: a4f21c7b9e03
Revises: c9a2f61d8e34
"""

from collections.abc import Sequence

from alembic import op

revision: str = "a4f21c7b9e03"
down_revision: str | Sequence[str] | None = "c9a2f61d8e34"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_entry_journal_created",
        "entry",
        ["journal_id", "created_at", "id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_entry_journal_created", table_name="entry")
```

Then declare the same index on the model so `alembic check`-style drift never reports it as
missing. In `backend/src/evertold/models/entry.py`, on `class Entry(SyncMixin, Base)`, add
directly under `__tablename__ = "entry"`:

```python
    __table_args__ = (
        # Serves the `order="written"` entry list page (journals/service.py::list_entries).
        # Migration a4f21c7b9e03.
        sa.Index("ix_entry_journal_created", "journal_id", "created_at", "id"),
    )
```

`sa` is already imported in that module (`occurred_start` uses `sa.Date`). If `Entry` already
has a `__table_args__` tuple, append to it rather than replacing it.

Verify the round-trip before moving on:
`cd backend && uv run alembic upgrade head && uv run alembic downgrade -1 && uv run alembic upgrade head`.

### Step 6 — Update the callers in the existing suite

**Model:** sonnet — mechanical, but interleaved with assertions that must keep their meaning.

The route's JSON body is now an object, not an array. Update every GET call site:

- `backend/tests/test_entries_api.py` — lines 187, 193, 250, 261, 272, 298, 334, 373, 442:
  `client.get(...).json()` → `client.get(...).json()["items"]`.
  Line 279 (`?order=sideways`) asserts a 422 status only — leave it.
  Line 352 calls `service.list_entries(...)` directly and now receives an `EntryPage`:
  change the assertion subject to `.items`.
- `backend/tests/test_entries_api_edge_cases.py` — lines 512, 537, 538 and any `.json()` on a
  list response in the "list_entries filter composition" block starting at line 475:
  index `["items"]`. Lines 518 and 523 assert 422s — leave them.
- `backend/tests/test_viewer_read_api.py` — line 291: index `["items"]`. Lines 253, 260, 316
  assert status codes only — leave them.

Then run `cd backend && uv run pytest -q -n auto -k "entries or viewer_read"` and fix any
remaining call site the greps above missed (`grep -rn "/entries\"" backend/tests | grep "\.get("`).

## Tests

New file: `backend/tests/test_entries_pagination.py`. Use the `client` + `app_db` fixture pair
(`conftest.py`) and `factories.make_entry`, following `test_entries_api.py`'s existing setup
style — reuse that module's `owned` fixture shape rather than inventing a new one.

| Test name | Setup | Expected result |
|---|---|---|
| `test_default_page_is_bounded_at_the_default_size` | Journaler with `DEFAULT_PAGE_SIZE + 5` published entries; `GET /api/journals/{id}/entries` | `len(items) == 100`, `has_more is True`, `next_offset == 100` |
| `test_second_page_returns_the_remainder_and_stops` | Same journal; `?offset=100` | `len(items) == 5`, `has_more is False`, `next_offset is None` |
| `test_pages_partition_the_journal_with_no_gap_or_overlap` | 25 entries, `?limit=10` walked via `next_offset` until it is null | The concatenated ids equal the ids of a single `?limit=500` call, in the same order |
| `test_exact_page_boundary_reports_no_more` | Exactly 10 entries, `?limit=10` | `len(items) == 10`, `has_more is False`, `next_offset is None` — the case a bare array could not express |
| `test_empty_journal_returns_an_empty_page` | Journal with zero entries | `items == []`, `has_more is False`, `next_offset is None` |
| `test_limit_above_the_cap_is_rejected` | `?limit=501` | 422 |
| `test_limit_below_one_is_rejected` | `?limit=0` and `?limit=-1` | 422 for both |
| `test_negative_offset_is_rejected` | `?offset=-1` | 422 |
| `test_offset_past_the_end_returns_an_empty_final_page` | 5 entries, `?offset=1000` | `items == []`, `has_more is False`, `next_offset is None` |
| `test_paging_never_widens_visibility` | Journaler with 3 published + 3 draft + 3 private entries; a Viewer holding a grant + default-audience membership walks every page with `?limit=1` | The Viewer's union across all pages contains only the 3 published standing entries — no draft, no private, at any offset |
| `test_service_clamps_an_absurd_limit_instead_of_raising` | `service.list_entries(app_db, ..., limit=10_000)` called directly | Returns at most `MAX_PAGE_SIZE` entries; no exception |
| `test_written_order_paging_matches_unpaged_order` | 15 entries, `?order=written&limit=5` walked to exhaustion | Ids equal the first 15 of `?order=written&limit=500`, in order |

## Verification

```
cd backend && uv run pytest tests/test_entries_pagination.py -x -q
cd backend && uv run pytest -x -q -n auto
cd backend && uv run ruff check src tests alembic
cd backend && uv run ruff format --check src tests alembic
cd backend && uv run alembic upgrade head && uv run alembic downgrade -1 && uv run alembic upgrade head
```

The full-suite run is not optional here: step 6 touches three existing test modules and the route
contract is consumed by `test_search_integrity.py`, `test_answer_audience.py` and
`test_logging_redaction.py`, which the `-k` filter in step 6 does not cover.

After the code changes, hand verification to the qa-boundary-tester agent per the user-global
workflow.
