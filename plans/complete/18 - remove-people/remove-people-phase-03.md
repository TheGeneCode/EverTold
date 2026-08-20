# Plan: Remove mistakenly-added people — Phase 3: Admin API

## Phase Context

Phase 3 of 4. Phase 1 built the removal core and its two chokepoints; Phase 2 closed every read
path, so a removed person is already invisible everywhere and a retired journal already drops out
of Viewers' apps — but nothing outside a Python REPL can trigger any of it.
This phase adds the four Steward-only endpoints and the three schema changes that put removal on
the wire. Run this after `remove-people-phase-02.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

Strategy index (decisions, naming rationale, out-of-scope list):
`c:/Users/localuser/dev/evertold/plans/remove-people/strategy-remove-people.md`.

## Context

The Steward's screens need four things: remove a person, put one back, list the removed ones, and
— before any of that — read exactly what removal would do, so the UI in Phase 4 can warn loudly
and point at export instead of springing a surprise on somebody's memories.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Schemas | `c:/Users/localuser/dev/evertold/backend/src/evertold/api/schemas.py` — `PersonJournalOut` (line ~144), `AdminPersonOut` (line ~158) |
| Admin router | `c:/Users/localuser/dev/evertold/backend/src/evertold/api/admin.py` — `_admin_person_out` (line ~148), the `# --- people ---` block (line ~228 onward) |
| Steward-only enforcement | already declared on the router: `dependencies=[Depends(get_current_steward)]` in `api/admin.py`. `StewardDep` gives the acting person |
| Service functions from Phase 1 | `people/service.py::remove_person(session, *, person_id, actor_person_id)`, `restore_person(session, *, person_id)`, `removal_impact(session, *, person_id, actor_person_id)`, `RemovalImpact`, `SelfRemovalError` |
| Service function from Phase 2 | `people/service.py::list_people(session, *, include_removed=False)` |
| Domain-exception → HTTP mapping | `c:/Users/localuser/dev/evertold/backend/src/evertold/main.py::_ERROR_MAP` (line ~53). `LastStewardError` is **already** there at 409 with "There has to be at least one helper."; `SelfRemovalError` is new |
| Closest analogous route pair | `revoke_person_journal` (`DELETE /people/{person_id}/grants/{journal_id}`, returns the remaining state rather than 204) and `give_person_journal` (`POST /people/{person_id}/journal`) in `api/admin.py` |
| Test precedent | `c:/Users/localuser/dev/evertold/backend/tests/test_admin_grants.py`, `test_admin_person_journal.py`, `test_admin_people_roles.py` — same fixtures and `steward_client` login pattern |

## Approach

Four routes, all on the existing `/admin` router so the Steward-only dependency is inherited
rather than repeated. `DELETE /people/{id}` and `POST /people/{id}/restore` both answer **200 with
the person's full `AdminPersonOut`** rather than 204, following `revoke_person_journal`'s
precedent: the Steward's screen re-renders from the response, so a removal that races another tab
leaves both tabs showing the truth. `GET /people/{id}/removal-impact` stays a route of its own
rather than becoming fields on `AdminPersonOut`, because the people *list* renders one row per
person and must not run four counting queries per row for a control only the person's own page
shows. `AdminPersonOut` gains only `removed_at`, and `PersonJournalOut` gains only `retired` —
both cheap, both needed by every row.

## Implementation Steps

**Model profile:** 0 opus · 4 sonnet · 0 haiku — assumes `/implement-plan` runs on Sonnet. No
escalation needed: every step is a well-specified addition modelled on a named neighbour in the
same file, and the judgment calls were all made in Phases 1–2.

### Step 1 — Schema additions

**Model:** sonnet — three additive changes in one file, each with documented intent.

In `c:/Users/localuser/dev/evertold/backend/src/evertold/api/schemas.py`:

**1a — `PersonJournalOut`** (line ~144). Add one field after `relation`:

```python
    # True when this journal was retired because its writer was removed
    # (`people/service.py::remove_person`). It has left every Viewer's switcher and feed, but its
    # entries, shares and export are untouched — so the Steward's screen must still offer the
    # export link, labelled honestly.
    retired: bool = False
```

Default `False` so no existing construction site breaks; `api/admin.py` sets it explicitly in
Step 2.

**1b — `AdminPersonOut`** (line ~158). Add one field immediately after `default_surface`:

```python
    # When a Steward removed this person from the family, or null. A removed person cannot sign
    # in (`auth/deps.py::resolve_current_person`) and receives no mail (`mail/prefs.py::may_send`),
    # but every grant and group membership they held is preserved, so `POST
    # /admin/people/{id}/restore` is a true undo. Only `GET /admin/people?include_removed=true`
    # ever returns a person with this set.
    removed_at: datetime | None = None
