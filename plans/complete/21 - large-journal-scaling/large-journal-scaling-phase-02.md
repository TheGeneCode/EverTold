## Notes for future plans (from phase 1)

- **Check every `ORDER BY` you page against for a full tiebreak before adding `limit`/`offset`
  to it.** Phase 1 shipped with `order="occurred"`'s sort missing a final `Entry.id` tiebreak —
  harmless before pagination existed (one query returned everything), but once `LIMIT`/`OFFSET`
  spans more than one request, an under-determined sort can silently duplicate or skip a row
  across pages whenever two rows tie on every sort key (undated/bulk-imported rows are the
  likely culprit — exactly this phase's admin-prompt-pile and notification-bell territory).
  QA caught it via a forced-tie regression test, not organically. Before reusing the phase-1
  mechanic on `list_all_prompts`, `list_asks`, or `notifications.list_for`, confirm each
  existing `order_by` already ends in a unique-column tiebreak (usually the row's own `id`); if
  not, add one as part of the same change, not as an afterthought.
- **`test_schemas_package.py::test_openapi_component_schema_count_and_names_are_stable` pins an
  exact component count** (currently 100, up from 99 after phase 1 added `EntryPageOut`). Every
  new `*PageOut` envelope this phase adds bumps that number again — expect to update the
  assertion, don't treat the failure as a sign something's wrong.

# Plan: Large-journal scaling — Phase 2: Finish the list audit

## Phase Context

Phase 2 of 4. Phase 1 bounded `GET /journals/{journal_id}/entries` and established the wire
shape (`{items, has_more, next_offset}`), the `limit + 1` → detect → trim mechanic, and the
"cap at the router, clamp in the service" rule. This phase extracts that mechanic into one
shared helper and applies it to the remaining lists that genuinely grow — the Steward's prompt
pile, a Viewer's asks, and the notification bell — then documents and pins the audit conclusion
for the lists that are bounded by construction and must **not** grow a `limit` parameter.

Run this after `large-journal-scaling-phase-01.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

Strategy index: `plans/large-journal-scaling/strategy-large-journal-scaling.md`.

## Context

`ENGINEERING-IMPROVEMENTS.md` item 5 asks for an audit of "the other list routes (admin people,
prompts, reactions)". The audit's honest answer splits three ways, and this phase acts on all
three: **grows without limit** (`list_all_prompts`, `list_asks`, `notifications.list_for` — bound
them), **bounded by family size** (admin people, a journal's audiences and life facts — leave
them, say why), and **bounded per parent row** (reactions on one entry — leave it, say why).
Silently adding `limit` to a list that cannot exceed a few dozen rows buys nothing and costs
every caller a page loop.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The page dataclass, constants and mechanic established in phase 1 | `backend/src/evertold/journals/service.py` (`EntryPage`, `DEFAULT_PAGE_SIZE`, `MAX_PAGE_SIZE`) |
| Envelope schema + `TYPE_CHECKING` service import pattern | `backend/src/evertold/api/schemas/entries.py::EntryPageOut` |
| Merge-then-trim across two sources (why one limit is still valid) | `backend/src/evertold/sync/service.py::pull` |
| The prompt pile query and its "custom first" ordering contract | `backend/src/evertold/prompts/service.py::list_all_prompts` (line 162), `::list_asks` (line 740) |
| The two-arm notification merge | `backend/src/evertold/notifications/service.py::list_for` (line 177), `_answered_views`, `_asked_views` |
| Routes to change | `backend/src/evertold/api/admin.py::list_journal_prompts` (line 767), `backend/src/evertold/api/viewer.py::list_asks` (line 46), `::list_notifications` (line 52) |
| Lists the audit deliberately leaves alone | `backend/src/evertold/people/service.py::list_people` (line 556), `backend/src/evertold/reactions/service.py::list_for_entry` (line 169), `backend/src/evertold/api/admin.py::list_audiences`, `::list_journal_facts` |
| Schema re-export contract | `backend/src/evertold/api/schemas/__init__.py`, `backend/tests/test_schemas_package.py` |

## Approach

Extract phase 1's paging mechanic into a new `backend/src/evertold/paging.py` holding a generic
frozen `Page[T]` and a `paginate()` helper, and alias `EntryPage = Page[Entry]` so phase 1's
call sites keep working unchanged (phase 1 deliberately named its field `items` for exactly
this). Three services then adopt it. The notification list is the interesting one: it merges two
independently-queried arms in Python, so each arm must be ordered and fetched at `limit + 1`, the
merge sorted, and *then* trimmed — the same reasoning `sync/service.py::pull` documents for paging
three tables under one cursor. Trimming after the merge is what makes a single `limit` mean the
same thing to a caller regardless of which arm the rows came from.

The lists that cannot grow get a rationale comment naming their bound, plus one test module that
pins the audit itself, so a future session does not re-derive the analysis or "helpfully" add a
`limit` to a list of twelve family members.

## Implementation Steps

**Model profile:** 1 opus · 5 sonnet · 0 haiku — assumes `/implement-plan` runs on Sonnet;
the `opus` step escalates to a subagent.

### Step 1 — `backend/src/evertold/paging.py`

**Model:** sonnet — a small new module with an exactly specified shape.

Create `backend/src/evertold/paging.py`:

```python
"""One paging mechanic, shared by every bounded REST list.

Extracted from `journals/service.py`'s entry list once a second and third list needed the same
off-by-one care. The mechanic that matters is `limit + 1`: a page must be able to say whether
more rows follow, and "the page came back full" is a guess, not an answer — a journal holding
exactly one page of memories and a journal holding forty look identical under that guess.

Deliberately *not* a query builder. Each caller composes its own filters, its own ordering, and
(critically) its own visibility predicate; this only owns the arithmetic that every one of them
would otherwise re-derive.
"""

from dataclasses import dataclass

#: How many rows a list returns when the caller does not ask for a size.
DEFAULT_PAGE_SIZE = 100

#: The largest page a caller may ask for. Routers reject anything above this with a 422 rather
#: than silently clamping — the boundary rule `api/search.py::MAX_QUERY_LEN` states for queries.
MAX_PAGE_SIZE = 500


@dataclass(frozen=True)
class Page[T]:
    """One page of rows, and whether more follow."""

    items: list[T]
    has_more: bool
    #: The `offset` that fetches the next page, or None when this page is the last one.
    next_offset: int | None


def clamp_page_args(limit: int, offset: int) -> tuple[int, int]:
    """Sane bounds for a *direct* caller (a test, a job) that skipped router validation."""
    return max(1, min(limit, MAX_PAGE_SIZE)), max(0, offset)


def paginate[T](rows: list[T], *, limit: int, offset: int) -> Page[T]:
    """Turn a `limit + 1` fetch into a page.

    `rows` MUST have been fetched with `.limit(limit + 1).offset(offset)` — the extra row is the
    entire evidence for `has_more`, and passing an exactly-`limit` fetch here reports the last
    page of a long list as final.
    """
    has_more = len(rows) > limit
    items = rows[:limit]
    return Page(
        items=items,
        has_more=has_more,
        next_offset=offset + len(items) if has_more else None,
    )
```

(Python 3.13 is the project floor, so PEP 695 `class Page[T]` / `def paginate[T]` syntax is
available. If ruff objects to the generic dataclass syntax under the project's configured rules,
fall back to `Generic[T]` from `typing` rather than dropping the type parameter.)

### Step 2 — Re-point `journals/service.py` at the shared helper

**Model:** sonnet — a mechanical replacement of code phase 1 wrote, with tests already covering it.

File: `backend/src/evertold/journals/service.py`.

- Delete the `DEFAULT_PAGE_SIZE`, `MAX_PAGE_SIZE` and `class EntryPage` definitions phase 1 added.
- Add `from evertold.paging import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, Page, clamp_page_args, paginate`
  to the imports, and directly below the imports add:

```python
#: The entry list's page type. An alias, not a subclass: `api/schemas/entries.py::EntryPageOut`
#: and `api/entries.py` both name `EntryPage`, and the shape is the generic one.
type EntryPage = Page[Entry]
```

  Keep `DEFAULT_PAGE_SIZE`/`MAX_PAGE_SIZE` importable from this module (the re-export above does
  that), because `api/entries.py` reads them as `service.DEFAULT_PAGE_SIZE` /
  `service.MAX_PAGE_SIZE`.
- In `list_entries`, replace the clamp and construction added in phase 1 with:

```python
    limit, offset = clamp_page_args(limit, offset)

    # limit + 1: `paginate` reads the extra row as the answer to "is there more".
    rows = list(session.execute(query.limit(limit + 1).offset(offset)).scalars())
    return paginate(rows, limit=limit, offset=offset)
```

`backend/tests/test_entries_pagination.py` (phase 1) must pass unchanged after this step. If it
does not, the extraction is wrong — fix the extraction, not the tests.

### Step 3 — Bound the prompt pile and the ask list

**Model:** sonnet — two well-specified query changes following the step-2 pattern.

File: `backend/src/evertold/prompts/service.py`.

Add `from evertold.paging import DEFAULT_PAGE_SIZE, Page, clamp_page_args, paginate` to the imports.

`list_all_prompts` (line 162) — change the signature to
`def list_all_prompts(session: Session, journal_id: str, *, limit: int = DEFAULT_PAGE_SIZE, offset: int = 0) -> Page[Prompt]:`
and append to its docstring:

```
    Bounded, because this list grows for the life of the journal: every cadence offer, every
    viewer ask and every fan-out child lands in it and only trashing removes one. The ordering
    contract above is unchanged — paging is applied after it, so the Steward's first page is
    still "custom first, then grouped by state".
```

Replace `return list(session.execute(query).scalars())` with:

```python
    limit, offset = clamp_page_args(limit, offset)
    rows = list(session.execute(query.limit(limit + 1).offset(offset)).scalars())
    return paginate(rows, limit=limit, offset=offset)
```

`list_asks` (line 740) — same treatment: add the two keyword-only parameters, return
`Page[Ask]`, apply `.limit(limit + 1).offset(offset)` to the **prompt** query at the top of the
function (the one ordering by `Prompt.created_at.desc(), Prompt.id.desc()`), and paginate at the
end. Critical detail: the function builds `Ask` objects from `prompts` after resolving journals
and answer entries — page the *prompt* query, then let the existing body build asks from the
trimmed list, so the answer-resolution lookups are per page rather than per journal-lifetime.
`paginate` is therefore called on the finished `list[Ask]`, with the prompt query already having
fetched `limit + 1`; keep the `limit + 1`th prompt in the list that builds asks, and let
`paginate` do the trimming, so `has_more` stays accurate.

Callers to update (all currently expect a bare list):
- `backend/src/evertold/api/admin.py::list_journal_prompts` (step 4)
- `backend/src/evertold/api/viewer.py::list_asks` (step 4)
- `backend/tests/test_prompt_fanout.py` lines 89, 224, 338, 423, 707 and
  `backend/tests/test_prompt_personalization.py` line 329 call `list_all_prompts` directly —
  index `.items` at each site.

### Step 4 — Bound the notification bell

**Model:** opus — a two-arm Python merge where limiting each arm independently is the classic
way to silently drop rows, and the arms re-resolve **visibility** (`visible_entry_filter`) per
row, so a wrong trim hides a real notification rather than raising.

File: `backend/src/evertold/notifications/service.py`.

`list_for` currently (line 177) fetches *every* `answered` view and *every* `asked` view, merges
them in Python, and sorts by `(created_at, id)` descending. Neither arm has an `ORDER BY` or a
`LIMIT` today.

Change the signature to:

```python
def list_for(
    session: Session,
    person_id: str,
    *,
    unread_only: bool = False,
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
) -> Page[NotificationView]:
```

Add to the docstring, after the existing "Two kinds, two re-checks, one rule" paragraph:

```
    Paging is applied to the **merged** list, never per arm. Each arm is ordered by
    `(created_at, id)` descending and fetched at `offset + limit + 1` rows, the two are merged
    and re-sorted, and only then is the window taken — the same reasoning
    `sync/service.py::pull` documents for paging three tables under one cursor. Limiting each
    arm to `limit` independently would drop a row whenever one arm holds more of the newest
    notifications than the other, and the row it drops is a real event somebody is waiting to
    see.
```

Implementation:

- In `_answered_views` and `_asked_views`, add a `cap: int` keyword-only parameter and apply
  `.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(cap)` to each arm's
  query before `session.execute(...)`.
- In `list_for`:

```python
    limit, offset = clamp_page_args(limit, offset)
    # Each arm must be able to supply the whole window on its own: if every one of the newest
    # rows came from one arm, a smaller cap would leave a hole the merge cannot refill.
    cap = offset + limit + 1
    views = [
        *_answered_views(session, person_id, unread_only=unread_only, cap=cap),
        *_asked_views(session, person_id, unread_only=unread_only, cap=cap),
    ]
    views.sort(key=lambda view: (view.notification.created_at, view.notification.id), reverse=True)
    return paginate(views[offset:], limit=limit, offset=offset)
```

Note the `views[offset:]` slice: the arms are fetched from row 0 (SQL `OFFSET` cannot be pushed
into either arm — the merge order is not either arm's order), so the offset is applied to the
merged list before `paginate` trims. Do not push `.offset()` into the arm queries.

Add `from evertold.paging import DEFAULT_PAGE_SIZE, Page, clamp_page_args, paginate` to the imports.

Callers to update: `backend/src/evertold/api/viewer.py::list_notifications` (step 5) and any
direct call in `backend/tests/` — find them with
`grep -rn "list_for(" backend/src backend/tests | grep -v "list_for_entry"`. `read_all_notifications`
in the same router may call `list_for`; if it does, it wants **every** unread row, not a page —
pass `limit=MAX_PAGE_SIZE` and loop until `has_more` is false, or call the arms directly. Read
that route before changing it and preserve its "mark everything read" semantics exactly.

### Step 5 — Schemas and routes for the three lists

**Model:** sonnet — three envelopes and three route bodies, all following phase 1's exact shape.

`backend/src/evertold/api/schemas/prompts.py` — add, modeled verbatim on `EntryPageOut`:

```python
class PromptPageOut(BaseModel):
    """One page of a journal's prompts, plus whether more follow."""

    items: list[PromptOut]
    has_more: bool
    next_offset: int | None

    @classmethod
    def from_page(cls, page: "Page[Prompt]") -> "PromptPageOut":
        return cls(
            items=[PromptOut.model_validate(prompt) for prompt in page.items],
            has_more=page.has_more,
            next_offset=page.next_offset,
        )


class AskPageOut(BaseModel):
    """One page of the questions a person has asked."""

    items: list[AskOut]
    has_more: bool
    next_offset: int | None

    @classmethod
    def from_page(cls, page: "Page[Ask]") -> "AskPageOut":
        return cls(
            items=[AskOut.from_ask(ask) for ask in page.items],
            has_more=page.has_more,
            next_offset=page.next_offset,
        )
```

with a `TYPE_CHECKING` block importing `Page` from `evertold.paging` and `Ask`/`Prompt` from
their domain modules, matching how `schemas/search.py` guards its service imports.

`backend/src/evertold/api/schemas/notifications.py` — add `NotificationPageOut` with the same
shape, built from `NotificationOut.from_view`.

`backend/src/evertold/api/schemas/__init__.py` — re-export `AskPageOut`, `NotificationPageOut`,
`PromptPageOut` and add all three to `__all__` in alphabetical position.

Routes:

- `backend/src/evertold/api/admin.py::list_journal_prompts` (line 767) → returns `PromptPageOut`,
  with `limit: Annotated[int, Query(ge=1, le=paging.MAX_PAGE_SIZE)] = paging.DEFAULT_PAGE_SIZE`
  and `offset: Annotated[int, Query(ge=0)] = 0` (import `from evertold import paging`). Keep the
  existing `service.get_journal(db, journal_id)` guard call first — it is the 404 path.
- `backend/src/evertold/api/viewer.py::list_asks` (line 46) → returns `AskPageOut`, same two
  query parameters.
- `backend/src/evertold/api/viewer.py::list_notifications` (line 52) → returns
  `NotificationPageOut`, same two query parameters.

Preserve every existing route docstring; append one sentence to each noting the page bound.

### Step 6 — Comment and pin the lists that stay unbounded

**Model:** sonnet — short rationale comments plus a test module that encodes the audit.

Add a rationale line to each list the audit clears, so a later session does not re-open the
question:

- `backend/src/evertold/people/service.py::list_people` (line 556) docstring:
  `Deliberately unbounded: this list is one household's members. It is bounded by how many people a family invites, not by how long they use the app — the growth-over-time lists (entries, prompts, asks, notifications) are the ones that page.`
- `backend/src/evertold/reactions/service.py::list_for_entry` (line 169) docstring:
  `Deliberately unbounded: bounded per parent row. One entry collects reactions from the handful of people who can read it, one row per (person, emoji), and `set_reaction` upserts rather than appends.`
- `backend/src/evertold/api/admin.py::list_audiences` and `::list_journal_facts`: one-line
  comments naming their bound (groups a Steward creates by hand; a journal's cast of named
  people).

New file `backend/tests/test_list_bounds_audit.py` — the audit as executable documentation:

```python
"""What pages and what does not, and why — `ENGINEERING-IMPROVEMENTS.md` item 5's audit.

A future session reading one of these list functions should not have to re-derive whether it
was overlooked or cleared. These tests fail if a paged list quietly loses its bound, and they
document (by naming them) the four lists that are bounded by construction.
"""
```

with the cases in the Tests table below.

## Tests

New file: `backend/tests/test_list_bounds_audit.py`. Fixtures from `backend/tests/conftest.py`
(`client`, `app_db`) and `backend/tests/factories.py`.

| Test name | Setup | Expected result |
|---|---|---|
| `test_admin_prompt_list_is_bounded_by_default` | Journal with `DEFAULT_PAGE_SIZE + 3` live prompts; Steward `GET /api/admin/journals/{id}/prompts` | 100 items, `has_more is True`, `next_offset == 100` |
| `test_admin_prompt_paging_preserves_the_custom_first_ordering` | 5 custom + 20 reservoir prompts, walked at `?limit=4` | Concatenated ids equal a single `?limit=500` call's ids, in the same order |
| `test_ask_list_is_bounded_by_default` | Viewer who asked `DEFAULT_PAGE_SIZE + 2` questions; `GET /api/asks` | 100 items, `has_more is True` |
| `test_ask_paging_still_hides_an_answer_the_asker_may_not_read` | Asker with 3 asks, one answered by a `private` entry, walked at `?limit=1` | The private ask reports `answer_entry_id is None` on whichever page it lands |
| `test_notification_page_merges_both_arms_before_trimming` | One person with 3 `answered` and 3 `asked` notifications interleaved in time; `GET /api/notifications?limit=4` | The 4 items are the 4 newest **across both kinds**, not 4 from one arm |
| `test_notification_second_page_continues_the_merged_order` | Same fixture, `?limit=4&offset=4` | The remaining 2 items, `has_more is False`, and no id appears on both pages |
| `test_notification_arm_cap_covers_a_lopsided_page` | 10 `answered` notifications all newer than 1 `asked` one; `?limit=5` | All 5 items are `answered` rows — the older arm contributes nothing and nothing is dropped |
| `test_notification_limit_above_the_cap_is_rejected` | `?limit=501` | 422 |
| `test_admin_people_list_is_deliberately_unbounded` | 12 people; `GET /api/admin/people` | Response is still a bare JSON array of all 12 — pins the audit's "family-size bound" conclusion so an incidental change is visible |
| `test_entry_reactions_list_is_deliberately_unbounded` | One entry with reactions from 4 readers; `GET /api/entries/{id}/reactions` | Bare JSON array of 4 |

Also re-run the existing modules that call the changed services directly:
`test_prompt_fanout.py`, `test_prompt_personalization.py`, `test_viewer_asks.py`,
`test_admin_prompts.py`, and whatever `grep -rn "list_for(" backend/tests` turns up.

## Verification

```
cd backend && uv run pytest tests/test_list_bounds_audit.py tests/test_entries_pagination.py -x -q
cd backend && uv run pytest -x -q -n auto
cd backend && uv run ruff check src tests alembic
cd backend && uv run ruff format --check src tests alembic
```

`test_entries_pagination.py` passing unchanged is the acceptance test for step 2's extraction.

After the code changes, hand verification to the qa-boundary-tester agent per the user-global
workflow.
