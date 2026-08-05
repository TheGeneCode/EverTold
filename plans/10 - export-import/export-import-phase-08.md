## Notes for future plans (from phase 7)

- `/api/admin/import/apply` takes the archive file *and* a `decisions` **form field** (not a
  JSON body — the request is multipart because of the file), holding a JSON array of
  `ImportDecisionIn` (`archive_person_id`, `action`, `local_person_id`, `restore_grant`). Build
  it client-side as `JSON.stringify(decisions)` into a `FormData` field alongside the file, the
  same way `imports.ts`'s upload gap already has to depart from the plain `request` helper's
  JSON content-type.
- Apply always re-reads and re-plans the uploaded bytes itself — it never trusts a plan the
  client got from a prior `/preview` call. The UI's preview plan is display-only; nothing about
  its shape needs to round-trip back to the server beyond the Steward's per-person decisions.
- `PersonCandidate.suggested_restore_grant` (surfaced on the wire as
  `ImportPersonOut.suggested_restore_grant`) is **only ever true for a `by_id` match** — a
  person matched `by_name` (same display name, different id — the common case for a genuine
  disaster-recovery restore onto a fresh instance) always starts unticked, even when they
  already hold an identical grant locally. There is currently no signal the API can give the
  UI to distinguish "this by-name match has no local grant yet" from "they already do" — if
  phase 8's screen wants to avoid a Steward re-ticking an already-held grant, that distinction
  doesn't exist yet and would need adding to `PersonCandidate`/`match_people`
  (`importer/people.py`), not just to the frontend.
- That gap is safe to leave unresolved for phase 8, though: `apply_plan` (`importer/apply.py`)
  now checks the *local, id-mapped* key before inserting a `grant` or `audience_member` row, so
  re-ticking "restore" for someone who already holds the grant — or simply re-submitting
  `/apply` with the same archive — is a no-op, not a crash. The UI does not need its own guard
  against a double-submitted or re-ticked apply.

# Plan: Export & Import — Phase 8: UI, print keepsake, and e2e

## Phase Context

Phase 8 of 8. Phases 1–7 delivered the whole backend: two export routes and two Steward-only
import routes, all tested.
This phase is the only frontend phase. It gives the Journaler a way to download their journal,
the Steward a way to export anyone's and to import an archive with the diff shown plainly, and
every reader a printable keepsake of a single memory — then proves the whole loop in Playwright.
Run this after `export-import-phase-04.md` and `export-import-phase-07.md` are complete and all
their tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file. If time runs short, steps 6–7 (the
print keepsake) are the clean break point.

See `plans/10 - export-import/strategy-export-import.md` for the print-CSS decision and why the
Viewer gets no bulk-export screen.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| API error type + JSON request | `frontend/src/lib/api/client.ts` — `ApiError`, `request`, `RequestOptions` |
| Admin API precedent | `frontend/src/lib/api/admin.ts` — typed wrappers, one per endpoint |
| Pure admin display logic | `frontend/src/lib/admin/audiences.ts` + its `.test.ts` — the shape `importPlan.ts` follows |
| All copy | `frontend/src/lib/strings.ts` — add `exportArchive` and `importArchive` blocks |
| Admin page shape | `frontend/src/routes/admin/+page.svelte` — `min-h-touch` targets, `<details>` disclosures instead of modals, `data-testid` on every asserted element |
| Journaler settings | `frontend/src/lib/components/SettingsSheet.svelte` — where the export link goes, beside "Refresh from server" |
| Both reading views | `frontend/src/routes/(journaler)/entries/[id]/+page.svelte`, `frontend/src/routes/(viewer)/read/[id]/+page.svelte` |
| Memory date + heading | `frontend/src/lib/journaler/entryDisplay.ts` — `entryHeading`, `memoryDateSummary` |
| Global CSS | `frontend/src/routes/layout.css` |
| e2e helpers | `frontend/e2e/steward.ts` (`signInAsSteward`, `createJournaler`, `uniqueName`), `frontend/e2e/viewer.ts` (`aFamily`, `publishEntry`, `reloadUntil`), `frontend/e2e/journaler.ts` |
| e2e precedent for admin flows | `frontend/e2e/audiences.spec.ts`, `frontend/e2e/revoke.spec.ts` |

## Approach

Downloads cannot use the plain `request` helper — it parses JSON. `$lib/api/export.ts` builds
the URL and fetches it as a blob, then triggers an anchor click, which is the only way a SPA
hands a file to the browser without navigating away from an offline-capable shell. Upload needs
the mirror-image gap: `request` always sets a JSON content-type, so `imports.ts` adds a
`requestForm` sibling that posts `FormData` and lets the browser set the multipart boundary.

