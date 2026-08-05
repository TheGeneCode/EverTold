## Notes for future plans (from phase 6)

- `ImportPlanError` is defined in `evertold.importer.people`, not `evertold.importer.plan`,
  to avoid a circular import (`plan.py` imports `match_people`/`PersonCandidate` from
  `people.py`). It's re-exported from `plan.py`'s `__all__`, so
  `from evertold.importer.plan import ImportPlanError` still works — import from either module.
- `PersonCandidate` carries one field beyond the phase-6 plan's literal listing:
  `already_has_local_grant: bool = False`. It exists because `default_decisions(candidates)`
  takes no `session` but its `restore_grant` rule needs a DB grant comparison; `match_people`
  (which has the session) computes it once per candidate instead. Appended last with a
  default, so existing positional/keyword construction is unaffected.
- `resolve_id_map`'s "unknown local person" check validates a `map` decision's
  `local_person_id` against the set of ids `match_people` actually surfaced as candidates —
  **not** a fresh query against every local `Person`. A Steward manually mapping onto a local
  person `match_people` never suggested (two families, unrelated names) is currently rejected
  as unknown. If phase 7's UI wants free-form manual mapping beyond the suggested matches,
  either widen this check (pass `session` and validate against `Person` directly) or treat it
  as an intentional v1 constraint — decide explicitly rather than assuming apply-time code can
  paper over it.
- `grants`, `audiences`, `audience_members`, `entry_shares` never produce
  `Disposition.conflict` in the phase-6 plan — a local row's mere existence is `identical`,
  even if e.g. a `Grant.role` or an `Audience.name` differs from the archive's copy. If apply
  needs to *know* about such a divergence (not just presence), that comparison doesn't exist
  yet and would need adding to `plan.py`'s `_classify_join`.
- `_guard_journal_identity` (in `plan.py`) only logs when a new archive journal's writer
  already has a different local journal — it never blocks the import. Apply should not assume
  this case was rejected upstream; if two-journals-per-person needs special handling at apply
  time, check `journaler_person_id` collisions again there.

# Plan: Export & Import — Phase 7: Import apply + API + round-trip proof

## Phase Context