```

**1c — new response model**, placed immediately after `AdminPersonOut` and before
`PersonGrantOut`:

```python
class RemovalImpactOut(BaseModel):
    """What removing this person would do, for the Steward to read *before* they tap.

    Its own request, not fields on `AdminPersonOut`: the people list renders one row per person
    and would otherwise run four counting queries per row for a control only the person's own
    page shows. Mirrors `people/service.py::RemovalImpact` field for field.
    """

    person_id: str
    display_name: str
    # The journal they write, which removal would retire. Null for somebody who only reads.
    writes_journal_id: str | None
    writes_journal_title: str | None
    # Memories in that journal not in the trash — the number the warning quotes, and the reason
    # the screen offers an export link before the remove button.
    entry_count: int
    # How many other people would lose sight of that journal when it retires.
    reader_count: int
    # How many journals this person would stop being able to read.
    reads_count: int
    # Live device sessions that would be signed out.
    device_count: int
    # Why removal would be refused, or null. The screen disables the control *and* explains why,
    # rather than offering a button whose only outcome is a 409.
    blocked: Literal["last_steward", "self"] | None
```

`datetime` and `Literal` are already imported in this module.

### Step 2 — `_admin_person_out` carries the two new fields

**Model:** sonnet — two lines inside an existing builder.

In `c:/Users/localuser/dev/evertold/backend/src/evertold/api/admin.py::_admin_person_out` (line
~148), add `removed_at=person.removed_at,` to the `AdminPersonOut(...)` construction (next to
`default_surface=person.default_surface,`), and add `retired=entry.journal.retired_at is not
None,` to the `PersonJournalOut(...)` construction inside the `journals=[...]` comprehension.

Nothing else in this function changes. In particular `role` and `journal_id` keep their
historical primary-relationship meanings — the docstring already warns against "fixing" them.

### Step 3 — The four routes

**Model:** sonnet — modelled directly on `revoke_person_journal` and `give_person_journal`
immediately above them in the same file.

All in `c:/Users/localuser/dev/evertold/backend/src/evertold/api/admin.py`.

**3a — imports.** Add `RemovalImpactOut` to the `from evertold.api.schemas import (...)` block
(alphabetical; `ruff format` owns the ordering). Add `Query` to the existing
`from fastapi import ...` line. No new service import is needed — the module already has
`from evertold.people import service`.

**3b — `list_people`** (line ~230). Replace with:

```python
@router.get("/people")
def list_people(
    db: DbDep,
    include_removed: Annotated[bool, Query()] = False,
) -> list[AdminPersonOut]:
    """The family. Removed people only when asked for by name.

    Default-false so no existing caller starts seeing removed rows: the people list fetches once
    with `include_removed=true` and splits the result itself, which is one request rather than
    two and cannot show a person in both halves.
    """
    return [
        _admin_person_out(db, person)
        for person in service.list_people(db, include_removed=include_removed)
    ]
```

**3c — the removal routes.** Insert immediately after `give_person_journal` and before the
`GET /people/{person_id}/grants` route, so the three person-lifecycle routes sit together:

```python
@router.get("/people/{person_id}/removal-impact")
def person_removal_impact(person_id: str, current: StewardDep, db: DbDep) -> RemovalImpactOut:
    """What removing this person would do. Read-only — changes nothing.

    Read by the admin person page on load so its warnings are on screen *before* the control is,
    per UX-PRINCIPLES §7: no modal confirmation, so the explanation has to arrive with the button.
    `blocked` comes from the same helper `remove_person` raises on, so the sentence the Steward
    reads and the 409 they would have got cannot disagree.
    """
    impact = service.removal_impact(
        db, person_id=person_id, actor_person_id=current.person.id
    )
    return RemovalImpactOut(**asdict(impact))


@router.delete("/people/{person_id}")
def remove_person(person_id: str, current: StewardDep, db: DbDep) -> AdminPersonOut:
    """Remove somebody from the family. Reversible, and deletes nothing.

    200 with the person rather than 204, following `revoke_person_journal`: the Steward's screen
    re-renders from this response, so a removal that races another tab leaves both showing the
    truth — and the response is the only place the caller learns `removed_at`.

    409s come from the service via `main.py::_ERROR_MAP`: `LastStewardError` for the last live
    helper, `SelfRemovalError` for the caller themself.
    """
    service.remove_person(db, person_id=person_id, actor_person_id=current.person.id)
    person = service.get_person(db, person_id)
    logger.info("Steward %s removed person %s from the family", current.person.id, person_id)
    return _admin_person_out(db, person)