All the reasoning about a dry-run report lives in `$lib/admin/importPlan.ts` as pure functions
over the plan JSON, so "3 new, 1 conflict" becomes a plain English sentence in a Vitest test
rather than in a component nobody can assert against.

The print keepsake is one `@media print` block plus a Print button. A dedicated print route
would have to exist twice — route groups do not change the URL, so `(journaler)` and `(viewer)`
cannot share one path — and duplicating a reading view is exactly the kind of divergence
`entryDisplay.ts` was extracted to prevent.

## Implementation Steps

### Step 1 — `frontend/src/lib/api/export.ts`
**Model:** opus — object-URL lifetime leaks memory silently, and the filename comes off a server header.

New file.

```ts
import { ApiError } from '$lib/api/client';
import { strings } from '$lib/strings';

export interface ExportSelection {
	entryIds?: string[];
	occurredFrom?: string;   // YYYY-MM-DD
	occurredTo?: string;
	eraLabel?: string;
}

/** `/api/journals/{id}/export` with the selection as query parameters. */
export function journalExportUrl(journalId: string, selection: ExportSelection = {}): string;

export function entryExportUrl(entryId: string): string;

/**
 * Fetch an archive and hand it to the browser as a download.
 *
 * A blob rather than `window.location = url`: navigating away would tear down the service
 * worker's page and, on iOS, can drop the session cookie's `SameSite` context. The object URL
 * is revoked in a `finally` — an un-revoked one pins the whole archive in memory for the life
 * of the tab.
 */
export async function downloadArchive(url: string, fallbackName: string, fetchFn = fetch): Promise<void>;
```

`downloadArchive`: `fetchFn(url, { credentials: 'same-origin' })`; `!response.ok` → read the
JSON detail and throw `ApiError` exactly as `client.ts` does; a thrown network error →
`new ApiError(0, strings.errors.offline)`. Filename comes from the `Content-Disposition`
header, parsed with `/filename="([^"]+)"/`, falling back to `fallbackName`. The server already
scrubbed it to `[a-z0-9-]`, but re-validate against `/^[A-Za-z0-9._-]+$/` before using it —
a filename is one of the few strings a browser acts on.

### Step 2 — `frontend/src/lib/api/imports.ts`
**Model:** sonnet — a well-specified sibling of `client.ts`'s `request`, with a Vitest backstop.

New file. `requestForm<T>(path, form: FormData, fetchFn?): Promise<T>` — same error contract as
`request`, but **no** `content-type` header (the browser must set the multipart boundary; a
hand-set header breaks the upload with a confusing 422). Then:

```ts
export interface ImportPlan { /* mirrors ImportPlanOut */ }
export interface ImportPerson { /* mirrors ImportPersonOut */ }
export interface ImportDecision { archive_person_id: string; action: 'map' | 'create' | 'skip'; local_person_id: string | null; restore_grant: boolean; }
export interface ImportResult { /* mirrors ImportResultOut */ }

export function previewImport(file: File): Promise<ImportPlan>;
export function applyImport(file: File, decisions: ImportDecision[]): Promise<ImportResult>;
```

### Step 3 — `frontend/src/lib/admin/importPlan.ts`
**Model:** sonnet — pure display logic modelled on `admin/audiences.ts`, fully covered by its own test file.

New file, pure:

```ts
/** "3 new memories, 1 already here, 1 needs your decision." — never a table of raw counts. */
export function planSummary(plan: ImportPlan): string;

/** True when applying would change nothing at all. The button says "Nothing to import". */
export function isNoOp(plan: ImportPlan): boolean;

/** The Steward's starting answers: the server's suggestions, grants left unticked. */
export function defaultDecisions(people: ImportPerson[]): ImportDecision[];

/** Plain-language reason a person row shows: "Already here", "Someone here has this name", … */
export function matchLabel(person: ImportPerson): string;

/** Blocks the Import button with a reason, or null when the decisions are coherent. */
export function decisionProblem(people: ImportPerson[], decisions: ImportDecision[]): string | null;
```

`decisionProblem` mirrors the server's `resolve_id_map` rules (journaler cannot be skipped, no
two archive people onto one local person, `map` needs a `local_person_id`) so the Steward is
told before the request, not by a 400 after it.

### Step 4 — Strings
**Model:** haiku — copy only, appended to an existing structure.

