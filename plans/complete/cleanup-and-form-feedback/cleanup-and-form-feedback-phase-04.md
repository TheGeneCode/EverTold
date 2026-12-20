# Plan: One "open my journal" loader for the journaler screens

## Phase Context
Phase 4 of 5. Independent of the other phases. This phase replaces five copies of the
`ownJournalId().then(...).catch(...).finally(...)` effect body with one helper. Strategy:
`plans/cleanup-and-form-feedback/strategy-cleanup-and-form-feedback.md`. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes from
its checkpoint.

## Context
Each journaler screen works offline the same way: read the cached journal id, and show "failed"
when there is none or anything rejects. Five routes copy that effect, and each copy's comment
points at the others ("same reasoning as Home and Write"). Any change to the offline contract, such
as a retry or a distinct "no journal yet" state, would have to be made five times.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Cache-first lookup (keep, reuse) | `frontend/src/lib/journaler/ownJournal.ts::ownJournalId` |
| Existing mocks to extend | `frontend/src/lib/journaler/ownJournal.test.ts` (mocks `#lib/api/auth.ts`, `#lib/api/journals.ts`, `#lib/sync/session.ts`; node project, no IndexedDB) |
| Copy: About | `frontend/src/routes/(journaler)/about/+page.svelte:28-40` (sets `journalId`, awaits `refresh(id)`, `loading=false` in finally) |
| Copy: My questions | `frontend/src/routes/(journaler)/questions/+page.svelte:42-55` (same shape as About) |
| Copy: My journal | `frontend/src/routes/(journaler)/journal/+page.svelte:50-68` (resets `limit/loading/failed` first, then `refresh(id, trash)`) |
| Copy: Home | `frontend/src/routes/(journaler)/home/+page.svelte:92-103` (sets `journalId` only; `settled = true` in finally) |
| Copy: Write | `frontend/src/routes/(journaler)/write/+page.svelte:38-49` (sets `journalId` only; no finally; also calls `readAuth` in the same effect) |

## Approach
A plain-TS helper that takes three setters (`onJournal`, `onFailed`, optional `onSettled`) and
never rejects. Every route keeps its own `refresh` and its own state names. The helper owns only
the contract: a null id or any rejection, including one from `onJournal`, means failed, and
settled always runs. This covers all five shapes: Home and Write only assign the id, Write has no
settled step, and Journal runs pre-work before the call. A runes-returning
`{ journalId, loading, failed }` was rejected because it would need a `.svelte.ts` module and a
component harness to test, and Home's `settled` and Write's missing loading flag don't fit it.

## Implementation Steps
**Model profile:** 0 opus · 2 sonnet · 0 haiku

### Step 1 — Add `openOwnJournal`
**Model:** sonnet — small pure helper with a named test file.
Append to `frontend/src/lib/journaler/ownJournal.ts` (after `ownJournalId`):

```ts
/** What a journaler screen does with the answer from `openOwnJournal`. */
export interface OwnJournalHandlers {
	/** Runs with this person's journal id. A rejection here counts as a failure, as it always has. */
	onJournal: (journalId: string) => void | Promise<void>;
	/** No journal (this person is a Viewer), or the lookup or `onJournal` rejected. */
	onFailed: () => void;
	/** After either outcome — where a screen clears its loading flag. */
	onSettled?: () => void;
}

/**
 * The offline contract every journaler screen opens with: cache first via `ownJournalId`, then
 * hand the id to the screen's own loader. One place, so a change to that contract (a retry, a
 * distinct "no journal yet" state) is made once. Never rejects; call it as
 * `void openOwnJournal(...)` inside an `$effect`.
 */
export async function openOwnJournal({
	onJournal,
	onFailed,
	onSettled
}: OwnJournalHandlers): Promise<void> {
	try {
		const id = await ownJournalId();
		if (id === null) onFailed();
		else await onJournal(id);
	} catch {
		onFailed();
	} finally {
		onSettled?.();
	}
}
```

Update `ownJournalId`'s JSDoc line "both screens that need it, My Journal and Write" to "every
journaler screen (through `openOwnJournal`)".

### Step 2 — Use it in the five routes
**Model:** sonnet — five mechanical replacements; route tests are the backstop.
In each file, import `openOwnJournal` from `#lib/journaler/ownJournal.ts` (drop the `ownJournalId`
import where it becomes unused; About keeps `ownDisplayName`). Replace the promise chain inside the
existing `$effect` and keep its leading comment, shortened to one line pointing at
`openOwnJournal`. The effect body must be a block (`$effect(() => { void openOwnJournal({...}); })`)
so it returns nothing:
- About and My questions:
  `onJournal: (id) => { journalId = id; return refresh(id); }`, `onFailed: () => (failed = true)`,
  `onSettled: () => (loading = false)`.
- My journal: keep `const trash = isTrash; limit = MIRROR_WINDOW; loading = true; failed = false;`
  before the call, then
  `onJournal: (id) => { journalId = id; return refresh(id, trash); }`, `onFailed: () => (failed = true)`,
  `onSettled: () => (loading = false)`.
- Home: `onJournal: (id) => { journalId = id; }`, `onFailed: () => (failed = true)`,
  `onSettled: () => (settled = true)`.
- Write: `onJournal: (id) => { journalId = id; }`, `onFailed: () => (failed = true)` (no
  `onSettled`). Leave the `readAuth(db)` chain in the same effect untouched.

## Tests
Add a `describe('openOwnJournal', ...)` block to `frontend/src/lib/journaler/ownJournal.test.ts`,
reusing its existing `readAuth`/`fetchMe`/`listJournals` mocks:

| Test | Setup | Expected |
|---|---|---|
| hands a cached id to onJournal, then settles | `readAuth` → cached auth with `journal_id: 'journal-1'` | `onJournal` called once with `'journal-1'`; `onFailed` not called; `onSettled` called once, after `onJournal` resolved |
| a Viewer (no journal anywhere) fails | `readAuth` → null; `fetchMe` → `{id:'person-1'}`; `listJournals` → `[journal({ journaler_person_id: 'someone-else' })]` | `onFailed` once; `onJournal` never; `onSettled` once |
| a network rejection fails without throwing | `readAuth` → null; `listJournals` rejects | promise resolves; `onFailed` once; `onSettled` once |
| a rejecting onJournal counts as failure | cached id; `onJournal` returns a rejected promise | `onFailed` once; `onSettled` once; promise resolves |
| onSettled is optional | cached id; no `onSettled` | resolves, no TypeError |
| existing route suites | `aboutPage.svelte.test.ts`, `questionsPage.svelte.test.ts`, `writePage.svelte.test.ts`, `journalerShell.svelte.test.ts` | pass unchanged |

QA mode: unit.

## Verification
- `just check-fast`
- `grep -rn "ownJournalId()" "frontend/src/routes/(journaler)"` returns nothing.
