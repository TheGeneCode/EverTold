## Notes for future plans (from phase 5)

- `key_of(member, record)` in `evertold.importer.reader` covers all nine `DATA_MEMBERS`, not
  just the seven with a plain `id`: `data/grants.json` and `data/audience_members.json` return
  a composite key (`journal_id:person_id` / `audience_id:person_id`) via
  `_COMPOSITE_KEYS`. Use `key_of` rather than reaching for `record["id"]` directly when
  matching archive records against local rows — those two members don't have one.
- `Archive.instance_id` / `Archive.journal_id` are already validated non-empty strings by the
  time phase 5 hands back an `Archive` — no need to re-check them before the rev-vs-updated_at
  branch this phase's Approach section describes.
- `read_archive` never writes to disk and raises only `ArchiveError` (mapped to 400 in
  `main.py`). Phase 6 code that calls it can treat any failure there as "reject the upload",
  with no cleanup step needed on the caller's side.

# Plan: Export & Import — Phase 6: Import plan (dry run)

## Phase Context

Phase 6 of 8. Phase 5 turns uploaded bytes into a validated in-memory `Archive`.
This phase answers the question a Steward asks before they commit: *what would this do?* It
classifies every record as new / updated / identical / conflict, and matches the archive's
people against local ones by display name so access can be re-granted deliberately.
**Nothing in this phase writes to the database.**
Run this after `export-import-phase-05.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `plans/10 - export-import/strategy-export-import.md` for the conflict rule and the
unknown-people decision.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Validated archive | `evertold.importer.reader` — `Archive`, `ArchiveError`, `key_of` |
| Member order = insert order | `evertold.export.manifest` — `DATA_MEMBERS` |
| Canonical records (for the identity comparison) | `evertold.export.canonical` — the nine `*_record` functions and `CONTENT_EXCLUDED` |
| This instance's identity | `evertold.instance` — `get_instance_id()` |
| Sync's conflict vocabulary | `backend/src/evertold/sync/service.py:588-604` — how a conflict is decided and what it produces |
| Models | `backend/src/evertold/models/` — all nine |
| Test fixtures | `backend/tests/conftest.py` — `db_session`; `backend/tests/factories.py` |

## Approach

The plan is computed by re-serialising each *local* row through the very same `*_record`
function the export used, then comparing that dict with the archive's. Reusing the writer's
serializer is what makes "identical" mean identical: a hand-written comparison would need its
own field list, and the day someone adds a column the two lists disagree and a real change
reports as identical.

The conflict rule has to cope with the fact that `rev` is an instance-local counter. When the
archive's `instance_id` matches this instance's, revs are directly comparable and are used.
When it does not — a restore onto a different install, which is the main disaster-recovery
case — revs are meaningless across the boundary and `updated_at` decides instead. That is
exactly the brief's "conflicts by rev/timestamp", made explicit rather than left to whichever
field happened to be handy.

People are matched by display name because that is the only stable human-meaningful identifier
in the archive; a matching *id* is a stronger signal and is checked first. Nothing about people
is decided here — the plan reports candidates and phase 7 applies the Steward's answer.

## Implementation Steps

### Step 1 — `backend/src/evertold/importer/people.py`
**Model:** opus — this decides who could be handed reading access to a family's memories.

New file.

```python
"""Matching an archive's people to this instance's, so access is re-granted deliberately.

An archive carries display names and ids, never credentials. Matching an id is proof of the
same person (ids are UUIDv7 and instance-independent); matching a name is a *suggestion* a
Steward confirms, because two families both have a Ruth.
"""

from dataclasses import dataclass
from enum import StrEnum


class PersonMatch(StrEnum):
    by_id = "by_id"          # the same id already exists locally — certainly the same person
    by_name = "by_name"      # exactly one local person has this display name (case-folded)
    ambiguous = "ambiguous"  # two or more local people share the name
    none = "none"            # nobody plausible


class PersonAction(StrEnum):
    map = "map"        # use an existing local person; the archive id is rewritten to theirs
    create = "create"  # insert an unclaimed person with the archive's id and display name
    skip = "skip"      # drop this person; their memberships, shares and grants drop with them


@dataclass(frozen=True)
class PersonCandidate:
    archive_person_id: str
    display_name: str
    match: PersonMatch
    local_person_id: str | None
    is_journaler: bool          # the journal's writer — cannot be skipped
    has_grant_in_archive: bool  # holds reading access in the archive
    suggested_action: PersonAction