Phase 7 of 8. Phase 6 computes what an import *would* do without touching the database.
This phase does it: id-preserving, rev-preserving, in one transaction, with conflict copies for
anything the archive would otherwise have overwritten — then puts both halves behind
Steward-only HTTP and proves the round-trip property the whole feature exists for.
Run this after `export-import-phase-06.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `plans/10 - export-import/strategy-export-import.md` for the Core-write decision and why
revs are preserved rather than renumbered.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The plan | `evertold.importer.plan` — `ImportPlan`, `RecordPlan`, `Disposition`, `build_plan` |
| People decisions | `evertold.importer.people` — `PersonDecision`, `PersonAction`, `resolve_id_map` |
| Validated archive | `evertold.importer.reader` — `read_archive`, `ArchiveError` |
| **The conflict-copy function** | `backend/src/evertold/journals/service.py:447` — `create_conflict_copy(session, entry, fields=...)`, used unchanged |
| The stamper being bypassed | `backend/src/evertold/sync/revision.py` — `stamp_sync_columns` only sees `session.new` / `session.dirty`, so Core statements skip it |
| Rev counter | `backend/src/evertold/models/base.py` — `RevCounter` (singleton, `id == 1`) |
| FTS integrity check | `backend/src/evertold/search/maintenance.py` — `check_integrity`, `rebuild_index` |
| Steward guard | `backend/src/evertold/auth/deps.py` — `get_current_steward` as a router-level dependency |
| Schema style | `backend/src/evertold/api/schemas.py` — `BaseModel` + `ConfigDict(from_attributes=True)`, `from_*` classmethods |
| Router registration | `backend/src/evertold/api/__init__.py` |
| Test fixtures | `backend/tests/conftest.py` — `client`, `app_db`, `db_session`; `backend/tests/factories.py` — `steward_client` |

## Approach

Apply writes through SQLAlchemy **Core** `insert()` / `update()`, never the ORM. That is
deliberate and it is the phase's central decision: the `before_flush` listener stamps a fresh
`rev` on every ORM write, which would renumber an entire restored journal, invalidate every
client's sync cursor, and make a re-export impossible to compare. Core statements never enter
`session.new` or `session.dirty`, so the listener does not see them — and SQL triggers still
fire, so `entry_fts` stays correct without a rebuild. After inserting, the importer raises
`rev_counter` to at least the highest imported rev so a future local write cannot reuse one.

Everything happens inside one transaction and the plan is recomputed from the same bytes rather
than trusted from the client, which is what makes "dry-run vs apply parity" a fact instead of a
promise. A conflict never modifies the local row: it calls the existing `create_conflict_copy`,
which produces a private draft only the Journaler can reach.

## Implementation Steps

### Step 1 — `backend/src/evertold/importer/apply.py` — the writer
**Model:** opus — bypassing the rev stamper, FK ordering under `PRAGMA foreign_keys=ON`, and transaction atomicity are all silent-failure surfaces.

New file.

```python
"""Applying an import: id-preserving, rev-preserving, all-or-nothing.

Writes go through SQLAlchemy **Core**, not the ORM, and that is the whole design. The
`before_flush` listener in `sync/revision.py` stamps a fresh `rev` on every ORM write; letting
it run here would renumber a restored journal, invalidate every client's sync cursor, and make
a re-export incomparable to the archive it came from. Core statements never enter
`session.new`/`session.dirty`, so the listener does not see them — while SQL triggers still
fire, which is what keeps `entry_fts` correct without a rebuild.

Because the stamper is bypassed, this module is responsible for the columns it would have set:
`rev`, `created_at` and `updated_at` all come from the archive, verbatim.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ImportResult:
    applied: dict[str, dict[str, int]]   # same shape as ImportPlan.counts()
    conflict_copy_ids: list[str]
    created_person_ids: list[str]
    restored_grant_person_ids: list[str]
    skipped_person_ids: list[str]
    rev_counter_after: int


def apply_plan(
    session: Session,
    archive: Archive,
    plan: ImportPlan,
    decisions: list[PersonDecision],
) -> ImportResult: ...
```

Order of operations inside one `session.begin_nested()` / commit:

1. `id_map, skipped, grant_restores = resolve_id_map(plan.people, decisions)`.
2. **People** — `create` actions insert `person` rows with the archive's id and
   `display_name`, `is_steward=False`, `email=None`, `password_hash=None`,
   `created_at` from the archive. Never `is_steward=True`: an archive must not be able to
   manufacture an administrator. `map` actions insert nothing.
3. **Journal** — `new` → insert with the archive's id, `journaler_person_id` remapped through
   `id_map`. `conflict` → leave the local journal untouched and record it (a journal's title
   and cadence are not memories; the Steward can change them on screen).
4. **Audiences**, **audience members**, **grants** — inserted for `new` records only, with
   person ids remapped and rows referencing a skipped person dropped. Grants are inserted
   **only** for people in `grant_restores`; every other grant in the archive is reported as
   withheld, not silently dropped.
5. **Life facts**, **entries**, **prompts**, **entry shares** — in `DATA_MEMBERS` order (FK-safe
   under `PRAGMA foreign_keys=ON`), each record dispatched on its `Disposition`:
   - `new` → `session.execute(sa.insert(Model), [row])` with all columns from the archive,
     including `rev`, `created_at`, `updated_at`, `deleted_at`.
   - `updated` → `sa.update(Model).where(Model.id == key).values(**row)`.
   - `identical` → nothing.
   - `conflict` → **entries only**: `create_conflict_copy(session, local_entry, fields=archive_fields)`.
     For prompts and facts a conflict is reported and skipped — a prompt is a question, not a
     memory, and duplicating one would put a stray question in an elder's pile.
6. **Dangling-reference scrub**, applied to every row before it is written:
   - `prompt.reservoir_prompt_id` → `None` when no local `reservoir_prompt` has that id (the
     reservoir is global product content, not archive content, and the FK would otherwise fail).
   - Any `*_person_id` naming a skipped person → `None` where nullable
     (`prompt.author_person_id`, `life_fact.suggested_by_person_id`), and the row is dropped
     where not (`entry_share.person_id`, `audience_member.person_id`, `grant.person_id`).
   - `entry_share` rows whose `audience_id` was not imported are dropped.
   Every drop is counted and reported; a silent drop is the thing this module must not do.
7. `session.execute(text("UPDATE rev_counter SET value = MAX(value, :v) WHERE id = 1"), {"v": plan.max_archive_rev})`.
8. `session.commit()`. Any exception → the surrounding `with session.begin():` rolls the whole
   thing back, so a failed import leaves the instance exactly as it was.

Add `class ImportApplyError(Exception)` and register `(ImportApplyError, 409, "We couldn't finish that import.")` in `main.py`'s `_ERROR_MAP`.

### Step 2 — `backend/src/evertold/api/schemas.py` — import schemas
**Model:** sonnet — mechanical Pydantic models following the file's existing `*Out` conventions.

Append:

```python
class ImportPersonOut(BaseModel):        # from PersonCandidate
    archive_person_id: str
    display_name: str
    match: str
    local_person_id: str | None
    is_journaler: bool
    has_grant_in_archive: bool
    suggested_action: str
    suggested_restore_grant: bool

class ImportCountsOut(BaseModel):
    new: int
    updated: int
    identical: int
    conflict: int

class ImportPlanOut(BaseModel):
    format_version: int
    archive_instance_id: str
    local_instance_id: str
    same_lineage: bool
    journal_id: str
    journal_title: str
    journaler_display_name: str
    generated_at: datetime
    totals: ImportCountsOut
    by_collection: dict[str, ImportCountsOut]
    conflicts: list[ImportConflictOut]     # collection, key, title, reason — capped at 50
    people: list[ImportPersonOut]

    @classmethod
    def from_plan(cls, plan: ImportPlan, archive: Archive) -> Self: ...

class ImportDecisionIn(BaseModel):
    archive_person_id: str
    action: Literal["map", "create", "skip"]
    local_person_id: str | None = None
    restore_grant: bool = False

class ImportResultOut(BaseModel):
    applied: dict[str, ImportCountsOut]
    totals: ImportCountsOut
    conflict_copy_ids: list[str]
    created_person_ids: list[str]
    restored_grant_person_ids: list[str]
    skipped_person_ids: list[str]
    dropped_references: int

    @classmethod
    def from_result(cls, result: ImportResult) -> Self: ...
```

### Step 3 — `backend/src/evertold/api/imports.py`
**Model:** opus — a Steward-only upload endpoint; the guard and the size cap are the boundary.

New file.

```python
"""Import: Steward-only, always dry-run-then-apply.

