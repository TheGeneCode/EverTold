# Plan: Search — Phase 5: FTS integrity, maintenance, and e2e

## Notes for future plans (from phase 4 as built)

- **The Journaler's search is `/find`, the Viewer's is `/search`.** Route groups do not change
  the URL, so both shells naming the page `search` would collide. Any e2e that drives the
  writer must go to `/find`; `/search` in a Journaler spec silently lands in the other shell.
- **One component behind both**: `$lib/components/SearchScreen.svelte`, mounted by two thin
  wrappers that pass `readHref` / `homeHref` / `homeLabel` / `showDraftBadge`. Test screen
  behaviour once against the component; test only the wiring against the routes.
- **Search runs on submit, never per keystroke.** An e2e that types and waits for results will
  hang — it must submit (click `search-submit`, or press Enter in `search-input`).
- **Test IDs**: `search-input`, `search-submit`, `search-hit`, `search-group`, `search-count`,
  `search-source`, `search-truncated`, `search-empty`, `search-idle`, `search-recent`,
  `search-recent-clear`, `search-badge-draft`, `search-error`; entry points `tab-search`
  (Viewer), `journaler-search` (header), `journal-search-field` (My Journal).
- **A hit's `?q=` carries the query, not an offset.** The reading view re-marks the words in
  whatever body is on screen via `$lib/components/HighlightedBody.svelte`, so an entry edited
  between the search and the tap still highlights correctly — and a query that no longer
  matches leaves the page where it opened rather than scrolling.
- **`title_marks` index the title exactly as stored, and `entryHeading` trims.** The screen
  renders the raw title when there is one so the offsets still line up; a heading passed
  through any further normalisation will silently lose its highlight, because `Marked` drops
  out-of-range marks by design.
- **Overlapping searches are resolved by a ticket** (`newest` in `SearchScreen`): only the
  most recent search may write `result`, `submitted`, or clear `busy`. Anything that adds a
  second way to start a search must go through `search()`, not around it.
- **`svelte/no-navigation-without-resolve` is suppressed in three places** with comments — the
  hrefs were already `resolve()`d by the route wrappers, and `goto` on `/find?q=…` appends a
  query string `resolve` cannot carry. Do not "fix" them by double-resolving.
- **`entryHeading` / `memoryDateSummary` now take structural subsets** (`Pick<Entry, …>`), not
  a whole `Entry`, so a `SearchHit` satisfies them directly. Narrowing them back breaks the
  search screen.
- **`Element.prototype.scrollIntoView` is stubbed in `$lib/components/test-setup.ts`** — jsdom
  ships none. Where the view actually lands is a Playwright question.

## Phase Context

Phase 5 of 5. Phases 1–2 built and exposed the backend search; phase 3 built `$lib/search/`;
phase 4 put `SearchScreen.svelte` behind `/search` (Viewer tab) and `/find` (Journaler header
button + the field on My Journal), with `?q=` highlighting on both reading views.

This phase closes the loop the brief asks for: proving the phase-2 FTS triggers hold under
*real* edit / trash / restore / sync flows rather than under direct SQL, shipping the
maintenance task the phase-12 restore drill will run, and the Playwright specs that walk the
whole thing as a family. Strategy index: `plans/search/strategy-search.md`.

Run this after `search-phase-04.md` is complete and all its tests pass. Sized for one
`/implement-plan` session; if a limit interrupts the run, just re-run `/implement-plan` — it
resumes from its checkpoint file.

## Context

`entry_fts` is an external-content FTS5 table: it stores its own copy of every title and body,
kept in step by three triggers written in phase 2 and, until now, never exercised by a query.
An external-content index that drifts does not error — it silently stops finding things, which
in this product means a memory that exists and cannot be found. So: tests that drive the real
write paths and then search, plus a rebuild the family can run when a restore leaves any doubt.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The index and triggers under test | `backend/alembic/versions/1312f37a0f4b_v1_schema.py:26-55` |
| Search service to assert through | `from evertold.search import service as search_service` |
| The only existing hard-delete path (must keep FTS in step) | `backend/src/evertold/jobs/purge.py:50` — deletes through the ORM so `entry_fts_ad` fires |
| Job-module style: flag inside the function, returns a count, logs | `backend/src/evertold/jobs/purge.py:16-70` |
| Sync push/pull write path to drive | `backend/src/evertold/sync/service.py`, `backend/tests/test_sync_api.py` |
| Entry write paths to drive | `POST /api/journals/{id}/entries`, `PATCH /api/entries/{id}`, `/publish`, `/trash`, `/restore` |
| e2e helpers — reuse, do not re-derive | `frontend/e2e/viewer.ts` — `aFamily`, `signInAsNewViewer`, `publishEntry`, `publishPrivateEntry`, `answerPileQuestion`, `askFollowUp`, `journalerEntryId`, `reloadUntil` |
| Offline e2e pattern | `frontend/e2e/offline.spec.ts` |
| Accessibility scan | `frontend/e2e/a11y.spec.ts` |
| Recipe file | `justfile` |

