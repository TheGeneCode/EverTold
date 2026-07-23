# Plan: Journaler writing experience — Phase 4: Publish, visibility override, My Journal

## Phase Context

Phase 4 of 5. Phase 3 delivered the editor, autosave, the draft cache, and the memory date
picker, leaving every entry a draft.
This phase closes the loop: the Save-that-publishes with its loud warm confirmation, the
single visible Private override (with a Steward-grade custom picker one level deeper), the
My Journal list with Draft/Private badges, the read view, and trash + restore living in
settings.
Run this after `journaler-writing-experience-phase-03.md` is complete and all its tests pass.
Strategy index: `plans/journaler-writing-experience/strategy-journaler-writing-experience.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

The backend already implements publish, visibility, trash, and restore
(`backend/src/evertold/journals/service.py`) — none of it is reachable from the UI. This phase
is the frontend for those four operations plus the list that shows their results, governed by
UX-PRINCIPLES §7 (one primary action), §12 (delete is trash, and it lives one level down,
never beside Save), §13 (loud warm success), and §17 (zero decisions required; one optional
visible override).

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Entry client | `publishEntry`, `setVisibility`, `trashEntry`, `restoreEntry`, `listEntries` — `frontend/src/lib/api/entries.ts` |
| Editor component + save-bar slot | `frontend/src/lib/components/EntryEditor.svelte` (phase 3) |
| Audience list for the custom picker | `listAudiences` — `frontend/src/lib/api/admin.ts`; `AdminAudience` type |
| Audience display helpers | `memberSummary`, `defaultAudienceLabel` — `frontend/src/lib/admin/audiences.ts` |
| Settings sheet (trash link) | `frontend/src/lib/components/SettingsSheet.svelte` (phase 2) |
| Copy module | `frontend/src/lib/strings.ts` |
| Backend publish/visibility rules | `publish_entry`, `set_visibility` — `backend/src/evertold/journals/service.py` |
| Backend visibility schema | `VisibilityUpdate` — `backend/src/evertold/api/schemas.py` |
| Backend entry API tests | `backend/tests/test_entries_api.py` |

## Approach

"Save" means **publish to the standing audience**. Entries are born `visibility = 'standing'`
(the model default), so the ordinary path needs zero decisions: one `publishEntry` call, then
a confirmation that says in plain words what just happened. The override is a single visible
control — "Keep this private" — which calls `setVisibility(id, 'private')`. The custom
audience/person picker sits one level deeper behind "Choose who can see this", where
UX-PRINCIPLES §22 permits denser, Steward-grade UI.

Trash is deliberately **not** on the editor or the entry card's primary surface. It lives on
the read view behind a secondary control and in the settings trash view, satisfying §12's
"never beside Save". Restore is a single tap and needs no confirmation, because nothing here
is destructive — `trash_entry` is a soft delete and `CLAUDE.md` forbids hard deletes in v1.

Badge and label computation is extracted into a pure `entryDisplay.ts` so it is Vitest-covered
without a component harness, matching how `src/lib/admin/audiences.ts` backs the Groups screen.

## Implementation Steps

### Step 1 — Publish, journal, and trash copy
**Model:** haiku — pure copy, fully specified.

Modify `frontend/src/lib/strings.ts`, adding after the `memoryDate` block:

```ts
	publish: {
		save: 'Save',
		saving: 'Saving…',
		// §13: loud and warm, and it says what actually happened in plain words.
		confirmShared: 'Saved. Your family can read this.',
		confirmPrivate: 'Saved. This one is just for you.',
		confirmCustom: (who: string) => `Saved. ${who} can read this.`,
		keepPrivate: 'Keep this private',
		makeShared: 'Let my family read this',
		chooseWho: 'Choose who can see this',
		chooseWhoHeading: 'Who can see this story?',
		chooseWhoStanding: 'Everyone who normally reads my journal',
		chooseWhoPrivate: 'Only me',
		chooseWhoCustom: 'Only the people I pick',
		chooseWhoDone: 'Done',
		noAudiences: 'No groups yet. Ask your helper to set one up.'
	},
	journal: {
		title: 'My Journal',
		empty: "Nothing here yet. Your first story is waiting to be written.",
		emptyAction: 'Write something',
		badgeDraft: 'Not saved yet',
		badgePrivate: 'Just for you',
		badgeCustom: 'Some people',
		untitled: 'Untitled',
		open: 'Read',
		edit: 'Change this',
		writtenOn: (date: string) => `Written ${date}`,
		trashTitle: 'Trash',
		trashEmpty: 'The trash is empty.',
		trashExplain: 'These wait here for 30 days. Nothing is ever lost.',
		remove: 'Move to trash',
		removed: 'Moved to the trash.',
		restore: 'Put this back',
		restored: 'Put back in your journal.',
		backToJournal: 'Back to My Journal'
	},
