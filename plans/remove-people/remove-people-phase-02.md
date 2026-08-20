# Plan: Remove mistakenly-added people — Phase 2: Read-path filters

## Phase Context

Phase 2 of 4. Phase 1 added `person.removed_at` / `journal.retired_at`, the
`remove_person` / `restore_person` / `removal_impact` service functions, and the two
chokepoints (session auth, outbound mail) — so a removed person can no longer sign in or be
emailed, but every list in the app still names them and a retired journal still shows in every
Viewer's switcher.
This phase closes the seven read paths that must stop naming a removed person, and gives
retirement its two effects: journals drop out of listings, and the cadence scheduler skips them.
Run this after `remove-people-phase-01.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

Strategy index (decisions, naming rationale, out-of-scope list):
`c:/Users/localuser/dev/evertold/plans/remove-people/strategy-remove-people.md`.

## Context

Removal is enforced at the auth boundary, so a missed filter here leaks a *name*, never a
memory — but a removed person offered in the elder's share picker, or still counted as a digest
recipient, is exactly the "the app hasn't noticed" feeling this feature exists to fix. One of
these edits carries a real data risk: the group-roster read and the replace-all group write have
to be changed **together**, or saving a group's members will silently delete the removed
person's membership and turn Restore back into a re-setup.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| People service (5 functions to edit) | `c:/Users/localuser/dev/evertold/backend/src/evertold/people/service.py` — `help_contact`, `list_people`, `audience_member_ids`, `set_audience_members`, `_require_grants_on` |
| Journals service (2 functions to edit) | `c:/Users/localuser/dev/evertold/backend/src/evertold/journals/service.py` — `list_journals` (line ~117), `list_journal_readers` (line ~146) |
| Digest recipient sweep | `c:/Users/localuser/dev/evertold/backend/src/evertold/jobs/digest.py` — the `candidates` query (line ~55) |
| Cadence journal sweep | `c:/Users/localuser/dev/evertold/backend/src/evertold/jobs/cadence.py` — the `journals` query (line ~64) |
| Import matcher | `c:/Users/localuser/dev/evertold/backend/src/evertold/importer/people.py::match_people` (line ~70, docstring at line ~74 explicitly says there is no soft-delete on `person` — it is now wrong) |
| The predicate NOT to touch | `c:/Users/localuser/dev/evertold/backend/src/evertold/journals/visibility.py::visible_entry_filter` — pinned by `tests/test_visibility_property.py`; retirement is a listing state, not an access gate |
| Export path that must keep working | `c:/Users/localuser/dev/evertold/backend/src/evertold/export/scope.py` (lines 86, 157: `person.is_steward` gets owner-level export) reached via `api/export.py::export_journal` |
| Client-side pruning that needs no change | `frontend/src/lib/sync/mirror.ts::putJournals` (replaces the journal cache, deleting stale ids) and `frontend/src/lib/viewer/feed.ts::feedItems` (drops entries whose journal is not cached) |
| Test factories / fixtures | `c:/Users/localuser/dev/evertold/backend/tests/factories.py`, `c:/Users/localuser/dev/evertold/backend/tests/conftest.py` |

## Approach

Each filter is a single `Person.removed_at.is_(None)` (or `Journal.retired_at.is_(None)`) clause
added to a query that already exists. `list_people` gains an `include_removed: bool = False`
keyword so the admin screen can render its "Removed" disclosure from the same function rather
than growing a second query. Retirement is applied in exactly two places — `list_journals` and
the cadence sweep — and deliberately nowhere else: `visible_entry_filter`, `sync/service.py::pull`
and `export/scope.py` are all left alone, because dropping the journal from `GET /api/journals` is
already enough to prune it from the client mirror and the feed (`putJournals` replaces rather
than merges), and because export must always work.

The one non-mechanical change is the audience roster. `audience_member_ids` feeds the Steward's
group editor, and `set_audience_members` is replace-all — so filtering the read without changing
the write would make the next save delete the removed person's membership. `set_audience_members`
therefore only ever adds and removes among people who are **not** removed, leaving a removed
member's row untouched, and `_require_grants_on` keeps working unchanged because the grant it
checks was never deleted.

## Implementation Steps

**Model profile:** 1 opus · 4 sonnet · 1 haiku — assumes `/implement-plan` runs on Sonnet;
`opus` steps escalate to a subagent.

### Step 1 — `people/service.py`: the two person listings

**Model:** sonnet — two one-clause query changes in one file.

**1a — `help_contact`.** The "Need help? Call ⟨Steward⟩" footer must never name somebody who was
removed. In the existing `sa.select(Person)` add `Person.removed_at.is_(None)` beside
`Person.is_steward.is_(True)`, and append to the docstring:

```
    Removed Stewards are skipped: `remove_person` keeps `is_steward` True so Restore is a true
    undo, so the footer would otherwise print the name and number of somebody who can no longer
    answer. A family with no live Steward falls back to `NO_STEWARD_NAME`, which is what that
    constant is for.