## Approach

Three strands, none of which depend on the others, so an interrupted run resumes cleanly.

**Integrity tests** drive the API and the sync push — never `session.execute("UPDATE entry
…")`. A test that writes SQL directly proves the trigger works when you write SQL directly,
which is the one case that never happens in production. Each test is the same shape: do the
thing a family does, then ask `search_service.search` whether the index agrees.

**Maintenance** is `rebuild_index` / `check_integrity` in `evertold.search.maintenance`, plus a
`__main__` guard and a `just` recipe. Modelled on `jobs/purge.py`: a plain function that takes
a session, returns something countable, and logs — schedulable later without being scheduled
now.

**e2e** is two specs. `search.spec.ts` walks Ruth's actual use case across the phase-4 family
fixture; `search-offline.spec.ts` takes the Journaler's context offline and proves the mirror
answers. Both reuse `viewer.ts` wholesale, including `reloadUntil` — the mirror-backed screens
read once per mount, so any hand-off between contexts needs a fresh load, never a
`waitForTimeout`.

Rejected: an admin HTTP endpoint for the rebuild. It is an ops action taken next to the
database during a restore, not something a Steward does from a phone, and an authenticated
route that rebuilds an index is a denial-of-service handle nobody asked for.

## Implementation Steps

### Step 1 — `backend/src/evertold/search/maintenance.py`
**Model:** opus — the recovery path; a rebuild that half-works leaves an index that lies.

```python
"""Putting the search index back in step with the entries it describes.

`entry_fts` is external-content: it keeps its own copy of every title and body, and three
triggers (`entry_fts_ai`/`_ad`/`_au`, phase 2) keep that copy current. Drift is silent by
construction — a stale index does not error, it just stops finding a memory that is sitting
right there. So this module exists for the two moments when the triggers cannot have run: a
restore from a Litestream/restic snapshot, and any future migration that rewrites `entry`.

Nothing schedules this. It is called by the phase-12 restore drill and by `just rebuild-index`,
which is the same deliberate-ops-decision posture `jobs/purge.py` takes.
"""

import logging

import sqlalchemy as sa
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from evertold.models import Entry

logger = logging.getLogger(__name__)


def check_integrity(session: Session) -> bool:
    """Whether `entry_fts` still agrees with `entry`. True is healthy.

    Runs FTS5's own `integrity-check` command, which compares the index against the content
    table and raises `SQLITE_CORRUPT` through SQLAlchemy as `OperationalError` when they have
    diverged. Catching rather than propagating: the caller is a drill or a CLI that wants an
    answer, and "the index is broken" is an answer, not an exception.
    """
    try:
        session.execute(sa.text("INSERT INTO entry_fts(entry_fts, rank) VALUES('integrity-check', 0)"))
        return True
    except OperationalError:
        logger.warning("entry_fts failed its integrity check", exc_info=True)
        return False


def rebuild_index(session: Session) -> int:
    """Discard and re-derive the whole index from `entry`. Returns how many rows it covers.

    `'rebuild'` is FTS5's own command for exactly this and is the only correct way to do it:
    deleting and re-inserting by hand would have to reproduce the tokenizer configuration
    (`porter unicode61`) from the migration, and a rebuild that quietly used the default
    tokenizer would leave an index that works for exact words and fails for every stem.

    Safe to run at any time and safe to run twice — it reads `entry` and writes only
    `entry_fts`, so a memory cannot be lost by running it. Commits, matching every other
    service in this codebase.
    """
    session.execute(sa.text("INSERT INTO entry_fts(entry_fts) VALUES('rebuild')"))
    session.commit()
    covered = session.execute(sa.select(sa.func.count()).select_from(Entry)).scalar_one()
    logger.info("Rebuilt entry_fts over %d entries", covered)
    return covered


def main() -> None:
    """`uv run python -m evertold.search.maintenance` — check, rebuild, check again.

    Rebuilding unconditionally rather than only on a failed check: the check catches
    structural divergence, not a stale row that happens to still parse, and a rebuild at
    family scale costs a fraction of a second.
    """
```

`main()` opens a session via the same helper `evertold.db` gives the app, prints the before
and after check results and the covered count, and exits non-zero if the *second* check fails.

### Step 2 — `just rebuild-index` and docs
**Model:** haiku — one recipe plus two documentation edits against a settled design.

Add to `justfile`, after `migrate`:

```
# Rebuild the full-text search index from `entry`. Run this after restoring the database
# from a backup — the FTS triggers cannot have fired for rows a restore wrote directly.
# Safe to run at any time; it only ever rewrites `entry_fts`, never an entry.
rebuild-index:
    cd backend && uv run python -m evertold.search.maintenance
```

In `docs/ARCHITECTURE.md` §Search, add one sentence naming `just rebuild-index` as the
maintenance path and pointing at the phase-12 restore drill. In `README.md`, add the recipe to
whatever operations list already names `just migrate`.

### Step 3 — `backend/tests/test_search_integrity.py`
**Model:** opus — proves a silent failure mode; a test that drives the wrong path passes while the index rots.

Every test uses the `client` fixture and drives real endpoints, then asserts through
`search_service.search`. Open the module with the reason:

```python
"""The FTS triggers, exercised the way a family exercises them.

Deliberately no direct SQL anywhere in this file. `entry_fts_au` fires on
`UPDATE OF title, body ON entry`, which means a write path that updates by any other route —
a bulk `session.execute(update(...))`, a future column rename — silently stops maintaining
the index. A test that issues its own UPDATE proves the trigger works for tests. These drive
the endpoints and the sync push instead, so a regression in a *write path* fails here.
"""
```

Cover the integrity rows in the Tests table.

### Step 4 — `backend/tests/test_search_maintenance.py`
**Model:** sonnet — a small suite over two fully-specified functions, with a deliberate-corruption fixture.

Cover the maintenance rows in the Tests table. The corruption case matters most: disable the
triggers, write through them, prove search misses, then rebuild and prove it hits. Drop and
re-create the triggers around the write using the exact DDL from
`1312f37a0f4b_v1_schema.py:34-53` — import the module's `_TRIGGERS_UP` and `_TRIGGER_NAMES`
rather than retyping them, so the test cannot drift from the migration.

### Step 5 — `frontend/e2e/search.spec.ts`
**Model:** opus — the family-level proof, and the only test that would catch a leak the unit tests' fixtures never construct.

Three tests, all built on `aFamily(browser, page, 'Se')` from `frontend/e2e/viewer.ts` and all
disposing in a `finally`:

```typescript
/**
 * Search, from the reader's side.
 *
 * The canonical case from ARCHITECTURE.md §Search — somebody types a person's name and gets
 * every permitted memory that mentions them. Runs against the same `aFamily` fixture the
 * viewer specs use, so what it proves is what a real family sees, not what a factory built.
 *
 * Cross-journal grouping is **not** exercised here, and cannot be: a Viewer cannot be given
 * a second journal through any current surface (`create_viewer` makes the grant with the
 * person, reissuing a link copies the payload it already had, and there is no add-grant
 * endpoint). Grouping is covered at unit level in `backend/tests/test_search_service.py`
 * (`test_search_groups_by_journal`) and `frontend/src/lib/search/local.test.ts`. Closing this
 * gap is a Steward-admin change, not a search change.
 */
```

1. **`a viewer finds a permitted story by a person's name`** — the Journaler publishes two
   entries with `publishEntry`, one mentioning `Ruth` in the body and one not; the Viewer uses
   `reloadUntil('/search', …)` — actually navigate to `/search`, submit the query, and wrap the
   whole submit-and-assert in `expect.poll` the way `reloadUntil` does, because the server
   search depends on the Journaler's push having landed. Assert exactly one `search-hit`, that
   it contains the title, and that the snippet contains a `<mark>` reading `Ruth`.
2. **`search never returns a private story`** — the Journaler publishes one `publishEntry` and
   one `publishPrivateEntry`, both containing the same distinctive word. The Viewer searches
   that word: exactly one hit, and `expect(page.getByTestId('search-hit')).not.toContainText(
   privateTitle)`. This is the leak test, at the level a leak would actually reach a person.
3. **`tapping a result opens the story with the match highlighted`** — from the results of
   test 1, click the hit, assert the URL carries `?q=`, assert
   `page.getByTestId('viewer-entry-body').locator('mark')` is visible and reads the term.

Use `uniqueName`-style distinctive terms per test (both Playwright projects share one uvicorn
and one SQLite file with `fullyParallel` on), exactly as `viewer.ts` documents.

### Step 6 — `frontend/e2e/search-offline.spec.ts`
**Model:** opus — offline timing; the wrong wait makes this test flake rather than fail.

One test, `a journaler finds their own story with no network`:

1. `aFamily(...)`, then `publishEntry(family.journaler.page, title, body)` with a distinctive
   word.
2. `reloadUntil(family.journaler.page, '/journal', (p) => p.getByText(title))` — the mirror
   must hold the entry before the network goes away, and that is a UI signal, not a timeout.
3. `await family.journaler.page.context().setOffline(true)` — the same call
   `frontend/e2e/offline.spec.ts` uses.