`frontend/src/lib/strings.ts`: add `exportArchive: { … }` and `importArchive: { … }` blocks,
plus `titles.export`, `titles.adminExport`, `titles.adminImport`. Copy in the established
voice: "Download my journal", "This makes one file with every memory in it. Keep it somewhere
safe.", "Choose what to bring back", "This instance has a newer version of this memory. We'll
keep both.", "Nothing to import — everything in this file is already here."

### Step 5 — Export screens
**Model:** opus — three surfaces that must agree, and the Journaler's is elder-facing.

Three edits/creations:

1. **`frontend/src/routes/(journaler)/export/+page.svelte`** (new). One primary action —
   **Download my journal** — plus a `<details>` disclosure "Just part of it" offering a year
   range and an era, both optional. No entry-picking UI on the elder's screen: choosing among
   400 checkboxes is the opposite of one primary action (UX-PRINCIPLES §3). Shows a spinner
   while fetching and a warm confirmation after.
2. **`frontend/src/lib/components/SettingsSheet.svelte`** (edit). Add a link to `/export`
   below "Refresh from server", labelled `strings.exportArchive.settingsLink`.
3. **`frontend/src/routes/admin/journals/[id]/export/+page.svelte`** (new). The Steward's
   version: same download action, plus the year-range/era filters *and* an explicit note that
   the file includes drafts and anything in the trash. Linked from
   `frontend/src/routes/admin/+page.svelte` on each journaler's row.

### Step 6 — Print keepsake: the CSS
**Model:** opus — one stylesheet governing what a family's keepsake looks like on paper.

`frontend/src/routes/layout.css`: append an `@media print` block.

```css
@media print {
	/* Chrome and Safari drop background colours by default; nothing in the print layout may
	   depend on one to be legible. */
	.no-print { display: none !important; }
	:root { font-size: 14pt; }
	body { background: #fff; color: #000; }
	[data-print='entry'] {
		font-family: Georgia, 'Times New Roman', serif;
		max-width: 100%;
		line-height: 1.6;
	}
	[data-print='entry'] h1 { font-size: 22pt; margin-bottom: 0.2em; }
	[data-print='entry'] [data-print='date'] { font-style: italic; font-size: 12pt; }
	[data-print='entry'] [data-print='question'] {
		font-style: italic;
		border-left: 2pt solid #000;
		padding-left: 1em;
	}
	[data-print='entry'] [data-print='body'] { font-size: 14pt; white-space: pre-wrap; }
	/* A memory should not be cut mid-sentence across a page break. */
	[data-print='entry'] p { orphans: 3; widows: 3; }
	a[href]::after { content: ''; }   /* no "(https://…)" URL suffixes on a keepsake */
}
```

### Step 7 — Print keepsake: both reading views
**Model:** opus — the same markers must land on two independently-written screens.

Edit `frontend/src/routes/(journaler)/entries/[id]/+page.svelte` and
`frontend/src/routes/(viewer)/read/[id]/+page.svelte`:

- Wrap the title / date / question / body region in
  `<article data-print="entry">` with `data-print="date"`, `data-print="question"` and
  `data-print="body"` on the corresponding elements. The question comes from
  `entry.answered_prompt_text`, which both views already have in their mirror row.
- Add `class="no-print"` to the tab bar (in each `(group)/+layout.svelte`), the header, and
  every button.
- Add two actions below the body: **Print this memory** (`onclick={() => window.print()}`) and
  **Save this memory as a file** (`downloadArchive(entryExportUrl(entry.id), …)`), both
  `min-h-touch`, `data-testid="entry-print"` / `data-testid="entry-export"`.

### Step 8 — Import screen
**Model:** opus — the screen where a Steward decides who gets access to a family's memories.

`frontend/src/routes/admin/import/+page.svelte` (new), linked from `/admin`.

Three stages in one page, no modals:

1. **Choose a file** — `<input type="file" accept=".zip,application/zip">`, `min-h-touch-lg`.
   Selecting it calls `previewImport` immediately.
2. **What this would do** — `planSummary(plan)` as a sentence, then a per-collection table
   (`data-testid="import-counts"`), then the conflicts list with each reason in words
   (`data-testid="import-conflicts"`), then the people review: one row per archive person
   showing `matchLabel`, a `<select>` for `map`/`create`/`skip`, a second `<select>` of local
   people when `map`, and a **checkbox to restore their access**, unticked by default with the
   label "Let them read this journal again".
3. **Import** — disabled while `decisionProblem(...)` is non-null, showing that reason. On
   success, `ImportResult` rendered in the same plain sentences, including how many conflict
   copies were made and a link to each. `isNoOp(plan)` swaps the button for
   `strings.importArchive.nothingToDo`.