```

**1b — `list_people`.** Replace the one-line body with:

```python
def list_people(session: Session, *, include_removed: bool = False) -> Sequence[Person]:
    """Everyone in the family, oldest first. Removed people are excluded by default.

    `include_removed` is what the admin people list's "Removed" disclosure reads, so the Steward
    has one function and one ordering for both halves of that screen rather than a second query
    that could drift out of step with this one. Every other caller wants the default: a removed
    person must not appear in a picker, a roster, or a count.
    """
    query = sa.select(Person).order_by(Person.created_at.asc())
    if not include_removed:
        query = query.where(Person.removed_at.is_(None))
    return session.execute(query).scalars().all()
```

### Step 2 — `people/service.py`: the audience roster read and write

**Model:** opus — filtering the read without changing the replace-all write silently deletes a
removed person's group membership on the next save, which turns Restore from an undo into a
re-setup. Nothing in the type system or the existing suite catches it.

Both functions are in `c:/Users/localuser/dev/evertold/backend/src/evertold/people/service.py`.
`sa` is `sqlalchemy`, and `Person`, `AudienceMember`, `Grant`, `Audience` are already imported
there from `evertold.models`.

**2a — `audience_member_ids`** currently reads:

```python
def audience_member_ids(session: Session, audience_id: str) -> Sequence[str]:
    return (
        session.execute(
            sa.select(AudienceMember.person_id).where(AudienceMember.audience_id == audience_id)
        )
        .scalars()
        .all()
    )
```

Replace it with:

```python
def audience_member_ids(session: Session, audience_id: str) -> Sequence[str]:
    """Who is in this group, as far as anybody is shown. Removed people are left out.

    Paired with `set_audience_members`, which is replace-all: if this read hid a removed member
    but that write took its `person_ids` as the whole truth, the Steward's next save of *any*
    change to this group would delete a membership nobody chose to remove — and `restore_person`
    would then hand the person back their grant but not their group. The two functions are one
    decision; do not change either alone.
    """
    return (
        session.execute(
            sa.select(AudienceMember.person_id)
            .join(Person, Person.id == AudienceMember.person_id)
            .where(AudienceMember.audience_id == audience_id, Person.removed_at.is_(None))
        )
        .scalars()
        .all()
    )
```

**2b — `set_audience_members`.** The current body loads `current` as every `AudienceMember` row
for the audience, deletes those not in `wanted`, and adds the rest. Change the load so removed
people are never candidates for deletion. Replace the `current = {...}` comprehension and the
delete loop with:

```python
    # Only rows for people who are NOT removed. A removed member's row is invisible to
    # `audience_member_ids`, so it is absent from the `person_ids` this replace-all receives —
    # and treating that absence as "take them out of the group" would destroy a membership the
    # Steward never saw, let alone chose to change. Their row simply is not this call's business.
    current = {
        member.person_id: member
        for member in session.execute(
            sa.select(AudienceMember)
            .join(Person, Person.id == AudienceMember.person_id)
            .where(AudienceMember.audience_id == audience_id, Person.removed_at.is_(None))
        ).scalars()
    }
    wanted = set(person_ids)
    for person_id, member in current.items():
        if person_id not in wanted:
            session.delete(member)
    for person_id in wanted - current.keys():
        session.add(AudienceMember(audience_id=audience_id, person_id=person_id))
```

Leave the `_require_grants_on(session, journal_id=audience.journal_id, person_ids=person_ids)`
call above it exactly as it is: removal never deleted the `Grant`, so that guard still passes
for a live person and still refuses an ungranted one. Note that `wanted - current.keys()` can
now contain a removed person id only if a caller passes one explicitly — that is a Steward
re-adding somebody the UI does not offer, `session.add` would violate the composite primary key,
and it is not a case to defend against here.

Also add `include_removed`-free note to the docstring's first line so it reads:

```python
    """Replace-all membership. Every person must already hold a grant on this journal.

    Removed people are outside this call entirely — see `audience_member_ids`.
    """
