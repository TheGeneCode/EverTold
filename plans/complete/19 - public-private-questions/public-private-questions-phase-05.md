## Notes for future plans

- **Two known gaps in phase 4's withdrawal mechanism, now user-visible since phase 5 renders
  mirrored public questions for the first time** — both pinned as tests documenting current
  behavior (`backend/tests/test_sync_public_prompts.py`), not fixed, because fixing either is a
  sync-design decision bigger than phase 4's scope:
  1. **Rev-cursor staleness**: once a public follow-up has already been mirrored live to a
     grant-holder, a later trash or audience-narrowing of the entry it names produces *neither*
     a fresh live row *nor* a tombstone on that grant-holder's next pull — `pull()`'s sweep is
     `Prompt.rev > cursor`, and narrowing/trashing the *entry* never bumps the *prompt* row's
     own rev. The stale question sits in that Viewer's mirror indefinitely. (Pre-existing
     shape, same as the reaction arm; phase 4 didn't introduce it, just inherited it.)
     Test: `test_already_delivered_public_question_survives_a_later_trash_with_no_tombstone`.
  2. **Purge resurfaces a withdrawn follow-up** — `jobs/purge.py::_detach_references` nulls
     `Prompt.about_entry_id` via a bulk `UPDATE` that bypasses the rev-stamping listener.
     `_prompt_visible_to` treats `about_entry_id IS NULL` as "always readable" (correct for a
     genuine free-standing question), so once the named entry is purged, a public follow-up
     that was previously withheld/tombstoned for a grant-holder becomes visible to them again
     as an ordinary free-standing question — including to somebody pulling from cursor 0 for
     the very first time, long after the reason for trashing the entry is gone. This one is a
     privacy-relevant regression **introduced by phase 4's own new predicate**, not merely
     inherited: before phase 4, `about_entry_id` readability never gated anything, since only
     the journaler/author could see a prompt at all.
     Test: `test_purged_about_entry_ids_leading_the_withdrawn_followup_to_resurface_for_a_fresh_puller`.
  - **How to apply here**: if phase 5's UI is going to put a purged/resurrected or stale
    follow-up in front of a Viewer, that's the point where either gap becomes a real, visible
    surprise rather than a latent row in a database. Worth deciding — before or during this
    phase — whether to filter these out at render time, or push the actual fix (e.g., a rev
    bump on purge's bulk update; a `had_about_entry_id` flag so the visibility predicate can
    tell "always free-standing" from "used to name something now gone") into this phase or a
    follow-up one, rather than letting the UI surface either gap silently.

# Plan: Public and Private Questions — Phase 5: The family sees it

## Phase Context

Phase 5 of 5. Phase 4 put public questions into other Viewers' mirrors and withdraws them by
tombstone the moment they stop being readable. The rows are there — nothing renders them, so
three grandchildren can still each type the same question without ever seeing the other two.

This phase is the payoff: public questions appear under the story they hang off and on the Ask
tab, both read straight from the mirror so they work with no signal. It also closes out the
feature's documentation.

Run this after `public-private-questions-phase-04.md` is complete and all its tests pass. Read
`plans/public-private-questions/strategy-public-private-questions.md` for the decisions this
phase implements. Sized for one `/implement-plan` session; if a limit interrupts the run, just
re-run `/implement-plan` — it resumes from its checkpoint file.

## Context

