# Plan: Export & Import — Phase 4: Export API + permission proof

## Phase Context

Phase 4 of 8. Phase 3 delivered `build_archive` and the scope resolver.
This phase puts them behind HTTP — two routes, streamed, with a download filename — and
proves with the phase-2 permission-matrix oracle that an archive never contains an entry its
downloader could not have read on screen.
Run this after `export-import-phase-03.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `plans/10 - export-import/strategy-export-import.md` for the archive format.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Router style for an everyone-endpoint | `backend/src/evertold/api/search.py` — its module docstring states exactly why such a route gets its own module |
| Auth dependency | `backend/src/evertold/auth/deps.py` — `CurrentPersonDep` |
| Session dependency | `backend/src/evertold/db.py` — `get_session`; the `DbDep` alias pattern in `api/search.py:23` |
| Router registration | `backend/src/evertold/api/__init__.py` — `api_router.include_router(...)` |
| Error mapping | `backend/src/evertold/main.py:39-48` — `_ERROR_MAP` already covers `NotFoundError` → 404 |
| Export machinery | `evertold.export` — `ExportScope`, `ScopeKind`, `build_archive`, `archive_filename` |
| **The oracle** | `backend/tests/test_visibility_property.py` — `build_random_world(session, rng)`, `oracle_visible(world, person_id, entry)`, and the `@pytest.mark.parametrize("seed", range(25))` shape |
| API test fixtures | `backend/tests/conftest.py` — `client`, `app_db` (must be requested *with* `client`); `backend/tests/factories.py` — `steward_client`, `login_as` |
| Entry-route precedent | `backend/src/evertold/api/entries.py` — path-param routes and their guards |

## Approach

Export gets its own router for the reason `api/search.py` spells out: it is neither
Journaler-only nor Viewer-only, and a route with no uniform guard sitting among routes that all
share one is how a guard eventually gets copied from the wrong neighbour. The response is a
`FileResponse` over the temp file `build_archive` produced, with a `BackgroundTask` that unlinks
it after the body is sent — that streams in chunks without holding an archive per concurrent
request in memory, and it cleans up even when the client disconnects mid-download.

The permission proof is the phase's real deliverable. Rather than hand-writing a matrix, it
reuses the phase-2 generator: build a random world, ask every person for an export of every
journal they can reach, and assert the entry ids inside the zip equal exactly the ids
`oracle_visible` says yes to. That is the same technique that guards search, so a future change
to `visible_entry_filter` is caught in both places at once.

## Implementation Steps

### Step 1 — `backend/src/evertold/api/export.py`
**Model:** opus — response lifetime (temp-file cleanup on disconnect) and a header built from user-supplied text.

New file.

```python
"""Export: the archive endpoint every signed-in person calls with the same meaning.

Its own module for the reason `search.py` documents — this route carries no uniform guard.
A Journaler exporting their own journal, a Steward exporting someone else's and a Viewer
exporting what they were shown all run the identical code, differing only in what
`visible_entry_filter` lets into the zip.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from evertold.auth.deps import CurrentPersonDep
from evertold.db import get_session
from evertold.export import ExportScope, ScopeKind, archive_filename, build_archive
from evertold.models import utcnow

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]

#: A selection is a person ticking memories on one screen, not a scripted bulk pull. The cap
#: keeps a hand-built query string from becoming a 10k-term SQL `IN`.
MAX_SELECTED_ENTRIES = 500
```

Two routes:

```python
@router.get("/journals/{journal_id}/export")
def export_journal(
    journal_id: str,
    current: CurrentPersonDep,
    db: DbDep,
    entry_id: Annotated[list[str], Query()] = [],          # repeatable
    occurred_from: date | None = None,
    occurred_to: date | None = None,
    era_label: Annotated[str | None, Query(max_length=200)] = None,
) -> FileResponse: ...


@router.get("/entries/{entry_id}/export")
def export_entry(entry_id: str, current: CurrentPersonDep, db: DbDep) -> FileResponse: ...
```

`export_journal`:
- `kind = ScopeKind.selection` when any of `entry_id` / `occurred_from` / `occurred_to` /
  `era_label` is given, else `ScopeKind.journal`. No `scope=` parameter: the shape of the
  request already says which it is, and a `scope` string that disagreed with the filters would
  be a third thing to validate.
- `len(entry_id) > MAX_SELECTED_ENTRIES` → `HTTPException(400, "That's more memories than we can put in one file at once.")`
- `occurred_from > occurred_to` → `HTTPException(400, "Those dates are the wrong way round.")`

`export_entry` looks the entry up only far enough to learn its `journal_id`, then delegates:
`entry = db.get(Entry, entry_id)`; `None` → `NotFoundError`. **Do not** trust that row for
permission — `resolve()` re-checks through the predicate. Reading `journal_id` off an entry the
caller cannot see reveals nothing (they must already know the id to ask).

Shared tail (a module-private `_archive_response`):

```python
generated_at = utcnow()
path = build_archive(db, current.person.id, scope, generated_at=generated_at)
return FileResponse(
    path,
    media_type="application/zip",
    filename=archive_filename(...),          # Starlette quotes it into Content-Disposition
    background=BackgroundTask(path.unlink, missing_ok=True),
)
```

`archive_filename` already scrubs to `[a-z0-9-]`, so nothing a person typed can inject a
header. State that in a comment — it is the reason the scrub lives in the builder and not here.

### Step 2 — Register the router
**Model:** haiku — a two-line edit.

`backend/src/evertold/api/__init__.py`: `from evertold.api.export import router as export_router`
and `api_router.include_router(export_router)` after `search_router`.

### Step 3 — `backend/tests/test_export_api.py`
**Model:** sonnet — route-level assertions modelled on `test_search_api.py`, backed by the Tests table.

New file, `client` + `app_db` + `factories`. Reads the response with
`zipfile.ZipFile(io.BytesIO(response.content))`.

Add a module helper both this file and `test_export_visibility.py` import:

```python
def entry_ids_in(payload: bytes) -> set[str]:
    with zipfile.ZipFile(io.BytesIO(payload)) as zf:
        return {row["id"] for row in json.loads(zf.read("data/entries.json"))}
```

### Step 4 — `backend/tests/test_export_visibility.py`
**Model:** opus — the security proof of the export half.

New file. Mirrors `test_visibility_property.py`'s shape:

```python
@pytest.mark.parametrize("seed", range(25))
def test_archive_contents_match_the_oracle(db_session: Session, seed: int) -> None:
    world = build_random_world(db_session, random.Random(seed))
    for person in world.people:
        for journal in world.journals:
            scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
            try:
                path = build_archive(db_session, person.id, scope)
            except NotFoundError:
                # No relationship with this journal at all: refusing is the correct answer,
                # and the oracle must agree there was nothing to show.
                assert not any(
                    oracle_visible(world, person.id, e)
                    for e in world.entries if e.journal_id == journal.id
                )
                continue
            expected = {
                e.id for e in world.entries
                if e.journal_id == journal.id and oracle_visible(world, person.id, e)
            }
            assert entry_ids_in(path.read_bytes()) == expected
            path.unlink()
```

Import `build_random_world` / `oracle_visible` directly from `tests.test_visibility_property`
(same package; `test_search_visibility.py` is the precedent for that import).

### Step 5 — `.env.example` / README touch-up
**Model:** haiku — documentation only.

No new settings are introduced, so `.env.example` is unchanged. Add one line to `README.md`'s
feature list noting that any signed-in person can download an archive of what they can see, and
that the Steward's copy is at `/admin/journals/{id}/export` (arriving in phase 8).

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_export_requires_a_session` | No cookie | 401 |
| `test_journaler_exports_own_journal` | Journaler with 2 published + 1 draft + 1 trashed | 200, `application/zip`, all 4 entry ids present |
| `test_steward_exports_someone_elses_journal` | Steward, another person's journal | 200; drafts and trash present; `manifest["generated_by"]["role"] == "steward"` |
| `test_viewer_export_is_scoped` | Viewer with a grant + standing membership; journal has a published, a private and a draft entry | Only the published id; `manifest["includes_drafts"] is False` |
| `test_stranger_gets_404` | Signed-in person with no relationship | 404 with the "We couldn't find that journal." copy |
| `test_content_disposition_names_the_file` | Journaler "Ruth" | Header matches `attachment; filename="evertold-ruth-YYYY-MM-DD.zip"` |
| `test_content_disposition_is_scrubbed` | Journaler named `Ruth"; drop table` | Filename matches `^evertold-[a-z0-9-]+-\d{4}-\d{2}-\d{2}\.zip$`; no `"` or `;` inside the filename token |
| `test_selection_by_dates` | Entries in 1955/1972/1990 | `?occurred_from=1970-01-01&occurred_to=1980-01-01` → only 1972; `manifest["scope"]["kind"] == "selection"` |
| `test_selection_by_entry_ids` | 3 entries | `?entry_id=a&entry_id=b` → exactly a and b |
| `test_selection_rejects_backwards_dates` | Any journal | `?occurred_from=1990-01-01&occurred_to=1955-01-01` → 400 |
| `test_selection_rejects_too_many_ids` | 501 `entry_id` params | 400, nothing built |
| `test_single_entry_export` | One published entry | 200; `data/entries.json` has length 1; `manifest["scope"]["kind"] == "entry"` |
| `test_single_entry_export_respects_visibility` | A private entry, requested by a viewer | 404 |
| `test_temp_file_is_cleaned_up` | Count `*.zip` in `tempfile.gettempdir()` before and after a successful export | No net increase (the `BackgroundTask` ran) |
| `test_archive_contents_match_the_oracle` (25 seeds) | `build_random_world` | Entry ids in the zip equal `oracle_visible`'s answer, for every person × journal |

## Verification

```
cd backend && uv run pytest tests/test_export_api.py tests/test_export_visibility.py -x -q
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
cd backend && uv run pytest -x -q
```

Manual smoke: `just dev-api`, sign in as the dev Steward, then
`curl -b evertold_session=dev-steward-token http://localhost:8000/api/journals/<id>/export -o out.zip && unzip -l out.zip`
— eleven members in the documented order.