@router.post("/people/{person_id}/restore")
def restore_person(person_id: str, current: StewardDep, db: DbDep) -> AdminPersonOut:
    """Put a removed person back. Idempotent on somebody who is not removed.

    A true undo: removal deleted nothing, so this returns their journals and their groups exactly
    as they were. Their devices stay signed out and a retired journal comes back with its cadence
    still `off` — both deliberate, see `people/service.py::restore_person`.
    """
    service.restore_person(db, person_id=person_id)
    person = service.get_person(db, person_id)
    logger.info("Steward %s restored person %s to the family", current.person.id, person_id)
    return _admin_person_out(db, person)
```

Add `from dataclasses import asdict` to the module's imports for `person_removal_impact`.

Note on route ordering: `DELETE /people/{person_id}` does not collide with
`DELETE /people/{person_id}/grants/{journal_id}` — different path depth — and `POST
/people/{person_id}/restore` does not collide with `POST /people/{person_id}/journal` or
`/links`, since `restore` is a distinct literal segment. No `@router` reordering is required.

### Step 4 — Register `SelfRemovalError`, then tests

**Model:** sonnet — one registry line plus a route-level test file whose assertions are status
codes and response bodies.

**4a** — in `c:/Users/localuser/dev/evertold/backend/src/evertold/main.py`, add `SelfRemovalError` to
the `from evertold.people.service import (...)` block and add one row to `_ERROR_MAP`, beside the
existing `LastStewardError` row:

```python
    (SelfRemovalError, 409, "You can't remove yourself."),
```

`LastStewardError` needs no change — it is already mapped, and Phase 1 made it raisable for the
first time.

**4b** — create `c:/Users/localuser/dev/evertold/backend/tests/test_admin_remove_person.py`, modelled
on `tests/test_admin_grants.py`: the `client` fixture, `steward_client` to bootstrap and sign in,
and `login_as` where a second identity is needed. Cover exactly the table below.

## Tests

All in `backend/tests/test_admin_remove_person.py`. Fixtures: `client`, `app_db` from
`backend/tests/conftest.py`; `steward_client`, `login_as`, `make_person`, `make_journal`,
`make_grant`, `make_entry`, `make_audience` from `backend/tests/factories.py`. Every request is
made as a signed-in Steward unless the row says otherwise.

| Test name | Setup | Expected result |
|---|---|---|
| `test_delete_person_returns_the_removed_person` | a Viewer with a grant | 200; body's `removed_at` is not null; `roles` and `journals` still describe what they held |
| `test_delete_person_hides_them_from_the_default_list` | as above, then `GET /admin/people` | the removed id is absent; `GET /admin/people?include_removed=true` includes it |
| `test_delete_journaler_marks_their_journal_retired` | a Journaler with 1 entry | 200; the body's `journals` entry for that journal has `retired: true` |
| `test_delete_last_steward_is_409` | the bootstrapped Steward only; attempt via a directly-created second Steward who is themself removed first | 409, detail "There has to be at least one helper." |
| `test_delete_self_is_409` | Steward deletes their own person id | 409, detail "You can't remove yourself." |
| `test_delete_unknown_person_is_404` | a random uuid | 404 |
| `test_delete_person_as_a_viewer_is_403` | sign in as a Viewer via a claim link, then `DELETE /api/admin/people/{id}` | 403 — the router-level Steward dependency, unchanged |
| `test_restore_person_puts_them_back` | remove a Viewer who was in a group, then `POST /admin/people/{id}/restore` | 200; `removed_at` is null; `GET /admin/audiences/{id}` (or `GET /admin/journals/{jid}/audiences`) lists them as a member again |
| `test_restore_un_retires_the_journal` | remove a Journaler, restore them | the body's `journals` entry has `retired: false` |
| `test_restore_a_live_person_is_a_noop_200` | never-removed person | 200, `removed_at` null, no error |
| `test_removal_impact_for_a_journaler` | Journaler with 3 published + 1 trashed entry, 2 viewer grants | 200; `entry_count == 3`, `reader_count == 2`, `writes_journal_id` set, `blocked` null |
| `test_removal_impact_for_a_viewer_only` | Viewer granted on 1 journal | `writes_journal_id` null, `entry_count == 0`, `reads_count == 1` |
| `test_removal_impact_blocked_self` | Steward asks about themself | `blocked == "self"` |
| `test_removal_impact_blocked_last_steward` | lone Steward asked about by a second, temporary Steward | `blocked == "last_steward"` |
| `test_removal_impact_unknown_person_is_404` | random uuid | 404 |
| `test_removed_person_out_carries_retired_on_read_journals` | a Viewer granted on a journal whose writer is then removed; `GET /admin/people?include_removed=true` | that Viewer's `journals` entry for the retired journal has `retired: true` while their own `removed_at` stays null |
| `test_admin_people_roles` / `test_admin_grants` / `test_admin_person_journal` (existing) | no change | must still pass — `AdminPersonOut` and `PersonJournalOut` gained only defaulted fields |

## Verification

```
cd c:/Users/localuser/dev/evertold/backend && uv run pytest tests/test_admin_remove_person.py -x -q
cd c:/Users/localuser/dev/evertold/backend && uv run pytest tests/test_admin_api.py tests/test_admin_grants.py tests/test_admin_people_roles.py tests/test_admin_person_journal.py -x -q
cd c:/Users/localuser/dev/evertold/backend && uv run pytest -x -q -n auto
cd c:/Users/localuser/dev/evertold/backend && uv run ruff check src tests alembic && uv run ruff format --check src tests alembic
```

## Manual smoke test

Exercises the four routes against a running dev backend. Every request is a signed-in Steward:
the `/admin` router carries `dependencies=[Depends(get_current_steward)]`, so an unauthenticated
call answers `401 {"detail":"Not signed in"}` — which is exactly what you get if you skip Step 2
below, or run the curls without `-b cookies.txt`.

Run every command from **one** shell in `c:/Users/localuser/dev/evertold`, so `cookies.txt` lands in
one place and stays findable. Nothing here needs a browser, and nobody needs to be "signed in"
anywhere else — `cookies.txt` *is* the whole session.

### Step 1 — Start the backend

```
just dev-api
```

Leave it running and open a second shell for everything below. It serves on
`http://localhost:8000`, against `backend/data/evertold.db`.