@dataclass(frozen=True)
class PersonDecision:
    archive_person_id: str
    action: PersonAction
    local_person_id: str | None = None
    restore_grant: bool = False


def match_people(session: Session, archive: Archive) -> list[PersonCandidate]: ...
def default_decisions(candidates: list[PersonCandidate]) -> list[PersonDecision]: ...
def resolve_id_map(candidates, decisions) -> tuple[dict[str, str], set[str], set[str]]: ...
    # -> (archive_id -> local_id for mapped+created, skipped archive ids, grant-restore archive ids)
```

Rules:
- Name matching case-folds and strips (`"  ruth "` matches `"Ruth"`), and only counts
  **non-skipped** local people; there is no soft-delete on `person`, so every row counts.
- `suggested_action`: `by_id` → `map`; `by_name` → `map`; `ambiguous` / `none` → `create`.
- `default_decisions` sets `restore_grant=False` for everyone **except** a `by_id` match who
  already holds an identical grant locally — re-affirming access somebody already has is not a
  new decision. The journaler is always `map`-or-`create`, never `skip`.
- `resolve_id_map` raises `ImportPlanError` when a decision names a `local_person_id` that does
  not exist, when it skips the journaler, or when two archive people map onto the same local
  person (which would silently merge two family members).

### Step 2 — `backend/src/evertold/importer/plan.py` — classification
**Model:** opus — the conflict rule is a safety invariant.

New file.

```python
"""What an import would do, computed without doing any of it."""

from dataclasses import dataclass, field
from enum import StrEnum


class Disposition(StrEnum):
    new = "new"
    updated = "updated"     # the archive is newer; it wins
    identical = "identical"
    conflict = "conflict"   # the local row is newer or equally-old-but-different; it is kept
                            # and the archive's version is stored beside it


@dataclass(frozen=True)
class RecordPlan:
    collection: str          # a DATA_MEMBERS basename: "entries", "prompts", …
    key: str
    disposition: Disposition
    reason: str              # one plain sentence, shown in the diff


@dataclass(frozen=True)
class ImportPlan:
    archive_instance_id: str
    local_instance_id: str
    same_lineage: bool
    journal_id: str
    journal_title: str
    journaler_display_name: str
    records: list[RecordPlan]
    people: list[PersonCandidate]
    max_archive_rev: int

    def counts(self) -> dict[str, dict[str, int]]: ...
        # {"entries": {"new": 3, "updated": 0, "identical": 12, "conflict": 1}, …}
    def totals(self) -> dict[str, int]: ...
