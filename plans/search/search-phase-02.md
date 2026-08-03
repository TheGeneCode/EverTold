# Plan: Search — Phase 2: Search API + permission proof

## Notes for future plans (from phase 1 as built)

- **`SearchHit.entry` is a live ORM `Entry`, not a DTO.** The route must serialise it
  explicitly; do not let a model leak onto the wire.
- **`SearchHit` carries `title_marks`, `snippet` (`Snippet(text, marks)`), and
  `matched_names`.** `marks` are half-open `(start, end)` code-point offsets, never HTML —
  phase 3's TypeScript port must round-trip these exactly, so the wire schema keeps them as
  integer pairs.
- **`search()` swallows trash for everybody**, including the Journaler, and keeps drafts.
  The route must not re-filter on `deleted_at` or `status`; that decision is already made.
- **`MAX_HITS=50` is applied inside the service and reported via `SearchResults.truncated`.**
  The route should surface `truncated` rather than paginate — there is no offset parameter
  and adding one would need the candidate cap rethought first.
- **`MAX_CANDIDATES=500` slices the ranked pool *before* the visibility check.** If >500
  better-ranked candidates are unreadable, a readable entry past the cap is silently
  dropped. Acceptable at family scale; do not build anything that assumes result counts are
  exhaustive.
- **`_seed_names` deliberately includes `suggested` (unconfirmed) life facts**, unlike
  `prompts.facts.build_context`. Rationale is in its docstring. If phase 2 exposes
  `matched_names` to Viewers, that is the moment to reconsider — it reveals which names are
  facts in a journal, to people who already hold a grant on it.
- **An empty / punctuation-only query returns empty groups, not an error.** The route should
  return 200 with no groups rather than a 422 — an elder mid-keystroke is not a bad request.
- **Never join `Journal` into a query carrying `visible_entry_filter`.** The predicate's
  subqueries reference `Journal` internally and SQLAlchemy auto-correlates them, silently
  breaking the audience check. Resolve journals in a second query, as `search()` does.

## Phase Context

Phase 2 of 4. Phase 1 built `evertold.search` — `query.match_expression`, `highlight.Snippet`
/ `make_snippet` / `mark_all`, `ranking.merge` / `rank`, and `service.search()` returning
`SearchResults` grouped by journal — with pure-unit and service-level tests passing.

This phase puts it behind `GET /api/search`, defines the wire schemas the whole frontend will
be built against, and proves the security claim: search never returns an entry the caller
cannot read, checked against the phase-2 permission oracle rather than against hand-picked
cases. Strategy index: `plans/search/strategy-search.md`.

Run this after `search-phase-01.md` is complete and all its tests pass. Sized for one
`/implement-plan` session; if a limit interrupts the run, just re-run `/implement-plan` — it
resumes from its checkpoint file.

## Context

Phase 1's service is correct in isolation; an endpoint is where it becomes reachable by
anybody with a session cookie. The wire shape decided here is also the contract phases 3 and 4
build both shells against, so it has to carry everything a result card needs — journal
identity, fuzzy memory date, highlight offsets — without a second request, and nothing more
than that.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The search service | `from evertold.search import service as search_service` (`SearchResults`, `SearchGroup`, `SearchHit`) |
| Route style, auth dependency | `backend/src/evertold/api/entries.py` — `CurrentPersonDep`, `SessionDep` |
| Grant-guarded (not journaler-guarded) router precedent | `backend/src/evertold/api/viewer.py` |
| Schema conventions, `from_*` classmethods | `backend/src/evertold/api/schemas.py:425-497` (`AskOut.from_ask`, `NotificationOut.from_view`) |
| Router registration | `backend/src/evertold/api/__init__.py:13-22` |
| The permission oracle to reuse | `backend/tests/test_visibility_property.py` — `World`, `build_random_world`, `oracle_visible` |
| API test client fixture | `backend/tests/conftest.py::client` / `::app_db` |
| An existing API + permission test to model on | `backend/tests/test_viewer_read_api.py`, `backend/tests/test_viewer_asks.py` |

## Approach

