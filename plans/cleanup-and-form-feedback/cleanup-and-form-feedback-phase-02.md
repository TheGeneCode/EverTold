# Plan: One row filter for the public-question mirror queries

## Phase Context
Phase 2 of 5. Independent of the other phases. This phase merges the two copies of the
public-question filter in `frontend/src/lib/sync/mirror.ts`. Strategy:
`plans/cleanup-and-form-feedback/strategy-cleanup-and-form-feedback.md`. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes from
its checkpoint.

## Context
`publicQuestionsAbout` (entry page) and `publicQuestionsFor` (Ask screen) each hold the same filter:
not deleted, not a template, has an author, not the reader's own. If one copy changes and the other
doesn't, the two screens will disagree about which family questions exist, which is the
duplicate-question problem the feature was built to prevent.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| The two functions | `frontend/src/lib/sync/mirror.ts:408-429` (`publicQuestionsAbout`), `:438-456` (`publicQuestionsFor`) |
| Sort comparator already in file | `newestFirst` (same module) |
| Types | `EvertoldDb`, `MirrorPrompt` (already imported in `mirror.ts`) |
| Backstop tests | `frontend/src/lib/sync/mirror/publicQuestions.test.ts` (both describe blocks) |
| Callers that mock by export name | `frontend/src/lib/viewer/readPage.svelte.test.ts:33`, `frontend/src/lib/viewer/askPage/mocks.ts:50` |

## Approach
Add one private `publicQuestionsBy` that takes the compound index name and key. Both exported
functions become one-line delegations, so their names, signatures and JSDoc stay exactly as
they are. Two callers' tests mock them by export name with `vi.fn(actual.…)`, so the exports must
survive. Exporting only a row predicate was rejected: each function would still repeat the
`where/equals/toArray/filter/sort` chain.

## Implementation Steps
**Model profile:** 0 opus · 2 sonnet · 0 haiku

### Step 1 — Extract `publicQuestionsBy`
**Model:** sonnet — small, test-backed refactor.
In `frontend/src/lib/sync/mirror.ts`, directly above `publicQuestionsAbout`'s JSDoc, add:

```ts
/**
 * The shared body of `publicQuestionsAbout` and `publicQuestionsFor`: one filter decides which
 * family questions a reader sees, so the entry page and the Ask screen can never disagree.
 * Only the compound index (and its first key) differs between the two.
 */
async function publicQuestionsBy(
	db: EvertoldDb,
	index: '[about_entry_id+visibility]' | '[journal_id+visibility]',
	key: string,
	excludePersonId: string | null
): Promise<MirrorPrompt[]> {
	const rows = await db.prompts.where(index).equals([key, 'public']).toArray();
	return rows
		.filter(
			(row) =>
				row.is_deleted === 0 &&
				row.state !== 'template' &&
				row.author_person_id !== null &&
				row.author_person_id !== excludePersonId
		)
		.sort(newestFirst);
}
```

Replace each exported body (keep its JSDoc and signature) with:
- `publicQuestionsAbout`: `return publicQuestionsBy(db, '[about_entry_id+visibility]', entryId, excludePersonId);`
- `publicQuestionsFor`: `return publicQuestionsBy(db, '[journal_id+visibility]', journalId, excludePersonId);`

Both stay `async` (or drop `async` and return the promise; either is fine for lint).

### Step 2 — Fix the stale test comment
**Model:** sonnet — two-line comment edit.
`frontend/src/lib/sync/mirror/publicQuestions.test.ts:223-224` says `publicQuestionsFor` "shares
its entire filter body with `publicQuestionsAbout`". Reword it to say both delegate to the private
`publicQuestionsBy`, so the filter cells on `publicQuestionsAbout` cover both. Leave the
assertions alone.

## Tests
| Test | Setup | Expected |
|---|---|---|
| existing `publicQuestionsAbout` suite | `publicQuestions.test.ts` fake DB via `applyPull` | all pass unchanged |
| existing `publicQuestionsFor` suite | same | all pass unchanged |
| new: `publicQuestionsFor drops a template and a deleted row` (add to the `publicQuestionsFor` describe) | one journal, three public prompts: live, `state: 'template'`, `is_deleted: 1` | returns only the live one, proving the For path runs the shared filter, not just the index |
| new: `publicQuestionsFor excludes an author-less (seeded) public row` | public prompt with `author_person_id: null` | `[]` |

QA mode: unit.

## Verification
- `just check-fast`
- `grep -c "row.author_person_id !== excludePersonId" frontend/src/lib/sync/mirror.ts` prints `1`
  (it prints `2` before this change).