```

```python
def build_plan(session: Session, archive: Archive) -> ImportPlan: ...
```

For each of the nine collections, in `DATA_MEMBERS` order:

1. Load the local row by the archive record's key (`session.get(Model, id)`, or a two-column
   `select` for `grant` and `audience_member`).
2. Absent → `Disposition.new`, reason `"Not in this instance yet."`
3. Present → re-serialise it with the matching `*_record` function and compare the two dicts
   with `CONTENT_EXCLUDED` (`rev`, `updated_at`) removed from both:
   - equal → `identical`, `"Already here, unchanged."`
   - not equal → apply the newer-wins test:
     ```python
     if same_lineage:
         archive_is_newer = int(rec["rev"]) > local_rec["rev"]
         local_is_newer   = int(rec["rev"]) < local_rec["rev"]
     else:
         archive_is_newer = rec["updated_at"] > local_rec["updated_at"]   # ISO strings sort correctly
         local_is_newer   = rec["updated_at"] < local_rec["updated_at"]
     ```
     `archive_is_newer` → `updated`, reason names which field decided.
     otherwise (local newer, or tied but different) → `conflict`, reason
     `"This instance has a newer version — the archive's copy will be kept beside it."` /
     `"Both versions changed independently."`

   Collections with no `rev`/`updated_at` at all — `journal`, `people`, `grants`, `audiences`,
   `audience_members`, `entry_shares` — cannot be compared that way. For them: equal →
   `identical`; different → `conflict` for `journal` (its title/cadence are a real divergence a
   Steward should decide about), and `identical`-or-`new` only for the pure join tables (a
   grant row either exists or does not; there is nothing to be newer about). `people` differing
   → `identical` is wrong and `conflict` is noise, so use a dedicated
   `Disposition.identical` when only `created_at` differs and `conflict` otherwise, with the
   reason naming the field. Document this table in the module docstring.

4. `max_archive_rev` = the largest `rev` across entries, prompts and life facts (0 when none),
   for phase 7's counter bump.

Also `class ImportPlanError(Exception)` registered in `main.py`'s `_ERROR_MAP` as
`(ImportPlanError, 400, "We couldn't work out what that import would change.")`.

### Step 3 — Journal-identity guard
**Model:** opus — importing journal A's archive over journal B would be catastrophic and silent.

In `build_plan`, before classifying: if a local `Journal` exists with the archive's journal id,
proceed. If not, and **any** local journal exists whose `journaler_person_id` maps to the
archive's journaler, log a warning and still treat the archive journal as `new` — two journals
for one person is legal. Never rewrite an existing journal's id.

Additionally: if any archive entry's `journal_id` differs from `archive.journal_id`, raise
`ImportPlanError("That archive mixes memories from more than one journal.")`. One archive is
one journal (strategy doc, Deferred).

### Step 4 — `backend/tests/test_import_people.py`
**Model:** sonnet — a well-specified matching matrix with a test backstop.

New file, `db_session` + `factories`.

### Step 5 — `backend/tests/test_import_plan.py`
**Model:** opus — the classification matrix is the safety proof.

New file. Helper: `plan_for(db_session, payload)` = `build_plan(db, read_archive(payload))`.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_match_by_id` | Archive person id already exists locally | `PersonMatch.by_id`, `local_person_id` set, suggested `map` |
| `test_match_by_name` | Local "Ruth", archive person with a different id, same name | `by_name`, suggested `map` |
| `test_match_by_name_is_case_and_space_insensitive` | Local `"Ruth"`, archive `"  ruth "` | `by_name` |
| `test_match_ambiguous` | Two local people named "Ruth" | `ambiguous`, `local_person_id is None`, suggested `create` |
| `test_match_none` | No local match | `none`, suggested `create` |
| `test_journaler_is_flagged` | Archive's journal writer | `is_journaler is True` |
| `test_default_decisions_withhold_grants` | Archive person with a grant, matched by name | `restore_grant is False` |
| `test_default_decisions_keep_an_existing_grant` | `by_id` match who already holds the identical grant locally | `restore_grant is True` |
| `test_resolve_id_map_rejects_skipping_the_journaler` | Decision `skip` on the journaler | `ImportPlanError` |
| `test_resolve_id_map_rejects_a_double_map` | Two archive people mapped to one local person | `ImportPlanError` |
| `test_resolve_id_map_rejects_an_unknown_local_person` | `map` with a made-up `local_person_id` | `ImportPlanError` |
| `test_fresh_instance_is_all_new` | Export a journal, wipe to a fresh data dir, plan | Every record `new`; `same_lineage is False`; `totals()["conflict"] == 0` |
| `test_same_instance_reimport_is_all_identical` | Export and immediately plan against the same instance | Every record `identical`; `same_lineage is True`; 0 new, 0 updated, 0 conflicts |
| `test_locally_edited_entry_is_a_conflict` | Export, then edit the entry locally (bumping its rev), then plan | That entry is `conflict`; everything else `identical` |
| `test_archive_newer_is_an_update` | Export, then roll the local row back to an older `rev` and older body | That entry is `updated` |
| `test_tie_with_different_content_is_a_conflict` | Same `rev`, different body (hand-edit the archive record) | `conflict`, reason "Both versions changed independently." |
| `test_cross_instance_uses_timestamps` | Export from instance A into instance B holding the same ids with a *later* `updated_at` but a *lower* `rev` | `conflict` (timestamp wins over rev, because lineage differs) |
| `test_counts_group_by_collection` | Mixed fixture | `counts()["entries"]` sums to the number of archive entries |
| `test_max_archive_rev` | Entries with revs 4, 9; prompt rev 11 | `max_archive_rev == 11` |
| `test_multi_journal_archive_is_rejected` | Hand-edit an archive so one entry names another journal | `ImportPlanError` mentioning more than one journal |
| `test_plan_writes_nothing` | Plan a fresh-instance archive, then count rows in every table | Unchanged; also assert `session.dirty` and `session.new` are empty |

## Verification

```
cd backend && uv run pytest tests/test_import_people.py tests/test_import_plan.py -x -q
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
cd backend && uv run pytest -x -q
```