A Viewer's two reading surfaces are `(viewer)/read/[id]/+page.svelte` (one story, with Ask as its
one primary action) and `(viewer)/ask/+page.svelte` (the composer, plus "Questions you have
asked"). Both are already mirror-first. The new lists are siblings of what is there: on the story,
the questions the family has asked *about this story*; on Ask, the public questions already
waiting for this Journaler — which is where a duplicate free-standing question would otherwise
be typed.

Nothing here is a new endpoint. `viewer/asks.ts` and `sync/mirror.ts::myAsks` are the shape to
copy.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Dexie readers over mirrored prompts | `frontend/src/lib/sync/mirror.ts::myAsks` (line 177), `pilePrompts` (line 286) |
| The indexes phase 2 added | `[about_entry_id+visibility]`, `[journal_id+visibility]` in `frontend/src/lib/sync/db.ts` version(7) |
| Pure viewer display module precedent | `frontend/src/lib/viewer/asks.ts` (`askStatusLabel`, `mergeAsks`, `AskListItem`) |
| The story page | `frontend/src/routes/(viewer)/read/[id]/+page.svelte` |
| The Ask page | `frontend/src/routes/(viewer)/ask/+page.svelte` |
| Central copy | `frontend/src/lib/strings.ts` (`viewer:` block) |
| Sync-triggered refresh precedent | `engine.subscribe(...)` in `frontend/src/routes/(journaler)/questions/+page.svelte` |
| e2e precedent (two people, one journal) | `frontend/e2e/multi-role.spec.ts`, `frontend/e2e/steward.ts` |

## Approach

Two Dexie readers in `mirror.ts` and one pure display module in `lib/viewer/publicQuestions.ts`,
so the "who asked what, and did it get answered" decision is unit-testable apart from either page
— the same split `asks.ts` already uses for the asker's own list.

Both lists **exclude the reader's own questions**, because those already have a home ("Questions
you have asked") and showing them twice would make the family's list read as an echo of yourself.
Both lists are quiet: plain text under a heading, no reply control, no reactions — a public
question is a thing the family can see, not a thread (that is item 5, deliberately not shipped).

## Implementation Steps

**Model profile:** 0 opus · 5 sonnet · 2 haiku — assumes `/implement-plan` runs on Sonnet.
No escalation needed: the visibility decision was made server-side in phase 4, and these readers
only render what the mirror already holds.

### Step 1 — The two mirror readers

**Model:** sonnet — Dexie queries against indexes phase 2 created; a wrong key path is caught by
the named unit tests.

In `frontend/src/lib/sync/mirror.ts`, after `myAsks`:

```ts
/**
 * The public questions the family has asked about one story, newest first.
 *
 * Mirror-only, and that is the whole security model here: the server decides who receives a
 * public prompt row (`sync/service.py::_prompt_visible_to`) and tombstones it out the moment
 * they may not, so anything in this table is already something this reader may see. This
 * function must therefore never widen that — it filters, it does not authorise.
 *
 * `excludePersonId` drops the reader's own questions: those already have a home in "Questions
 * you have asked", and listing them twice makes the family's list read as an echo of yourself.
 */
export async function publicQuestionsAbout(
	db: EvertoldDb,
	entryId: string,
	excludePersonId: string | null
): Promise<MirrorPrompt[]> {
	const rows = await db.prompts.where('[about_entry_id+visibility]').equals([entryId, 'public']).toArray();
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

/**
 * The public questions already waiting for one journal's writer, newest first.
 *
 * The free-standing counterpart to `publicQuestionsAbout`, and the one that stops the duplicate
 * this feature exists to stop: it is on the Ask screen, above the box somebody is about to type
 * the same question into. Same mirror-only reasoning, same self-exclusion.
 */
export async function publicQuestionsFor(
	db: EvertoldDb,
	journalId: string,
	excludePersonId: string | null
): Promise<MirrorPrompt[]> {
	const rows = await db.prompts.where('[journal_id+visibility]').equals([journalId, 'public']).toArray();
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

`newestFirst` is the comparator `myAsks` already uses in this module — reuse it, do not
re-declare one.

### Step 2 — The pure display module

**Model:** sonnet — a new pure module following `viewer/asks.ts`, fully specified.

Create `frontend/src/lib/viewer/publicQuestions.ts`:

```ts
import type { MirrorPrompt } from '$lib/sync/db';
import { strings } from '$lib/strings';

/**
 * The family's questions, as the family reads them.
 *
 * Sibling of `viewer/asks.ts`: this module chooses which sentence applies to a mirrored prompt,
 * it never authors one and it never decides who may see anything. `sync/mirror.ts` has already
 * filtered to rows this reader holds, and the server decided that.
 */

export interface FamilyQuestion {
	id: string;
	text: string;
	/** Who asked, or null when no name reached this device yet (an ack has not landed). */
	askerName: string | null;
	/** The one-line status under the question. */
	status: string;
	answered: boolean;
}

/**
 * `answered` is read from the prompt's own state, not from an entry lookup.
 *
 * Deliberately: whether *this* reader may open the answer is a different question with a
 * different answer per person, and `list_asks` is the only path that resolves it — for the
 * asker alone. Saying "answered" without offering a link is the honest thing this list can say:
 * it never claims an entry exists that the reader cannot open, and it never hides that the
 * question was dealt with.
 */
export function familyQuestion(prompt: MirrorPrompt, journalerName: string): FamilyQuestion {
	const answered = prompt.state === 'answered';
	return {
		id: prompt.id,
		text: prompt.rendered_text,
		askerName: prompt.author_display_name,
		status: answered
			? strings.viewer.familyQuestionAnswered(journalerName)
			: strings.viewer.familyQuestionWaiting,
		answered
	};
}

export function familyQuestions(
	prompts: MirrorPrompt[],
	journalerName: string
): FamilyQuestion[] {
	return prompts.map((prompt) => familyQuestion(prompt, journalerName));
}
```

### Step 3 — The copy

**Model:** haiku — pure additions to a central strings module, verified by `npm run check` and
the tests that reference each key.

In `frontend/src/lib/strings.ts`, inside the `viewer:` block, after the existing `askOpenAnswer`:

```ts
		// The family's questions, on a story and on the Ask screen. §18: the headings say what
		// the list is for, and the empty states teach rather than reporting emptiness. There is
		// deliberately no reply control anywhere near these — a question is something the family
		// can see, not a thread (FUTURE-IDEAS item 5).
		familyQuestionsOnStory: 'What your family has asked about this',
		familyQuestionsWaiting: (name: string) => `Questions your family has already asked ${name}`,
		// Named rather than "Someone" wherever a name reached us; this is the fallback for a
		// question whose ack has not landed on this device yet.
		familyQuestionAsker: (name: string) => `${name} asked:`,
		familyQuestionAskerUnknown: 'Someone in your family asked:',
		familyQuestionWaiting: 'Waiting for an answer',
		familyQuestionAnswered: (name: string) => `${name} has answered this`,
		familyQuestionsNone: 'Nobody else has asked about this one yet.',
		familyQuestionsNoneWaiting: 'Nothing else is waiting right now.',
```

### Step 4 — The story page

**Model:** sonnet — a page section wired to a new reader, with an existing refresh pattern to copy.

In `frontend/src/routes/(viewer)/read/[id]/+page.svelte`:

- `let familyAsked = $state<FamilyQuestion[]>([]);`
- In the existing load effect, after `personId` is set, call
  `familyAsked = familyQuestions(await publicQuestionsAbout(db, found.id, auth?.person_id ?? null), writerName)`.
- Add an `engine.subscribe` effect that re-runs that read, matching
  `(journaler)/questions/+page.svelte`'s reasoning: a background sync can land another Viewer's
  question with no tap from this reader, and without it the list is whatever the mirror held at
  mount.
- After the `<ReactionSentences />` block and **before** the `ReactionBar` / Ask block, render:

```svelte
	{#if familyAsked.length > 0}
		<!-- Above Ask on purpose: seeing what has already been asked is what stops the fourth
			 identical question, and it only helps if it is read before the box is typed into.
			 Quiet styling — this is context, not the page's action (§3). -->
		<section class="no-print mt-8" data-testid="family-questions">
			<h2 class="text-xl font-semibold">{strings.viewer.familyQuestionsOnStory}</h2>
			<ul class="mt-3 flex flex-col gap-4">
				{#each familyAsked as question (question.id)}
					<li data-testid="family-question">
						<p class="text-neutral-600">
							{question.askerName
								? strings.viewer.familyQuestionAsker(question.askerName)
								: strings.viewer.familyQuestionAskerUnknown}
						</p>
						<p class="text-lg leading-relaxed">{question.text}</p>
						<p class="mt-1 text-neutral-600" data-testid="family-question-status">
							{question.status}
						</p>
					</li>
				{/each}
			</ul>
		</section>
	{/if}
```

No empty state on this page: a story nobody has asked about should look exactly as it does today
rather than growing a paragraph telling the reader so.

### Step 5 — The Ask page

**Model:** sonnet — the same wiring, with the journal picker as an extra dependency.

In `frontend/src/routes/(viewer)/ask/+page.svelte`:

- `let familyWaiting = $state<FamilyQuestion[]>([]);`
- Extend `refreshAsked(person)` to also read
  `publicQuestionsFor(db, journalId, person)` for the currently selected journal and map it
  through `familyQuestions(..., journal.journaler_display_name)`. It must re-run when `choose(id)`
  switches journals — the existing `refreshAsked` call sites plus a call inside `choose` cover it.
- Render the list **between** the composer section and the `<hr>` that precedes "Questions you have
  asked", so the order on screen is: ask → what the family already asked → what you asked.
  Heading `strings.viewer.familyQuestionsWaiting(journal.journaler_display_name)`,
  `data-testid="family-waiting"`, rows identical in shape to step 4's.
- Show `strings.viewer.familyQuestionsNoneWaiting` when the list is empty **and** the reader's own
  ask list is non-empty; otherwise render nothing, so a first-time reader meets one empty state
  (`asksEmpty`), not two.

### Step 6 — e2e

**Model:** sonnet — a multi-person Playwright journey; the storage-state juggling is the part
worth care.

Create `frontend/e2e/public-private-questions.spec.ts`, modelled on `frontend/e2e/multi-role.spec.ts`
and using the Steward helper in `frontend/e2e/steward.ts` to create the journal, an entry and two
Viewers with claim links. The journey:

1. Viewer A opens the shared story and asks a follow-up, leaving the audience on its default.
2. Viewer B opens the same story: `[data-testid="family-question"]` is present and contains A's
   name and A's words.
3. Viewer A asks a second question, switching `ask-visibility-private` first.
4. Viewer B reloads: still exactly one `family-question`.
5. The Journaler opens Questions: the private one carries `question-privacy-note`. They open it to
   write, the composer shows `answer-audience-notice`, and they save without touching the
   visibility control.
6. Viewer B's feed does not contain that entry; Viewer A's does.

### Step 7 — Docs

**Model:** haiku — prose edits to three known files, each with the exact change specified.

- `docs/FUTURE-IDEAS.md`: delete Tier-1 item **6** ("Public and private questions") in full and
  renumber Tier 1 and Tier 2/3 accordingly, exactly as commit `27c0195` did when it removed the
  shipped item 2. In its place, nothing — a shipped feature does not stay on a parking lot.
  Update the cross-reference in the surviving comments item (currently item 5) from "Related:
  item 5" wording as needed so it points at `plans/complete/` rather than at a removed number.
  **While in this file, also fix Tier-1 item 1** ("A Viewer promoted to Journaler later"): its
  "What remains is…" sentence is stale — that work shipped in
  `plans/complete/15 - multi-role-people/viewer-becomes-journaler/`. Replace the item with a
  one-line "Shipped — see …" note in the same style item 9 used before it was removed, or delete
  it and renumber, matching whichever convention the file's other shipped entries use.
- `docs/ARCHITECTURE.md`: in the Visibility resolution section, add a short subsection
  "Question visibility" stating the three ways a prompt is readable
  (`sync/service.py::_prompt_visible_to`), that `Prompt.visibility` is write-once and why, and
  that an answer to a private question starts shared with its asker
  (`journals/answer_audience.py`).
- `GLOSSARY.md`: add **Public question** and **Private question** entries in the existing entry
  style, each naming the term's exact code spelling (`PromptVisibility.public` / `.private`).

## Tests

Shared setup: `frontend/src/lib/sync/test-helpers.ts` (`freshDb`, `makePrompt` — already extended
in phase 2 to accept `visibility`); `frontend/src/lib/components/test-setup.ts`.

| Test name | Setup | Expected result |
|---|---|---|
| `publicQuestionsAbout returns only public rows for that entry` | Mirror holds: public on entry X, private on entry X, public on entry Y | One row — the public one on X |
| `publicQuestionsAbout excludes the reader's own` | Two public rows on X, one authored by the reader | One row, the other person's |
| `publicQuestionsAbout excludes tombstoned and template rows` | Mirror holds a public row with `is_deleted: 1` and one with `state: 'template'` | Neither returned |
| `publicQuestionsAbout excludes an authorless row` | A public row with `author_person_id: null` | Not returned — nobody asked it, so there is no family question to show |
| `publicQuestionsAbout is newest first` | Three public rows with distinct `created_at` | Descending order |
| `publicQuestionsFor scopes to one journal` | Public rows in two journals | Only the requested journal's |
| `familyQuestion says waiting for a pile question` | `makePrompt({ state: 'pile' })` | `status === strings.viewer.familyQuestionWaiting`; `answered === false` |
| `familyQuestion says answered without a link` | `makePrompt({ state: 'answered' })` | `status` contains the journaler's name; the shape carries no entry id at all |
| `familyQuestion falls back when no name reached us` | `author_display_name: null` | `askerName === null` so the page renders the unknown-asker line, never `'null'` |
| `the story page lists the family's public questions` | Mount `/read/[id]` with two public rows on that entry from another person | Two `[data-testid="family-question"]` nodes |
| `the story page renders nothing when nobody else asked` | Mount with only the reader's own public row | No `[data-testid="family-questions"]` section at all |
| `the story page's list sits above Ask` | Mount with one family question | `family-questions` precedes `viewer-entry-ask` in the DOM |
| `the story page refreshes on a sync tick` | Mount empty, then write a public row to the mirror and fire the engine subscription | One `family-question` appears with no navigation |
| `the ask page lists what the family is waiting on` | Mount `/ask` with two public rows in the selected journal | Two rows under `[data-testid="family-waiting"]` |
| `the ask page re-reads when the journal switcher changes` | Two journals with different public rows; switch the picker | The list becomes the new journal's |

Playwright: `frontend/e2e/public-private-questions.spec.ts` per step 6.

## Verification

```powershell
cd frontend; npm run test:unit
cd frontend; npm run check; npm run lint
cd frontend; npx playwright test e2e/public-private-questions.spec.ts
cd frontend; npx playwright test
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
```

Manual smoke test — the full feature, on a phone at 200% OS font scale: run the six-step manual
pass in `plans/public-private-questions/strategy-public-private-questions.md`'s End-to-End
Verification section.