One route, `GET /api/search?q=`, on its own router module. It sits beside `viewer.py` rather
than inside it because search is neither Journaler-only nor Viewer-only — it is the first
endpoint in the codebase that any signed-in person calls with the same meaning, and putting it
in a module whose every other route is grant-guarded is how a guard eventually gets copied from
the wrong neighbour.

The response is grouped by journal and carries offset-based highlight marks, plus the four raw
`occurred_*` fields so the client renders the fuzzy memory date with its own
`memoryDateSummary` and its own copy — no date prose crosses the wire, because all
user-facing copy lives in `strings.ts`.

The permission proof reuses `build_random_world` / `oracle_visible` from
`test_visibility_property.py` unchanged. That oracle was written from ARCHITECTURE.md's prose
rather than from `visibility.py`, so pointing it at the *endpoint* tests the whole stack —
route, service, both passes, the trash rule — against an independent implementation. Rejected:
writing a fresh search-specific matrix. It would be derived from the same code it tests.

## Implementation Steps

### Step 1 — Search schemas in `backend/src/evertold/api/schemas.py`
**Model:** sonnet — four fully-specified Pydantic models appended to an existing file, caught by mypy/ruff and by the API tests.

Append after `NotificationOut` (currently ending near line 497):

```python
class SearchSnippetOut(BaseModel):
    """A piece of text and where the search terms fall inside it.

    Offsets rather than markup, deliberately. The client renders a body a family member
    typed; handing it `<b>` would mean rendering that body through Svelte's `{@html}` — an
    injection hole in the least-validated field in the product. `marks` are half-open
    `[start, end)` character offsets into `text`, sorted and non-overlapping, so the client
    can slice and wrap in `<mark>` with no parsing at all.
    """

    text: str
    marks: list[tuple[int, int]]


class SearchHitOut(BaseModel):
    """One entry that matched, as a result card needs it.

    Carries the raw `occurred_*` quartet rather than a rendered date string: the fuzzy
    memory date is authored copy ("around 1972", "in her childhood") and all copy lives in
    `frontend/src/lib/strings.ts`. `memoryDateSummary` on the client renders it from these
    four fields, exactly as it does for feed cards and both reading views.
    """

    entry_id: str
    journal_id: str
    title: str | None
    #: Offsets into `title`. Empty when the title did not match — or has no title at all.
    title_marks: list[tuple[int, int]]
    snippet: SearchSnippetOut
    #: Life-fact names that put this entry in the results ("found because you searched for
    #: a person"). Empty for an ordinary text match.
    matched_names: list[str]
    status: EntryStatus
    occurred_precision: OccurredPrecision
    occurred_start: date | None
    occurred_end: date | None
    era_label: str | None
    created_at: datetime

    @classmethod
    def from_hit(cls, hit: "SearchHit") -> "SearchHitOut":
        ...


class SearchGroupOut(BaseModel):
    """Every hit from one journal, under that journal's identity.

    The journaler's display name rides along so a Viewer holding two grants reads "Mary's
    journal" and "Ruth's journal" rather than two ids — and so the client needs no second
    request while the results are already on screen.
    """

    journal_id: str
    journal_title: str
    journaler_display_name: str
    hits: list[SearchHitOut]


class SearchOut(BaseModel):
    """A whole result set, and where it came from.

    `source` is `"server"` here and `"device"` when the client falls back to its Dexie
    mirror. Both shapes are the same type on purpose: the UI renders one component and shows
    one status chip, rather than having a real path and a degraded path. It matters because
    the two are not equivalent — revoking a grant changes no entry's `rev`, so an incremental
    pull revisits nothing and a device keeps stale mirror rows until the next cursor-0
    re-mirror. Server results are current; device results may not be, and the chip says so.
    """

    query: str
    source: Literal["server", "device"]
    groups: list[SearchGroupOut]
    #: True when the cap was hit. The UI says "showing the first 50", never silently lies.
    truncated: bool

    @classmethod
    def from_results(cls, results: "SearchResults") -> "SearchOut":
        ...
```