Two things about that database, both of which bite before any route does:

- **A brand-new one has no tables.** `just dev-api` does not migrate. If Step 2 answers
  `500 Internal Server Error` and the API log says `no such table: person`, run `just migrate`
  and retry.
- **It is your real local dev data.** The smoke removes and restores a person. Removal is a soft
  delete and Step 8 puts them back, so that part is safe — but Steps 4–5 create a throwaway
  Journaler and Viewer that will sit in your people list afterwards. To leave the dev database
  untouched, run the whole smoke against a scratch one instead:

  ```
  cd backend
  EVERTOLD_DATA_DIR=/tmp/evertold-smoke uv run alembic upgrade head
  EVERTOLD_DATA_DIR=/tmp/evertold-smoke EVERTOLD_PUBLIC_BASE_URL=http://localhost:5173 \
    uv run uvicorn evertold.main:app --port 8000
  ```

### Step 2 — Sign in as the Steward and keep the cookie

This is the step the `curl -b cookies.txt` lines assume has already happened. `-c cookies.txt`
**writes** the jar; `-b cookies.txt` **reads** it. The session lives in an `HttpOnly` cookie named
`evertold_session`, so this is the only way to get one onto the command line.

First ask the instance which case you are in:

```
curl -s http://localhost:8000/api/auth/status
```

**`{"setup_complete":false,...}`** — empty database, so create the first Steward. The name and
password are yours to pick; they are only ever used by this smoke:

```
curl -s -c cookies.txt -X POST http://localhost:8000/api/auth/bootstrap \
  -H "Content-Type: application/json" \
  -d '{"display_name":"Sam","password":"correct-horse-battery"}'
```

**`{"setup_complete":true,...}`** — a Steward already exists, so log in instead;
`POST /api/auth/bootstrap` is permanently `409` once one does. On a database seeded by
`just demo` the credentials are `Demo Steward` / `demo-password` (`.demo/personas.json`):

```
curl -s -c cookies.txt -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"display_name":"Demo Steward","password":"demo-password"}'
```

Either way you get the Steward's `PersonOut` back. Confirm the jar works before going further —
if this line prints your name, every `-b cookies.txt` below will work:

```
curl -s -b cookies.txt http://localhost:8000/api/auth/me
```

> **Two ways this still says `not signed in`.** (1) The jar was never written — `-c` missing from
> the sign-in call, or you signed in from a different working directory. (2) You signed in against
> `localhost` and then called `127.0.0.1`, or the reverse: cookies are keyed by host, so the jar
> holds a `localhost` cookie that curl correctly refuses to send to `127.0.0.1`. Pick one spelling
> and use it throughout. The `Secure` flag on the cookie is *not* the problem — curl treats
> `localhost` and `127.0.0.1` as secure contexts and replays it over plain http.

