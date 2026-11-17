## Phase Context
Phase 3 of 5. Phase 2 changed `importer/apply.py::_apply_attachments` (sniffed mime); this
phase edits other functions in the same file. This phase adds the backend half of BACKLOG #29
(import does not bind records to the archive's journal): a journal-binding guard, consent-gated
audience memberships, and a snapshot of any entry an import overwrites. Phase 4 surfaces the
new plan data in the preview UI.
Strategy index: `plans/security-review-medium-fixes/strategy-security-review-medium-fixes.md`.
Run after `security-review-medium-fixes-phase-02.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes
from its checkpoint.

# Plan: Import — journal binding, membership consent, overwrite snapshot

## Context
`importer/plan.py::_guard_journal_identity` checks only the `journal_id` each *entry* claims;
every other collection, every parent reference, and every local row found by id are unchecked,
so a Viewer-edited archive applied by a Steward can (a) add the Viewer to the journal's wider
audience, or (b) overwrite any entry by id (even another journal's) with a far-future
`updated_at`, replacing body, visibility and `deleted_at` with no copy. After this phase the
plan refuses any record bound to another journal, memberships land only for people whose
"Let them read this journal again" box is ticked, and every content-changing overwrite first
stores the local version as a private draft conflict copy (user decision 2026-11-16).

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Plan builder + journal guard | `backend/src/evertold/importer/plan.py` (`_guard_journal_identity` 369-395, `build_plan` 398-463, `_classify_syncable` 270-297, `ImportPlan` 114-138) |
| Apply | `backend/src/evertold/importer/apply.py` (`ImportResult` 70-91, `_apply_audience_members` 204-233, `_apply_entries` 382-418, `apply_plan` 663-734) |
| Consent set | `backend/src/evertold/importer/people.py::resolve_id_map` → `(id_map, skipped, grant_restores)`; grant_restores holds **archive** person ids |
| Plan error (→ HTTP 400 via `main.py` table) | `from evertold.importer.people import ImportPlanError` |
| Archive shape | `backend/src/evertold/importer/reader.py::Archive` (`journal_id`, `journal`, `entries`, `prompts`, `life_facts`, `audiences`, `audience_members`, `grants`, `attachments`, `entry_shares`, `reactions`) |
| Snapshot copy | `from evertold.journals.service import create_conflict_copy` — `fields={}` copies the local entry as a private draft with `conflict_of_entry_id`; **commits** the session |
| Result schema | `backend/src/evertold/api/schemas/imports.py::ImportResultOut` |
| Test helpers | `backend/tests/test_import_plan.py` (`_export_bytes`, `_edit_member`, `_set_record_fields`, `plan_for`), `backend/tests/test_import_apply.py` |

## Approach
A new module `importer/binding.py` owns one question — "is every archive record, every
reference it carries, and every local row it would overwrite bound to `archive.journal_id`?" —
and raises `ImportPlanError` on the first violation; `build_plan` calls it in place of the
entries-only loop. A reference that exists nowhere (neither archive nor local) is left to
apply's existing dangling-reference handling; only a reference that resolves to *another*
journal is refused. Memberships reuse the grant consent set rather than adding a new decision
field; the plan also records, per archive person, the audiences they would newly join, so
phase 4 can show it and default the box off. The overwrite snapshot is taken only when a
copyable content field (title, body, occurred_*, era_label) differs — a visibility-only change
does not spawn a copy, but the plan reason names it.

## Implementation Steps
**Model profile:** 1 opus · 3 sonnet · 0 haiku

### Step 1 — `importer/binding.py`: the journal-binding guard
**Model:** opus — security boundary; a missed reference path is a silent cross-journal write
New file `c:\Users\localuser\dev\evertold\backend\src\evertold\importer\binding.py`.
Imports: `logging`; `from collections.abc import Iterable`; `import sqlalchemy as sa`;
`from sqlalchemy.orm import Session`; `from evertold.importer.people import ImportPlanError`;
`from evertold.importer.reader import Archive`; `from evertold.models import Attachment,
Audience, Entry, EntryShare, LifeFact, Prompt, Reaction`.

Public API:
```python
_MISMATCH = "That archive contains records that belong to a different journal."

def assert_bound_to_journal(session: Session, archive: Archive) -> None:
    """Refuse an archive any of whose records — directly, through a parent reference, or
    through the local row of the same id it would overwrite — belongs to a journal other
    than `archive.journal_id`. BACKLOG #29. Logs (WARNING) the member, key and the
    offending journal id before raising; the raised message is the fixed `_MISMATCH`."""
```
Rules (J = `archive.journal_id`). Build archive id sets first:
`entry_ids = {e["id"] for e in archive.entries}`, `prompt_ids`, `audience_ids` likewise.

1. **Claimed journal.** `record["journal_id"] == J` for every record in `entries`, `prompts`,
   `life_facts`, `audiences`, `grants`. (`journal` itself is J by definition.)
2. **Same-id local rows.** For each of these collections, query the *local* journal of every
   archive id that exists locally and refuse if any `!= J`:
   - direct: `Entry`, `Prompt`, `LifeFact`, `Audience` — `sa.select(Model.id, Model.journal_id).where(Model.id.in_(chunk))`.
   - via entry: `Attachment`, `Reaction`, `EntryShare` — `sa.select(Model.id, Entry.journal_id).join(Entry, Model.entry_id == Entry.id).where(Model.id.in_(chunk))`.
   (`grants`/`audience_members` are composite-keyed under their parent and covered by rule 3.)
3. **Parent references** — each must be in the archive's own set, or a local row whose journal
   is J, or absent locally altogether:
   - entry refs: `attachments[].entry_id`, `reactions[].entry_id`, `entry_shares[].entry_id`,
     `entries[].conflict_of_entry_id`, `prompts[].about_entry_id` (skip `None`).
   - prompt refs: `entries[].answered_prompt_id`, `prompts[].parent_prompt_id`.
   - audience refs: `audience_members[].audience_id`, `entry_shares[].audience_id`,
     `archive.journal["default_audience_id"]`.
   For refs not in the archive set, query local `Entry`/`Prompt`/`Audience` `(id, journal_id)`
   and refuse any whose journal `!= J`.
Private helpers: `_chunks(ids: Iterable[str], size: int = 500) -> Iterator[list[str]]` (SQLite
variable limit) and `_foreign(session, stmt_factory, ids, journal_id) -> tuple[str, str] | None`
returning the first `(id, journal_id)` that is foreign. Keep each rule a small function
(`_check_claimed`, `_check_local_rows`, `_check_references`) called in that order; the file
should land well under 200 lines.

Wire-in, `c:\Users\localuser\dev\evertold\backend\src\evertold\importer\plan.py`:
- `from evertold.importer.binding import assert_bound_to_journal`.
- In `_guard_journal_identity`, delete the `for entry in archive.entries` loop and call
  `assert_bound_to_journal(session, archive)` first; update its docstring ("Refuse an archive
  bound to any other journal — see `importer/binding.py`; warn …").
- Module docstring: one bullet under the rules — every record is bound to the archive's
  journal before classification.

### Step 2 — Plan records new memberships and names visibility-changing updates
**Model:** sonnet — additive fields on a frozen dataclass, test-backed
`c:\Users\localuser\dev\evertold\backend\src\evertold\importer\plan.py`:
- `ImportPlan` gains `new_memberships: dict[str, list[str]]` — archive person id → sorted
  audience display names the person would newly join. Add with a default via
  `field(default_factory=dict)` (import `field` from dataclasses) placed last so existing
  constructions keep working.
- In `build_plan`, after the records loop: for each `archive.audience_members` record whose
  `RecordPlan` disposition is `new`, look the name up in `{a["id"]: a["name"] for a in
  archive.audiences}`, else `session.get(Audience, audience_id).name`, else skip; collect into
  `new_memberships[record["person_id"]]`.
- `_classify_syncable` stays generic; in `build_plan`, when `member == "data/entries.json"`
  and the disposition is `updated`, and the localised archive record differs from the local
  record in `visibility`, `status` or `deleted_at`, replace the reason with
  `"The archive's {field} is newer than this instance's; it will replace it and change who can read it."`
  (compute `{field}` the same way `_classify_syncable` does — refactor that into a tiny
  `_newer_field(same_lineage) -> str` helper rather than duplicating the conditional).

### Step 3 — Apply: consent-gated memberships and overwrite snapshot
**Model:** sonnet — two localised edits following named patterns
`c:\Users\localuser\dev\evertold\backend\src\evertold\importer\apply.py`:
- `_apply_audience_members(session, archive, records_by_key, id_map, grant_restores: set[str]) -> tuple[int, int]`
  returns `(dropped, withheld)`. Before the remap: `if record["person_id"] not in grant_restores:`
  `withheld += 1`, log INFO `"Import: withheld audience membership %s (not selected for restore)"`,
  `continue` — the same treatment `_apply_grants` gives an unticked grant. Docstring: a
  membership is reading access, so it needs the same per-person consent as a grant (BACKLOG #29).
- `_apply_entries` gains a second return list: `-> tuple[list[str], list[str]]`
  `(conflict_copy_ids, preserved_copy_ids)`. In the `Disposition.updated` branch, after the
  existence check and **before** the `sa.update`:
  ```python
  _SNAPSHOT_FIELDS = ("title", "body", "occurred_precision", "occurred_start", "occurred_end", "era_label")
  local_entry = session.get(Entry, key)  # already fetched by the existence check — reuse it
  if any(getattr(local_entry, f) != row[f] for f in _SNAPSHOT_FIELDS):
      preserved_copy_ids.append(create_conflict_copy(session, local_entry, fields={}).id)
  ```
  (`row` is `_entry_row(record)`, whose dates are already parsed; compare like-for-like —
  check `_entry_row` and the `Entry` column types for `occurred_precision` (enum vs str) and
  normalise with `.value` if needed.) Comment: "memories are sacred" — the version an import
  replaces is kept beside it as a private draft, exactly like a sync conflict copy; this
  commits mid-apply, the same accepted trade-off the module docstring documents for conflicts.
- `ImportResult` gains `preserved_copy_ids: list[str]` and `withheld_memberships: int`
  (document each). `apply_plan` passes `grant_restores` into `_apply_audience_members`,
  unpacks both new returns, and fills the fields; include both in the summary log line.
- Module docstring: the "one deliberate exception" paragraph now covers snapshot copies too.
`c:\Users\localuser\dev\evertold\backend\src\evertold\api\schemas\imports.py::ImportResultOut`:
add `preserved_copy_ids: list[str]` and `withheld_memberships: int`, mapped in `from_result`.
Update `c:\Users\localuser\dev\evertold\frontend\src\lib\api\imports.ts`'s result type with the
two fields (types only — UI is phase 4) so `npm run check` stays green.

### Step 4 — Docs
**Model:** sonnet — prose
- `c:\Users\localuser\dev\evertold\docs\ARCHITECTURE.md` § "Export / import" (line ~483): add the
  three rules — journal binding refusal, membership consent, overwrite snapshot.
- `c:\Users\localuser\dev\evertold\docs\BACKLOG.md`: under #29, append "Backend landed (phase 3 of
  plans/security-review-medium-fixes); preview surfacing pending." Do not close it yet.

## Tests
Build tampered archives with `_export_bytes` + `_edit_member`/`_set_record_fields` from
`backend/tests/test_import_plan.py` (import them; if they are module-private, move them into a
shared `backend/tests/import_helpers.py` and import from both files). Fixtures: `db_session`,
factories `make_person`, `make_journal`, `make_entry`, `make_prompt`. Pure-ish guard tests go
in a new `backend/tests/test_import_binding.py`.

| Test name (file) | Setup | Expected |
|---|---|---|
| `test_binding_accepts_own_journal_export` (test_import_binding.py) | export journal A, import plan on same instance | no raise |
| `test_binding_refuses_claimed_foreign_journal` (test_import_binding.py, parametrize over entries/prompts/life_facts/audiences/grants) | set one record's `journal_id` to journal B | `ImportPlanError` with `_MISMATCH` |
| `test_binding_refuses_local_row_in_other_journal` (test_import_binding.py) | archive of A carrying an entry record whose `id` is an entry of local journal B (journal_id rewritten to A) | `ImportPlanError` |
| `test_binding_refuses_attachment_on_foreign_entry` (test_import_binding.py) | attachment record `entry_id` = B's entry | `ImportPlanError` |
| `test_binding_refuses_membership_in_foreign_audience` (test_import_binding.py) | `audience_members` record naming B's audience | `ImportPlanError` |
| `test_binding_allows_dangling_reference` (test_import_binding.py) | prompt `about_entry_id` = random uuid | no raise |
| `test_membership_withheld_without_consent` (test_import_apply.py) | Viewer export of A with an added membership `{wider audience, viewer}`; apply with `restore_grant=False` | no new `AudienceMember`; `withheld_memberships == 1` |
| `test_membership_restored_with_consent` (test_import_apply.py) | same, `restore_grant=True` | membership exists |
| `test_plan_reports_new_memberships` (test_import_plan.py) | same archive | `plan.new_memberships[viewer_archive_id] == [<audience name>]` |
| `test_updated_entry_snapshots_local_version` (test_import_apply.py) | export A; edit an entry's `body` and set `updated_at` to 2099; import | entry body replaced; one private draft copy with the old body and `conflict_of_entry_id == entry.id`; id in `preserved_copy_ids` |
| `test_visibility_only_update_takes_no_snapshot` (test_import_apply.py) | change only `visibility` + future `updated_at` | no copy; plan reason contains "change who can read it" |
| `test_import_api_refuses_foreign_journal_archive` (test_import_api.py) | POST preview with archive of A whose entry claims B | 400 |

## Verification
- `just check-fast` (lint + unit tests, both stacks) — once, after the QA handoff.
- Smoke (intent): export journal A as its Steward, edit `data/entries.json` so one entry's
  `journal_id` names another local journal, re-zip, POST to the import preview route → 400 with
  "We couldn't work out what that import would change." (or the guard's message, per `main.py`'s
  handler); revert and instead bump one entry's `updated_at` to 2099 with a new body → apply
  succeeds and the Journaler sees a private draft holding the previous text.