Add `Literal` to the `typing` import and `SearchHit` / `SearchResults` to the existing
`TYPE_CHECKING` block, matching how `Ask` and `NotificationView` are already imported there.

### Step 2 — `backend/src/evertold/api/search.py`
**Model:** opus — decides the auth surface of a new top-level endpoint.

Create the router:

```python
"""Search: the one read endpoint every signed-in person calls with the same meaning.

Its own module rather than a route bolted onto `viewer.py` or `entries.py`. Both of those
have a uniform guard — Viewer-facing and grant-guarded, Journaler-facing and
journaler-guarded — and search has neither: a Journaler searching their own journal and a
Viewer searching what they were shown run the identical query, differing only in what
`visible_entry_filter` lets through. Sitting it in a module whose every other route carries a
different guard is how a guard eventually gets copied from the wrong neighbour.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from evertold.api.schemas import SearchOut
from evertold.auth.deps import CurrentPersonDep
from evertold.db import get_session
from evertold.search import service

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]

#: Longer than any query a person types. A cap here rather than in the service so an
#: oversized body is rejected at the boundary, before it becomes 12 LIKE patterns.
MAX_QUERY_LEN = 200


@router.get("/search")
def search(
    current: CurrentPersonDep,
    db: DbDep,
    q: Annotated[str, Query(max_length=MAX_QUERY_LEN)] = "",
) -> SearchOut:
    """Everything the caller may read that matches `q`, grouped by journal.

    No `journal_id` parameter, and that is the feature: "every entry I'm allowed to see"
    crosses journals, which is what makes a Viewer holding two grants able to search their
    whole family at once. Narrowing to one journal is a filter, and filters are out of scope.

    An empty or punctuation-only `q` returns empty groups, not every entry. There is no
    "browse everything" mode hiding behind the search box.
    """
    return SearchOut.from_results(service.search(db, current.person.id, q))
```

### Step 3 — Register the router
**Model:** haiku — a two-line mechanical edit, caught immediately by `test_search_api.py`.

In `backend/src/evertold/api/__init__.py`: import `router as search_router` from
`evertold.api.search` alongside the existing imports, and add
`api_router.include_router(search_router)` after `include_router(sync_router)` (line 22).

### Step 4 — `backend/tests/test_search_api.py`
**Model:** sonnet — a new test file modelled directly on `test_viewer_read_api.py`, every assertion mechanical.

Wire-shape and behaviour tests through the `client` fixture. Cover the API rows in the Tests
table. Model the sign-in/fixture setup on `backend/tests/test_viewer_asks.py`.

### Step 5 — `backend/tests/test_search_visibility.py`
**Model:** opus — the security proof; a wrong assertion here passes while leaking.

The permission proof. Import the phase-2 generator unchanged:

```python
from test_visibility_property import World, build_random_world, oracle_visible
```

(`backend/tests/` is on the path already — `test_visibility_property.py` imports `factories`
the same flat way.)

Two tests:

```python
@pytest.mark.parametrize("seed", range(15))
def test_search_never_returns_an_entry_the_oracle_forbids(db_session, seed) -> None:
    """The phase-2 oracle, pointed at search.

    For every generated world, every person, and a term drawn from the actual corpus: the
    set of entry ids search returns must be a **subset** of what the oracle permits. Subset,
    not equality — search is additionally allowed to withhold (trash is excluded for
    everybody, and an entry that simply does not contain the term is not a hit). The
    direction that matters is that it never adds.
    """
```

Build the term list from the bodies `make_entry` produced, so the queries are ones that
actually match something; a search that matches nothing proves nothing. Assert
`returned_ids <= oracle_allowed_ids` and, separately, that no returned entry has
`deleted_at is not None`.

```python
def test_search_finds_something_in_every_world(db_session) -> None:
    """The subset assertion above passes trivially if search returns nothing, ever.

    So: across the 15 seeds, at least one person in at least one world must get a non-empty
    result for a term known to be in an entry they can read. Without this, a `return []`
    regression in `service.search` would leave the security test green.
    """
```

### Step 6 — Update `docs/ARCHITECTURE.md` and `README.md`
**Model:** haiku — documentation edits against a settled design.