### Step 3 — Learn the ids

`<id>` in every route below is a **`person.id`** — the `id` field of an `AdminPersonOut`, a uuid7
like `01a01f46-95d8-74ef-862f-826755e19ea8`. Never a journal id, a grant id, or a display name.

```
curl -s -b cookies.txt http://localhost:8000/api/admin/people
```

That returns one object per person; read `id` next to the `display_name` you mean. If the JSON is
too dense to scan (`jq` is not installed on this machine), pipe it through Python:

```
curl -s -b cookies.txt http://localhost:8000/api/admin/people \
  | python -c "import sys,json;[print(p['id'],p['display_name'],p['roles']) for p in json.load(sys.stdin)]"
```

Your own Steward id also comes from `GET /api/auth/me` — worth writing down, because Step 7 needs
it.

### Step 4 — Make a Journaler to remove

Skip Steps 4–5 if you would rather use people who already exist; just take their ids from Step 3.
Note the two ids in the response: `person.id` (call it `ROSE`) and `person.journals[0].journal_id`
(call it `JOURNAL`).

```
curl -s -b cookies.txt -X POST http://localhost:8000/api/admin/people/journaler \
  -H "Content-Type: application/json" \
  -d '{"display_name":"Grandma Rose"}'
```

### Step 5 — Give her a reader, so the impact numbers are not all zero

Substitute the `JOURNAL` id from Step 4:

```
curl -s -b cookies.txt -X POST http://localhost:8000/api/admin/people/viewer \
  -H "Content-Type: application/json" \
  -d '{"display_name":"Kate","journal_id":"<JOURNAL>"}'
```

### Step 6 — Read the impact (changes nothing)

```
curl -s -b cookies.txt http://localhost:8000/api/admin/people/<ROSE>/removal-impact
```

Expect `writes_journal_id` set to `JOURNAL`, `reader_count` 1 (Kate), `entry_count` 0 unless she
has written, and `blocked` null:

```json
{"person_id":"<ROSE>","display_name":"Grandma Rose","writes_journal_id":"<JOURNAL>",
 "writes_journal_title":"Grandma Rose's journal","entry_count":0,"reader_count":1,
 "reads_count":0,"device_count":0,"blocked":null}
```

Re-run it against **your own** Steward id from Step 3 and `blocked` becomes `"self"` — the field
Phase 4's UI reads to disable the control and explain why, rather than offering a button whose
only outcome is a 409.

### Step 7 — Remove her, and check the three consequences

```
curl -s -b cookies.txt -X DELETE http://localhost:8000/api/admin/people/<ROSE>
```

200 with her full `AdminPersonOut`, not 204. In that body: `removed_at` is now a timestamp, and
her `journals[0].retired` has flipped to `true` — the journal retired with her and has left every
Viewer's switcher. Her `roles` and `journals` still describe everything she held; removal deleted
nothing.

She is now absent from the default list and present only when asked for by name:

```
curl -s -b cookies.txt http://localhost:8000/api/admin/people
curl -s -b cookies.txt "http://localhost:8000/api/admin/people?include_removed=true"
```

Quote that second URL — an unquoted `?` or `&` is a shell metacharacter. In the
`include_removed=true` output, note that **Kate**'s row also shows `retired: true` on the journal
she reads, while her own `removed_at` stays `null`: she was not removed, the journal she reads was
retired.

The two refusals, both 409 carrying the copy the Steward's screen shows:

```
curl -s -b cookies.txt -X DELETE http://localhost:8000/api/admin/people/<YOUR-OWN-STEWARD-ID>
# {"detail":"You can't remove yourself."}
```

`LastStewardError` ("There has to be at least one helper.") needs a second Steward to ask on
behalf of the last one, which the command line cannot set up cheaply — it is covered by
`test_delete_last_steward_is_409` instead.

An unknown id is a 404 on every one of these routes:

```
curl -s -b cookies.txt http://localhost:8000/api/admin/people/00000000-0000-0000-0000-000000000000/removal-impact
# {"detail":"We couldn't find that person."}
```

### Step 8 — Put her back

```
curl -s -b cookies.txt -X POST http://localhost:8000/api/admin/people/<ROSE>/restore
```

200, `removed_at` back to `null`, and `journals[0].retired` back to `false` — on Kate's row too.
Her grants and group memberships return exactly as they were, because none of them were ever
deleted. Running it a second time, or on somebody who was never removed, is a quiet 200.

Her devices stay signed out and a restored journal comes back with its cadence still `off`; both
are deliberate (`people/service.py::restore_person`).