4. Go to `/find`, submit the word.
5. Assert the hit is present **and** that `search-source` shows
   `strings.search.sourceDevice` — the chip is the honesty requirement, so it is part of the
   assertion, not a nicety.
6. `setOffline(false)`, search again, assert the hit is still there and `search-source` is now
   absent. This is what proves the fallback is a fallback and not the only path.
7. `finally { await family.dispose(); }`.

### Step 7 — Accessibility scan
**Model:** sonnet — extending an existing spec with two routes, over a settled DOM.

Add both search screens to `frontend/e2e/a11y.spec.ts` alongside the routes it already scans:
`/search` as the Viewer and `/find` as the Journaler, each with a query already run so the
results, the group headings, the `<mark>` elements, and the status chip are all in the DOM
when axe runs — an empty search box would scan almost nothing. Do **not** add the journal
switcher or the `/ask` journal picker; the comment in that file explaining why they are
excluded still holds.

## Tests

Backend fixtures: `backend/tests/conftest.py` — `client`, `app_db`, `db_session`.
e2e helpers: `frontend/e2e/viewer.ts`, `frontend/e2e/journaler.ts`, `frontend/e2e/steward.ts`.

| Test name | Setup | Expected result |
|---|---|---|
| `test_created_entry_is_immediately_searchable` | `POST /api/journals/{id}/entries` with body "wedding", publish | `search(…, "wedding")` returns it (`entry_fts_ai`) |
| `test_edited_body_is_searchable_by_the_new_words_only` | `PATCH` body "wedding" → "harvest" | `"harvest"` hits, `"wedding"` misses (`entry_fts_au`) |
| `test_edited_title_is_searchable` | `PATCH` title to a distinctive word | that word hits with `title_marks` non-empty |
| `test_trashed_entry_leaves_results_and_restore_returns_it` | `/trash` then `/restore` | miss, then hit — proving the service's trash rule, not a trigger |
| `test_purged_entry_leaves_the_index` | trash, set `purge_enabled`, back-date `deleted_at`, run `purge_expired_trash` | miss; and no orphan: a fresh entry re-using that rowid is not found by the purged entry's words (`entry_fts_ad`) |
| `test_entry_written_through_sync_push_is_searchable` | `POST /api/sync/push` with a `create` op carrying a distinctive body, then a `publish` op | search finds it — the offline write path maintains the index too |
| `test_entry_edited_through_sync_push_is_searchable` | push an `update` op changing the body | new words hit, old words miss |
| `test_conflict_copy_is_searchable_by_its_own_words` | push an `update` with a stale `base_rev` so a conflict copy is created | the copy is findable by its own body, and only by the Journaler |
| `test_check_integrity_passes_on_a_healthy_index` | fresh migrated DB with entries | `check_integrity` is True |
| `test_rebuild_index_returns_the_entry_count` | 3 entries | returns 3 |
| `test_rebuild_repairs_a_drifted_index` | drop the three triggers (`_TRIGGER_NAMES` from the migration module), insert an entry, search → miss; re-create the triggers, `rebuild_index`, search | miss, then hit |
| `test_rebuild_is_idempotent` | run `rebuild_index` twice | same count; search results identical after each |
| `test_rebuild_preserves_stemming` | entry body "we were dancing"; rebuild; search `"dance"` | hit — proves the rebuild kept `porter unicode61` |
| `a viewer finds a permitted story by a person's name` | `aFamily`; two published entries, one naming Ruth | one `search-hit`, snippet contains a `<mark>` reading Ruth |
| `search never returns a private story` | `aFamily`; `publishEntry` + `publishPrivateEntry` sharing a word | one hit; the private title never appears |
| `tapping a result opens the story with the match highlighted` | continue from the first spec | URL carries `?q=`; `viewer-entry-body mark` visible with the term |
| `a journaler finds their own story with no network` | `aFamily`; publish; `reloadUntil('/journal')`; `setOffline(true)` | hit present, `search-source` reads `strings.search.sourceDevice`; back online the hit remains and the chip is gone |
| `a11y: viewer search results` | `/search` with a query run | 0 axe violations |
| `a11y: journaler search results` | `/find` with a query run | 0 axe violations |

## Verification

```
cd backend && uv run pytest tests/test_search_integrity.py tests/test_search_maintenance.py -x -q
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
cd frontend && npx playwright test e2e/search.spec.ts e2e/search-offline.spec.ts
just check
```

`just check` last, in full — it is the pre-commit gate (`lint-api test-api lint-web test-web
test-e2e`) and this is the phase that finishes the feature.

Then the manual drill this phase exists to support:

```
just migrate
just rebuild-index          # prints the pre-check, the covered count, and the post-check
```

Search for a word you know is in an entry, before and after. Identical results both times.