In `docs/ARCHITECTURE.md` §Search (line 310), replace the forward-looking paragraph with what
shipped: `GET /api/search?q=`, the two-pass design (FTS5 `bm25(entry_fts, 10.0, 1.0)` plus a
literal pass seeded from `life_fact.name`), offset-based highlight marks rather than HTML, the
`MAX_HITS = 50` cap with `truncated`, drafts-yes/trash-no, and grouping by journal. Keep it to
one paragraph — the file is a decision record, not an API reference.

In `README.md`, add search to whatever feature list names the other MVP phases.

## Tests

Fixtures: `backend/tests/conftest.py` — `client` (TestClient with a fresh migrated DB),
`db_session`, `app_db`. Factories: `backend/tests/factories.py`.

| Test name | Setup | Expected result |
|---|---|---|
| `test_search_requires_a_session` | `client.get("/api/search?q=ruth")`, no cookie | 401 |
| `test_search_returns_grouped_hits` | Journaler with two entries, one mentioning "Ruth" | 200; one group; `group.journal_id`, `journal_title`, `journaler_display_name` all populated; one hit |
| `test_search_hit_carries_snippet_marks` | entry body "…we all went to Ruth's wedding…" | `hit.snippet.marks` non-empty; `snippet.text[s:e].lower() == "ruth"` for each mark |
| `test_search_title_marks_empty_when_title_untouched` | body matches, title does not | `title_marks == []` |
| `test_search_untitled_entry_has_no_title_marks` | entry with `title=None` | `title is None`, `title_marks == []`, snippet still present |
| `test_search_hit_carries_occurred_fields` | entry with `occurred_precision="year"`, `occurred_start=1972-01-01` | both fields round-trip; no rendered date string anywhere in the payload |
| `test_search_source_is_server` | any query | `source == "server"` |
| `test_search_empty_q_returns_empty_groups` | `?q=` and `?q=%20%20` | 200, `groups == []`, `truncated is False` |
| `test_search_missing_q_defaults_to_empty` | `/api/search` with no `q` | 200, `groups == []` (not 422) |
| `test_search_overlong_q_is_rejected` | `q` of 201 characters | 422 |
| `test_search_punctuation_only_q_is_not_an_error` | `?q=%21%21%21` | 200, empty groups |
| `test_search_fts_operators_do_not_500` | `?q=` each of `-ruth`, `ruth*`, `NEAR(a b)`, `"`, `a:b`, `^x` | 200 every time |
| `test_search_viewer_sees_only_permitted` | Journaler with a standing entry and a private entry, both saying "Ruth"; granted Viewer in the default audience | exactly one hit, the standing one |
| `test_search_ungranted_person_sees_nothing` | signed-in person with no grant on the journal | `groups == []` |
| `test_search_trashed_entry_disappears` | search hits; trash the entry via `POST /api/entries/{id}/trash`; search again as the **Journaler** | first search hits, second does not |
| `test_search_restored_entry_returns` | continue above with `POST /api/entries/{id}/restore` | hits again |
| `test_search_edited_body_updates_results` | publish "wedding"; `PATCH` body to "harvest" | `?q=wedding` misses, `?q=harvest` hits |
| `test_search_never_returns_an_entry_the_oracle_forbids` | `build_random_world`, seeds 0–14, every person, terms drawn from real bodies | returned ids ⊆ oracle-permitted ids, always; no returned entry is trashed |
| `test_search_finds_something_in_every_world` | as above | at least one non-empty result set across the seeds |

## Verification

```
cd backend && uv run pytest tests/test_search_api.py tests/test_search_visibility.py -x -q
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
just test-api
```

Then a manual check that the wire shape phase 3 will be built against is real:

```
just dev-api
# in another shell, after signing in through the SPA so a session cookie exists:
curl -s --cookie-jar /dev/null 'http://localhost:8000/api/search?q=ruth' | python -m json.tool
```

`just test-api` in full, not only the two new files: `api/__init__.py` changed, so
`test_spa_serving.py` and every route-shape test is downstream of this phase.