The archive is uploaded twice — once to preview, once to apply — deliberately. Nothing is
staged on the server, so there is no expiring row and no orphaned upload; and because apply
re-reads and re-plans the same bytes, "the diff you saw is the diff that ran" is a property of
the code rather than a promise about it.
"""

router = APIRouter(prefix="/admin/import", dependencies=[Depends(get_current_steward)])


@router.post("/preview")
async def preview_import(file: Annotated[UploadFile, File()], db: DbDep) -> ImportPlanOut: ...


@router.post("/apply")
async def apply_import(
    file: Annotated[UploadFile, File()],
    decisions: Annotated[str, Form()],      # JSON array of ImportDecisionIn
    db: DbDep,
) -> ImportResultOut: ...
```

- Read the upload with `await file.read(MAX_ARCHIVE_BYTES + 1)`; over the limit →
  `ArchiveError` (400). Never `await file.read()` unbounded.
- `decisions` arrives as a form field holding JSON, not a JSON body, because the request is
  multipart. Parse with `pydantic.TypeAdapter(list[ImportDecisionIn]).validate_json(...)`;
  a parse failure → 400 with `"We couldn't read the choices you made."`
- The router-level `Depends(get_current_steward)` is the only guard, matching how
  `admin.py:58` declares its router.

Register in `api/__init__.py` after `admin_router`.

### Step 4 — Add `python-multipart` to `backend/pyproject.toml`
**Model:** haiku — a one-line dependency addition plus `uv sync`.

FastAPI raises at import time on a route declaring `UploadFile` without it. Add
`"python-multipart>=0.0.20"` to `[project].dependencies`, run `cd backend && uv sync`, and
commit the updated `uv.lock`.

### Step 5 — `backend/tests/test_import_apply.py`
**Model:** opus — rev preservation, FTS survival and atomicity all fail silently if wrong.

New file, `db_session` + `factories`.

### Step 6 — `backend/tests/test_import_roundtrip.py`
**Model:** opus — the property the whole feature exists to guarantee.

New file. Two helpers:

```python
def members_of(payload: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(payload)) as zf:
        return {name: zf.read(name) for name in zf.namelist()}

def content_members(payload: bytes) -> dict[str, bytes]:
    """Everything but `manifest.json`. The manifest legitimately differs across instances —
    it carries the *provenance* (which install, which Steward, when), and provenance that
    survived a move to a different machine would be a lie."""
    return {k: v for k, v in members_of(payload).items() if k != "manifest.json"}
```

### Step 7 — `backend/tests/test_import_api.py`
**Model:** sonnet — route-level assertions modelled on `test_admin_api.py`.

New file, `client` + `app_db` + `steward_client`. Posts with
`files={"file": ("archive.zip", payload, "application/zip")}`.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_apply_into_a_fresh_instance` | Export a journal with 3 entries, 2 prompts, 1 fact; fresh data dir; apply | Row counts match; every entry id identical to the archive's |
| `test_apply_preserves_revs` | Same | Each imported row's `rev` equals the archive's, not a fresh one |
| `test_apply_raises_the_rev_counter` | Archive max rev 11, fresh instance (counter 0) | `rev_counter.value >= 11`; a subsequent ORM write gets a rev above 11 |
| `test_apply_does_not_lower_the_rev_counter` | Local counter at 500, archive max rev 11 | Counter stays 500 |
| `test_apply_keeps_fts_in_step` | Import, then `check_integrity(session)` | Reports consistent; searching an imported body finds it |
| `test_reimport_is_idempotent` | Apply the same archive twice | Second apply reports all `identical`; row counts unchanged; no new revs burned |
| `test_conflict_creates_a_copy_and_spares_the_original` | Export, edit the entry locally, apply | Local body unchanged; a new entry exists with `conflict_of_entry_id` = the original, `status=draft`, `visibility=private`; its id is in `conflict_copy_ids` |
| `test_prompt_conflict_is_reported_not_duplicated` | Same shape, on a prompt | Counted as `conflict`; no second prompt row |
| `test_apply_is_atomic` | Monkeypatch the `entry_shares` insert to raise | Nothing at all was written — person, journal, entries all absent |
| `test_apply_never_creates_a_steward` | Hand-edit `data/people.json` so a person has `"is_steward": true` | The created person has `is_steward is False` |
| `test_apply_creates_unclaimed_people` | Fresh instance | Created people have `password_hash is None`, `email is None`, and no `device_session` rows |
| `test_apply_withholds_grants_by_default` | Default decisions | No `grant` rows created; the withheld ones are reported |
| `test_apply_restores_a_ticked_grant` | `restore_grant=True` for one viewer | Exactly that grant exists |
| `test_apply_maps_a_person_by_decision` | Local "Ruth" exists; decision maps the archive Ruth onto them | No new person; the archive's audience membership names the *local* id |
| `test_apply_drops_a_skipped_persons_shares` | Decision `skip` on a share target | The `entry_share` row is absent and counted in `dropped_references` |
| `test_apply_nulls_a_missing_reservoir_prompt` | Archive prompt cites a `reservoir_prompt_id` absent locally | Row inserts with `reservoir_prompt_id is None`; no FK error |
| `test_roundtrip_content_is_byte_identical` | Steward whole-journal export → fresh instance → import → export again | `content_members(first) == content_members(second)` for all ten members |
| `test_roundtrip_manifest_counts_match` | Same | `counts` and `scope` blocks equal; `generated_at`, `instance_id`, `generated_by` may differ |
| `test_same_instance_roundtrip_matches_the_manifest_too` | Export → import into the *same* instance → export | Every member equal except `manifest.json`'s `generated_at` |
| `test_dry_run_and_apply_agree` | Any archive | `plan.counts()` equals `result.applied` field for field |
| `test_preview_requires_the_steward` | Signed-in non-Steward | 403 with the "Only the family's helper can do that." copy |
| `test_apply_requires_the_steward` | Same | 403; nothing written |
| `test_preview_writes_nothing` | Post a valid archive to `/preview` | Row counts unchanged |
| `test_upload_over_the_cap_is_rejected` | 65 MB body | 400; the body is never fully buffered |
| `test_malformed_decisions_are_rejected` | `decisions="not json"` | 400; nothing written |
| `test_hostile_zip_through_the_api` | The traversal archive from phase 5 | 400 with the reader's message; nothing written |

## Verification

```
cd backend && uv sync
cd backend && uv run pytest tests/test_import_apply.py tests/test_import_roundtrip.py tests/test_import_api.py -x -q
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
cd backend && uv run pytest -x -q
```

Manual smoke: `just dev-api`; export a journal, `rm -rf backend/data`, `just migrate`, restart,
create a Steward, then `curl -F file=@out.zip -b evertold_session=… http://localhost:8000/api/admin/import/preview | jq .totals`.