```

### Step 2 — Entry display helpers
**Model:** sonnet — pure functions modelled on the named `src/lib/admin/audiences.ts` pattern, with a full test table.

Create `frontend/src/lib/journaler/entryDisplay.ts`:

```ts
import type { Entry } from '$lib/api/entries';
import { strings } from '$lib/strings';

export type EntryBadge = { label: string; testId: string } | null;

/**
 * The one badge an entry card shows, or none.
 *
 * Draft outranks visibility on purpose: "not saved yet" is the more urgent thing for the
 * writer to know, and an unpublished entry's audience has not taken effect anyway. A
 * published entry on the standing audience gets **no** badge — that is the ordinary case,
 * and badging it would make the normal state look like an exception.
 */
export function entryBadge(entry: Entry): EntryBadge {
	if (entry.status === 'draft') return { label: strings.journal.badgeDraft, testId: 'badge-draft' };
	if (entry.visibility === 'private')
		return { label: strings.journal.badgePrivate, testId: 'badge-private' };
	if (entry.visibility === 'custom')
		return { label: strings.journal.badgeCustom, testId: 'badge-custom' };
	return null;
}

/** The card's heading. An untitled entry is normal — the title is optional. */
export function entryHeading(entry: Entry): string {
	const title = entry.title?.trim();
	return title && title.length > 0 ? title : strings.journal.untitled;
}

/** A one-line preview of the body, collapsed to a single line and cut on a word boundary. */
export function entryPreview(entry: Entry, maxLength = 120): string {
	const collapsed = entry.body.replace(/\s+/g, ' ').trim();
	if (collapsed.length <= maxLength) return collapsed;
	const cut = collapsed.slice(0, maxLength);
	const lastSpace = cut.lastIndexOf(' ');
	return `${(lastSpace > 0 ? cut.slice(0, lastSpace) : cut).trimEnd()}…`;
}