```

### Step 3 — `journals/service.py`: retirement and the share picker

**Model:** sonnet — two query changes, each with a named test.

**3a — `list_journals`** (line ~117). Add the retirement filter and explain the blast radius:

```python
def list_journals(session: Session, person_id: str) -> list[Journal]:
    """Journals the person writes or has been granted access to, excluding retired ones.

    Retirement's whole effect lives here. `GET /api/journals` is what the Viewer's header
    switcher, `session.ts::landingRouteFor` and the journal mirror all read, and
    `sync/mirror.ts::putJournals` **replaces** that mirror rather than merging into it — so
    dropping a retired journal from this list prunes it from the client cache, and
    `viewer/feed.ts::feedItems` then drops its entries because their journal is no longer
    cached. One clause, and the journal is gone from every Viewer's app.

    Deliberately NOT extended to `journals/visibility.py::visible_entry_filter`,
    `sync/service.py::pull` or `export/scope.py`. That predicate is the single place entry
    visibility is decided (pinned by `tests/test_visibility_property.py`), and export must always
    work — a family walking away with their archive is a v1 invariant. A deep-linked entry in a
    retired journal therefore still reads, which is the honest answer: the memories are still
    there, the journal has simply stopped being one of this family's live journals.
    """
    has_grant = (
        sa.select(Grant.journal_id)
        .where(Grant.journal_id == Journal.id, Grant.person_id == person_id)
        .exists()
    )
    journals = session.execute(
        sa.select(Journal)
        .where(
            sa.or_(Journal.journaler_person_id == person_id, has_grant),
            Journal.retired_at.is_(None),
        )
        .order_by(Journal.created_at)
    ).scalars()
    return list(journals)
