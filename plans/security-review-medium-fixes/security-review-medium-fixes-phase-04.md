## Notes for future plans (from phase 3)
- `ImportPlan.new_memberships` is NOT yet on `ImportPlanOut`/`imports.ts` plan type — phase 4 must map it.
- Membership consent is the grant `restore_grant` box; a skipped person counts as `dropped_references`, an unticked one as `withheld_memberships` (consent check runs after the person remap).
- Any import test that expects a membership to land must tick restore (`_restore_all` in `test_import_apply.py`).
- Binding failures all raise one fixed message (`importer/binding.py::_MISMATCH`) -> HTTP 400.

## Phase Context
Phase 4 of 5. Phase 3 added the backend half of BACKLOG #29: `importer/binding.py`, consent-gated
memberships, snapshot copies before an entry overwrite, `ImportPlan.new_memberships`, and
`ImportResult.preserved_copy_ids` / `withheld_memberships` (already on `ImportResultOut` and in
`frontend/src/lib/api/imports.ts`'s result type). This phase makes the Steward's preview show
what the import would replace and who would join which audience, and turns the default
"restore" tick off for anyone gaining a new audience — closing #29.
Strategy index: `plans/security-review-medium-fixes/strategy-security-review-medium-fixes.md`.
Run after `security-review-medium-fixes-phase-03.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes
from its checkpoint.

# Plan: Import preview — replaced memories and new audiences

## Context
Today the preview shows a counts table and a "Where the two disagree" list; an `updated` entry
is one digit in the `updated` column, and a new audience membership is one digit in
`audience_members`. A Steward clicking through a Viewer-edited "backup" consents to neither.
After this phase the preview names every memory that will be replaced, says which audiences
each person would join, and does not pre-tick the reading-access box for anyone the archive
would add to a new audience — even someone who already reads the journal.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Preview schema | `backend/src/evertold/api/schemas/imports.py` (`ImportConflictOut`, `_conflict_title`, `ImportPersonOut`, `ImportPlanOut.from_plan`) |
| Plan data | `backend/src/evertold/importer/plan.py::ImportPlan` (`records`, `new_memberships`) |
| Frontend types | `frontend/src/lib/api/imports.ts` (`ImportPerson`, `ImportPlan`, `ImportResult`) |
| Default decisions | `frontend/src/lib/admin/importPlan.ts::defaultDecisions` (reads `suggested_restore_grant`) |
| Page | `frontend/src/routes/admin/import/+page.svelte` (conflicts section ~190-205, restore checkbox ~256-267, result ~292-315) |
| Copy | `frontend/src/lib/strings.ts` `importArchive` block (~1048-1090) |
| Tests | `frontend/src/lib/admin/importPlan.test.ts`, `frontend/src/lib/admin/importPage.svelte.test.ts`, `frontend/src/lib/api/imports.test.ts`, `backend/tests/test_import_api.py`; e2e `frontend/e2e/export-import.spec.ts` |

## Approach
Backend: `ImportPlanOut` gains `replacements: list[ImportConflictOut]` (same shape as
`conflicts` — entries with disposition `updated`, title from the entry's `title`, reason from the
plan, capped at 50 like conflicts) and `ImportPersonOut` gains `new_audiences: list[str]`;
`suggested_restore_grant` becomes `already_has_local_grant and not new_audiences`. Frontend:
a "These memories will be replaced" section beside the conflicts list reusing its row markup
(extract a tiny `ImportRecordList.svelte` so both lists share it), a line under each person's
restore box naming the audiences, and the result screen reports kept-beside copies and
withheld memberships. `defaultDecisions` needs no change — it already follows
`suggested_restore_grant`. Rejected: a separate per-membership checkbox (more decisions on an
already long screen for no extra safety; the existing box already means "reading access").

## Implementation Steps
**Model profile:** 0 opus · 4 sonnet · 0 haiku

### Step 1 — Preview schema
**Model:** sonnet — additive schema fields, test-backed
`c:\Users\localuser\dev\evertold\backend\src\evertold\api\schemas\imports.py`:
- `ImportPersonOut.new_audiences: list[str]`.
- `ImportPlanOut.replacements: list[ImportConflictOut]`.
- In `from_plan`: build `replacements` exactly like `conflicts` but filtered on
  `record.collection == "entries" and record.disposition == Disposition.updated`, `[:50]`
  (extract a private `_record_rows(plan, records_by_key, predicate) -> list[ImportConflictOut]`
  so the two lists share one comprehension). People:
  `new_audiences=plan.new_memberships.get(candidate.archive_person_id, [])`,
  `suggested_restore_grant=candidate.already_has_local_grant and not new_audiences` (compute
  the list once per candidate).
- Update `ImportConflictOut`'s docstring: "One record named for the diff screen — a conflict or
  a replacement."

### Step 2 — Frontend types and copy
**Model:** sonnet — types + strings
`c:\Users\localuser\dev\evertold\frontend\src\lib\api\imports.ts`: `ImportPerson.new_audiences:
string[]`; `ImportPlan.replacements: ImportConflict[]`. Update any test fixtures in
`imports.test.ts`, `importPlan.test.ts`, `importPage.svelte.test.ts` that build these objects
(add `new_audiences: []`, `replacements: []`).
`c:\Users\localuser\dev\evertold\frontend\src\lib\strings.ts` `importArchive`:
- `replacementsHeading: 'Memories this will replace'`
- `replacementsIntro: "The archive has a newer version of these. We'll keep today's version as a private draft for the writer, then use the archive's."`
- `newAudiencesLine: (names: string[]) => \`Would also be added to: ${names.join(', ')}\``
- `newAudiencesWarning: 'Only tick this if you expect them to see more than they do today.'`
- `resultPreservedCopies: (count: number) => \`Kept ${count} earlier ${count === 1 ? 'version' : 'versions'} as private drafts.\``
- `resultWithheldMemberships: (count: number) => \`${count} group ${count === 1 ? 'membership was' : 'memberships were'} left out because reading access wasn't ticked.\``
Keep the tone of the surrounding block (plain, kind, no jargon).

### Step 3 — Shared record list + page wiring
**Model:** sonnet — small component extraction following the existing markup
New `c:\Users\localuser\dev\evertold\frontend\src\lib\components\ImportRecordList.svelte`:
props `{ heading: string; intro: string; rows: ImportConflict[]; testid: string; rowTestid: string; labelFor: (collection: string) => string }`;
renders the `<section>`/`<h2>`/`<p>`/`<ul>` markup currently inline in the conflicts block
(`+page.svelte` ~190-205), keyed `row.collection + row.key`, title fallback via `labelFor`.
`c:\Users\localuser\dev\evertold\frontend\src\routes\admin\import\+page.svelte`:
- Replace the conflicts block with `<ImportRecordList … testid="import-conflicts" rowTestid="import-conflict-row" />` (keep existing test ids) and add, **before** it, a replacements list (`testid="import-replacements"`, `rowTestid="import-replacement-row"`) shown when `plan.replacements.length > 0`.
- Inside the `{#if person.has_grant_in_archive}` block, under the checkbox label, when
  `person.new_audiences.length > 0`: `<p data-testid="import-person-new-audiences">` with
  `newAudiencesLine(...)` and a second line `newAudiencesWarning`.
- Result section: after the conflict-copies block, show `resultPreservedCopies` when
  `result.preserved_copy_ids.length > 0` and `resultWithheldMemberships` when
  `result.withheld_memberships > 0`.
Respect `docs/UX-PRINCIPLES.md` (≥18px type is inherited; no new touch targets).

### Step 4 — Close the backlog item
**Model:** sonnet — prose
`c:\Users\localuser\dev\evertold\docs\BACKLOG.md`: move #29 to Closed with the mechanism and files
from phases 3 and 4 (binding guard, consent-gated memberships, snapshot-then-update, preview
surfacing); remove the "Backend landed…" note phase 3 added.

## Tests
Fixtures: backend `client`, `db_session`, import helpers from phase 3
(`backend/tests/import_helpers.py` or `test_import_plan.py`); frontend Vitest with
`@testing-library/svelte` as already used in `importPage.svelte.test.ts`.

| Test name (file) | Setup | Expected |
|---|---|---|
| `test_preview_lists_replaced_entries` (backend/tests/test_import_api.py) | export, bump one entry's body + `updated_at`, POST preview | `replacements` has one row with that entry's title; `conflicts` empty |
| `test_preview_unticks_restore_for_new_audience` (backend/tests/test_import_api.py) | Viewer with local grant; archive adds them to wider audience | person row: `new_audiences == [name]`, `suggested_restore_grant is False` |
| `test_preview_keeps_restore_tick_without_new_audience` (backend/tests/test_import_api.py) | same Viewer, unmodified export | `suggested_restore_grant is True`, `new_audiences == []` |
| `replacements section renders rows` (importPage.svelte.test.ts) | plan fixture with 2 replacements | `import-replacements` present with 2 `import-replacement-row`s |
| `no replacements section when empty` (importPage.svelte.test.ts) | `replacements: []` | `import-replacements` absent |
| `new audiences line shows under restore box` (importPage.svelte.test.ts) | person with `has_grant_in_archive: true`, `new_audiences: ['Everyone']` | `import-person-new-audiences` text contains `Everyone` |
| `defaultDecisions honours unticked suggestion` (importPlan.test.ts) | person `suggested_restore_grant: false`, `new_audiences: ['X']` | decision `restore_grant === false` |

## Verification
- `just check-fast` (lint + unit tests, both stacks) — once, after the QA handoff.
- `just check-e2e-smoke e2e/export-import.spec.ts` — the import screen's existing flow must
  still pass with the new sections.
- Smoke (intent): on `/admin/import`, upload an export whose one entry was edited with a 2099
  `updated_at` → "Memories this will replace" lists it by title; a Viewer added to a new group
  shows "Would also be added to: …" with the box unticked.