/** The confirmation copy for whatever visibility the entry was saved with. */
export function confirmationFor(entry: Entry, audienceName: string | null): string {
	if (entry.visibility === 'private') return strings.publish.confirmPrivate;
	if (entry.visibility === 'custom')
		return strings.publish.confirmCustom(audienceName ?? strings.publish.chooseWhoCustom);
	return strings.publish.confirmShared;
}
```

Create `frontend/src/lib/journaler/entryDisplay.test.ts` per the Tests table.

### Step 3 — Visibility override control
**Model:** opus — this control decides who can read a memory; a wrong default leaks it.

Create `frontend/src/lib/components/VisibilityOverride.svelte`.

- Props: `entry: Entry`, `journalId: string`, `onchange: (entry: Entry) => void`.
- **Top level — one visible control only** (§17). A single toggle button:
  - when `visibility === 'standing'`: reads `strings.publish.keepPrivate`, calls
    `setVisibility(entry.id, 'private')`.
  - when `visibility === 'private'`: reads `strings.publish.makeShared`, calls
    `setVisibility(entry.id, 'standing')`.
  - when `visibility === 'custom'`: reads `strings.publish.chooseWho` and opens the picker.
  - `min-h-touch`, `data-testid="visibility-toggle"`.
- **One level deeper** — a secondary `strings.publish.chooseWho` link (`data-testid="visibility-choose"`)
  opening a dialog with three radios (standing / private / custom). Choosing custom reveals
  checkboxes of the journal's audiences from `listAudiences(journalId)`, plus the journal's
  granted people. Denser UI is permitted here (§22) but type and contrast rules still apply.
- Custom with **zero** targets selected must not be savable as custom — it would publish to
  nobody while looking shared. Fall back to `private` and say so, rather than erroring.
- All changes apply immediately on selection (autosave everywhere — no Save button in the
  dialog); the Done button only closes it.
- Failures surface as inline text using `strings.errors.generic`, never a dialog.
- `data-testid`: `visibility-dialog`, `visibility-option-{standing|private|custom}`,
  `visibility-audience`.

### Step 4 — The save bar
**Model:** opus — the primary action of the whole app; §7 and §13 compliance concentrate here.

Create `frontend/src/lib/components/SaveBar.svelte` and mount it in the slot phase 3 left in
`EntryEditor.svelte`.

- Props: `entry: Entry | null`, `journalId: string`, `onsaved: (entry: Entry) => void`.
- **One primary action**: a full-width `min-h-touch-lg` button reading `strings.publish.save`,
  `data-testid="entry-save"`. It is the only primary-styled control on the screen.
- On click, in order: `await autosave.flush()` (via a prop callback from the editor — the last
  keystroke must reach the server before publish), then `publishEntry(entry.id)`.
- On success, render the confirmation from `confirmationFor(entry, audienceName)` in a loud,
  warm banner: large type, generous padding, `role="status"` with `aria-live="polite"`,
  `data-testid="save-confirmation"`. It stays until dismissed or navigated away from — it must
  not auto-hide, because §13's whole point is that the writer *sees* it.
- Below the confirmation, offer `strings.journal.backToJournal` and the `VisibilityOverride`
  control, so changing their mind is one tap and needs no menu-hunting.
- **No trash control anywhere on this screen** (§12).
- On failure: inline kind copy plus a retry affordance. Never a dialog, and never a state that
  loses the text.

### Step 5 — My Journal list
**Model:** sonnet — a well-specified list screen over the Step 2 pure helpers.

Create `frontend/src/routes/(journaler)/journal/+page.svelte`.

- Reads `?view=trash` from `page.url.searchParams` — the settings sheet already links here.
- Resolves the journal via `listJournals()` as `/write` does.
- Normal view: `listEntries(journalId, { order: 'written' })` — newest written first.
  Trash view: `listEntries(journalId, { status: 'trashed' })`, with the
  `strings.journal.trashTitle` heading and `strings.journal.trashExplain`.
- Each card: `entryHeading`, the badge from `entryBadge` (rendered only when non-null, with its
  `data-testid`), `entryPreview`, `strings.journal.writtenOn(...)`, and a `min-h-touch` link to
  `/entries/{id}`. Generous vertical spacing between cards (§4, tremor tolerance).
- Trash cards show a single `strings.journal.restore` button calling `restoreEntry`, then
  removing the card and announcing `strings.journal.restored` via `aria-live`.
- **Empty state teaches** (§18): `strings.journal.empty` plus a primary link to `/write`.
  The trash empty state is `strings.journal.trashEmpty`.
- List is forgiving at 0, 1, and 500 items (§19) — no virtualization, no pagination in v1, but
  no layout that collapses when a body is one word or two thousand.
- `data-testid`: `journal-list`, `journal-entry`, `journal-empty`, `entry-restore`.

### Step 6 — Read view
**Model:** sonnet — a single-purpose display screen.

Create `frontend/src/routes/(journaler)/entries/[id]/+page.svelte`.

- `getEntry(page.params.id)`; while loading, `strings.errors.loading`.
- Renders the heading, the badge, the memory-date summary from
  `strings.memoryDate.summary*`, and the body with `white-space: pre-wrap` so the writer's
  paragraph breaks survive exactly as typed.
- Primary action: a `min-h-touch-lg` link to `/entries/{id}/edit` reading
  `strings.journal.edit`.
- Secondary, visually separated and **not** adjacent to the edit action:
  `strings.journal.remove` calling `trashEntry`, then navigating to `/journal` and announcing
  `strings.journal.removed`. No confirmation dialog — §12 prefers undo, and the trash *is*
  the undo.
- `data-testid`: `entry-read`, `entry-body-read`, `entry-edit-link`, `entry-trash`.

### Step 7 — Backend tests for the draft→publish transitions
**Model:** haiku — bulk test generation from the Tests table into an existing file's style.

Append the API-transition cases below to `backend/tests/test_entries_api.py`, following the
existing client/fixture style there. No production code changes — these lock the transitions
the UI now depends on.

## Tests

Vitest for the display helpers, pytest for the transitions.

| Test name | Setup | Expected result |
|---|---|---|
| `entryBadge marks a draft` | `status: 'draft', visibility: 'standing'` | `label === strings.journal.badgeDraft` |
| `entryBadge prefers draft over private` | `status: 'draft', visibility: 'private'` | The draft badge, not the private one |
| `entryBadge marks a published private entry` | `status: 'published', visibility: 'private'` | `label === strings.journal.badgePrivate` |
| `entryBadge marks a published custom entry` | `status: 'published', visibility: 'custom'` | `label === strings.journal.badgeCustom` |
| `entryBadge is null for the ordinary case` | `status: 'published', visibility: 'standing'` | `null` |
| `entryHeading falls back for a null title` | `title: null` | `strings.journal.untitled` |
| `entryHeading falls back for a whitespace title` | `title: '   '` | `strings.journal.untitled` |
| `entryHeading uses a real title` | `title: 'The barn fire'` | `'The barn fire'` |
| `entryPreview collapses whitespace` | Body `'a\n\n  b'` | `'a b'` |
| `entryPreview truncates on a word boundary` | Body of 200 chars, `maxLength = 20` | Ends with `'…'`, length ≤ 21, no split word |
| `entryPreview leaves a short body alone` | Body `'short'` | `'short'`, no ellipsis |
| `confirmationFor standing is the warm shared copy` | `visibility: 'standing'` | `strings.publish.confirmShared` |
| `confirmationFor private` | `visibility: 'private'` | `strings.publish.confirmPrivate` |
| `confirmationFor custom names the audience` | `visibility: 'custom'`, `'Grandchildren'` | Contains `'Grandchildren'` |
| `test_publish_moves_draft_to_published` | Draft entry; `POST /entries/{id}/publish` | 200; `status == "published"`; `visibility` unchanged at `"standing"` |
| `test_publish_is_idempotent` | Publish twice | 200 both times; `rev` does not increase on the second |
| `test_publish_rejects_a_trashed_entry` | Trash then publish | 409 — editing trash is refused |
| `test_visibility_override_to_private_after_publish` | Publish, then `PUT visibility {private}` | 200; `status` stays `"published"`, `visibility == "private"` |
| `test_visibility_custom_replaces_shares` | Set custom with audience A, then custom with audience B | Only B remains — replace-all, not merge |
| `test_visibility_non_custom_rejects_targets` | `PUT {visibility: "private", audience_ids: ["x"]}` | 422 from `VisibilityUpdate` |
| `test_trash_then_restore_round_trips` | Publish, trash, restore | Final `deleted_at is None`; `status` still `"published"`; body unchanged |
| `test_trashed_entry_absent_from_default_list` | Publish, trash; `GET` list with no `status` | Entry absent |
| `test_trashed_entry_present_in_trash_list` | Same; `GET ?status=trashed` | Entry present |

Shared fixtures: `backend/tests/conftest.py`, `backend/tests/factories.py`.

## Verification

```bash
cd backend
uv run pytest tests/test_entries_api.py -x -q
uv run pytest -n auto -q
uv run ruff check src tests

cd ../frontend
npm run test
npm run check
npm run lint
npm run build
```

Manual smoke (`npm run dev`, phone viewport): write an entry → Save → the confirmation reads
"Saved. Your family can read this." → My Journal shows it with no badge → tap it → "Keep this
private" → the card now shows "Just for you" → open it → "Move to trash" → Settings → Trash →
"Put this back" → it returns to My Journal with its body unchanged.