```

**3b — `list_journal_readers`** (line ~146). Add `Person.removed_at.is_(None)` to the `where`,
and extend the docstring:

```
    Removed people are left out too. This list is the elder's own share picker
    (`EntryEditor`'s visibility control) — offering a name the Steward removed would invite the
    Journaler to share a memory with somebody who can never open it, and the elder has no way
    to know that.
```

### Step 4 — The two background sweeps

**Model:** sonnet — one clause each, both with a named test.

**4a — `c:/Users/localuser/dev/evertold/backend/src/evertold/jobs/cadence.py`**, the `journals` query
at line ~64:

```python
    journals = list(
        session.execute(
            sa.select(Journal).where(
                Journal.cadence != Cadence.off,
                # `remove_person` already forces `cadence = off` when it retires a journal, so
                # this is belt-and-braces — but a tick that offered a question at a journal
                # whose writer was removed would queue a prompt nobody can answer and, with an
                # address still on file, mail about it.
                Journal.retired_at.is_(None),
            )
        ).scalars()
    )
```

**4b — `c:/Users/localuser/dev/evertold/backend/src/evertold/jobs/digest.py`**, the `candidates`
query at line ~55. Add `Person.removed_at.is_(None)` to the first `.where(...)` and extend the
comment above it:

```python
    # Also skips a person with no `Grant` rows — they can read nobody's journal, so `assemble`
    # would return empty anyway and this query saves the work. And skips a removed person:
    # `mail/prefs.py::may_send` would refuse the send regardless, but removal keeps their grants
    # (that is what makes Restore an undo), so without this clause every weekly sweep would
    # assemble a digest for them and enqueue a job that only dies at the worker.
    candidates = list(
        session.execute(
            sa.select(Person)
            .where(
                Person.email.is_not(None),
                Person.notify_digest.is_(True),
                Person.removed_at.is_(None),
            )
            .where(sa.exists().where(Grant.person_id == Person.id))
        ).scalars()
    )
```

### Step 5 — The import matcher

**Model:** sonnet — one clause plus a docstring that currently asserts the opposite of the truth.

In `c:/Users/localuser/dev/evertold/backend/src/evertold/importer/people.py::match_people` (line
~70), change the `local_people` query to
`sa.select(Person).where(Person.removed_at.is_(None))` and replace the now-false docstring
sentence. The docstring currently reads:

```
    Name matching case-folds and strips (`"  ruth "` matches `"Ruth"`), and counts every
    local person — there is no soft-delete on `person`, so every row is a live candidate.
```

Replace that sentence with:

```
    Name matching case-folds and strips (`"  ruth "` matches `"Ruth"`), and counts every local
    person who has not been **removed** (`person.removed_at`, FUTURE-IDEAS item 9). A removed
    person is not a match candidate: an import that silently re-attached an archive's records to
    somebody the Steward took out of the family would resurrect them by the back door, and the
    Steward reviewing the import plan has no way to see that is what a "matched" row means.
    An archive person whose only local twin is removed therefore reads as new.
```

### Step 6 — Tests

**Model:** haiku — every case below is a two-line arrange plus one assert against a function
signature this plan states verbatim, all in one new file, and `ruff` plus the assertions
themselves catch any mistake. Batch with nothing else.

Create `c:/Users/localuser/dev/evertold/backend/tests/test_remove_person_reads.py`. Use the
`db_session` fixture for service tests and `client` for the two route tests. Import
`from evertold.people import service as people_service`,
`from evertold.journals import service as journals_service`,
`from evertold.jobs.digest import run_digest_tick` (`jobs/digest.py:23`) and
`from evertold.jobs.cadence import run_cadence_tick` (`jobs/cadence.py:36`); both take
`(session, *, now=None)`. Builders come from `tests.factories`.
Cover exactly the table below, one test per row, no extras.

## Tests

All in `backend/tests/test_remove_person_reads.py` unless noted. Every setup below calls
`people_service.remove_person(db_session, person_id=..., actor_person_id=<a second steward>)`
to reach the removed state, never a bare column write — the point is that the real removal path
produces these results.

| Test name | Setup | Expected result |
|---|---|---|
| `test_list_people_excludes_removed_by_default` | 3 people, 1 removed | `list_people` returns 2; `list_people(include_removed=True)` returns 3, still oldest-first |
| `test_help_contact_skips_a_removed_steward` | two stewards, the older one removed | `help_contact` returns the younger steward's name and phone |
| `test_help_contact_falls_back_with_no_live_steward` | one steward, `removed_at` written directly (removal would refuse the last one) | returns `(NO_STEWARD_NAME, None)` |
| `test_audience_member_ids_excludes_removed` | audience with 2 members, 1 removed | returns only the live member's id |
| `test_set_audience_members_preserves_a_removed_members_row` | audience with a live member A and a removed member B; call `set_audience_members` with `[A.id]` (what the UI would send) | B's `AudienceMember` row still exists; A's still exists |
| `test_set_audience_members_still_removes_a_live_member` | audience with live A and live C | calling with `[A.id]` deletes C's row — the normal behaviour is unchanged |
| `test_restore_after_a_group_edit_gives_the_group_back` | removed B in a group, then a `set_audience_members` save, then `restore_person(B)` | `audience_member_ids` includes B again |
| `test_list_journals_excludes_a_retired_journal` | viewer granted on two journals, one journaler removed | `list_journals` for the viewer returns 1 journal |
| `test_list_journals_still_returns_live_journals_for_the_writer` | live journaler | their own journal is returned (regression guard on the new `where`) |
| `test_list_journal_readers_excludes_removed` | journal with 2 viewer grants, 1 removed | returns 1 person |
| `test_cadence_tick_skips_a_retired_journal` | journal with `cadence = Cadence.weekly` whose writer is then removed, plus a live journal also due | `run_cadence_tick` offers a prompt on the live journal only; the retired journal has no offered prompt |
| `test_digest_tick_skips_a_removed_recipient` | removed person with an email, `notify_digest=True`, a grant and a shared entry in the window | no `EmailJob` of kind digest exists for them after the tick |
| `test_match_people_skips_a_removed_local_person` | archive naming "Ruth"; a local removed "Ruth" and no live one | the candidate for that archive row is classified as new, not matched to the removed Ruth |
| `test_export_still_works_on_a_retired_journal` (route, uses `client`) | journaler with 2 entries, removed by a second steward; the steward `GET /api/admin/journals/{id}/export` | 200, and the zip's `entries.json` contains both entries — the export invariant survives retirement |
| `test_retired_journal_entry_still_reads_for_a_viewer` (route, uses `client`) | viewer granted on a journal whose writer is removed | `GET /api/entries/{entry_id}` is 200 — retirement is a listing state, not an access gate; this test is the pin on that decision |
| `test_visibility_property` (existing, `tests/test_visibility_property.py`) | no change | must still pass — proof `visible_entry_filter` was not touched |

## Verification

```
cd c:/Users/localuser/dev/evertold/backend && uv run pytest tests/test_remove_person_reads.py tests/test_remove_person.py -x -q
cd c:/Users/localuser/dev/evertold/backend && uv run pytest tests/test_visibility_property.py tests/test_visibility.py tests/test_import_people.py tests/test_cadence_tick.py tests/test_digest_tick.py tests/test_help_contact.py tests/test_export_api.py -x -q
cd c:/Users/localuser/dev/evertold/backend && uv run pytest -x -q -n auto
cd c:/Users/localuser/dev/evertold/backend && uv run ruff check src tests alembic && uv run ruff format --check src tests alembic
```