### Step 9 — `frontend/e2e/export-import.spec.ts`
**Model:** opus — the cross-context proof the phase exists for.

New file, three specs:

1. **`steward exports, wipes, imports, family sees the same memories`** — `aFamily(...)`,
   publish two entries, sign in as the Steward, download from
   `/admin/journals/{id}/export` via `page.waitForEvent('download')` and
   `download.path()`. Then delete the journal's entries through the API from within the test
   (a full instance wipe is not reachable from a browser; the spec comment must say so and
   name `test_roundtrip_content_is_byte_identical` as the test that covers the true fresh-
   instance case). Upload the file at `/admin/import`, read the counts, apply, then
   `reloadUntil` the Viewer's feed shows both memories with their original titles and dates.
2. **`the journaler downloads their own journal from settings`** — sign in as a Journaler,
   open Settings → **Download my journal**, assert a download fires with a filename matching
   `/^evertold-[a-z0-9-]+-\d{4}-\d{2}-\d{2}\.zip$/`.
3. **`a memory prints as a keepsake`** — open a reading view, assert
   `[data-print="entry"]`, `[data-print="question"]` and `[data-print="date"]` exist, and use
   `page.emulateMedia({ media: 'print' })` to assert the tab bar is hidden and the body's
   computed `font-family` contains `Georgia`.

## Tests

| Test name | File | Setup | Expected result |
|---|---|---|---|
| `journalExportUrl builds a bare url` | `export.test.ts` | No selection | `/api/journals/j1/export` |
| `journalExportUrl encodes a selection` | `export.test.ts` | Two entry ids, both dates, an era with a space | Repeated `entry_id`, `occurred_from`, `occurred_to`, percent-encoded `era_label` |
| `downloadArchive uses the server filename` | `export.test.ts` | Stub fetch with `content-disposition: attachment; filename="evertold-ruth-2026-08-04.zip"` | Anchor `download` attribute is that name |
| `downloadArchive rejects a hostile filename` | `export.test.ts` | Header filename `../../evil.zip` | Falls back to the supplied default |
| `downloadArchive revokes the object url` | `export.test.ts` | Successful download | `URL.revokeObjectURL` called once |
| `downloadArchive surfaces a server error` | `export.test.ts` | 404 with `{"detail": "We couldn't find that journal."}` | Throws `ApiError` carrying that detail |
| `downloadArchive maps a network failure` | `export.test.ts` | fetch rejects | `ApiError(0, strings.errors.offline)` |
| `requestForm sets no content-type` | `imports.test.ts` | Any FormData | The stub sees `headers` undefined |
| `planSummary reads as a sentence` | `importPlan.test.ts` | 3 new, 1 identical, 1 conflict | Matches the expected copy exactly |
| `planSummary handles a no-op` | `importPlan.test.ts` | All identical | Says everything is already here |
| `isNoOp` | `importPlan.test.ts` | All identical vs one new | `true` / `false` |
| `defaultDecisions leave grants unticked` | `importPlan.test.ts` | A person with `has_grant_in_archive` and `suggested_restore_grant: false` | `restore_grant === false` |
| `decisionProblem blocks skipping the journaler` | `importPlan.test.ts` | `skip` on `is_journaler` | Non-null reason naming the journaler |
| `decisionProblem blocks a double map` | `importPlan.test.ts` | Two decisions, same `local_person_id` | Non-null reason |
| `decisionProblem blocks map with no target` | `importPlan.test.ts` | `map` with `local_person_id: null` | Non-null reason |
| `decisionProblem passes a coherent set` | `importPlan.test.ts` | Server defaults | `null` |
| `matchLabel covers all four matches` | `importPlan.test.ts` | Each `PersonMatch` value | Distinct plain-language strings, no enum names |
| `steward exports, wipes, imports…` | `export-import.spec.ts` | See step 9 | Viewer sees both memories, same titles and dates |
| `the journaler downloads…` | `export-import.spec.ts` | See step 9 | Download fires with a well-formed filename |
| `a memory prints as a keepsake` | `export-import.spec.ts` | See step 9 | Print markers present, tab bar hidden, serif body |

## Verification

```
cd frontend && npm run test:unit -- --run
cd frontend && npm run lint && npm run check      # eslint + svelte-check, 0 warnings
cd frontend && npm run build
cd frontend && npx playwright test export-import.spec.ts
just check                                         # the full gate: lint-api test-api lint-web test-web test-e2e
```

Then the manual smoke in `plans/10 - export-import/strategy-export-import.md`
§End-to-End Verification, steps 1–9.
