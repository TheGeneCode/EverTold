# Plan: A Question Is Waiting — Phase 3: The Questions badge

## Phase Context

Phase 3 of 3. Phase 1 records the `asked` notification and phase 2 mails it. What the elder
still has no way to see, on the screen they actually open, is that anything is waiting: the
Journaler's Questions tab (`frontend/src/routes/(journaler)/+layout.svelte:186-208`) carries no
count, so a family question sits in the pile looking exactly like an empty pile.

This phase puts a count on `tab-questions`, derived from the client mirror so it is right with
no signal and clears itself the moment the elder answers or skips.

Run this after `question-waiting-phase-01.md`. It does not depend on phase 2.
Strategy index: `plans/question-waiting/strategy-question-waiting.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The tab to badge, and why a sixth tab is not an option | `frontend/src/routes/(journaler)/+layout.svelte:186-208` and the comment at lines 77-80 |
| The tab bar measures itself; a fixed reservation cannot be right at two font scales | `frontend/src/lib/shell/bottomBar.ts` and `docs/UX-AUDIT.md` finding #2 (blocker) |
| Mirror reads for the pile and the offered question | `frontend/src/lib/sync/mirror.ts:258` (`pilePrompts`), `:271` (`offeredPrompt`) |
| Their re-exports | `frontend/src/lib/sync/prompts.ts:18` (`listPile`), `:22` (`getOffered`) |
| The `ownJournalId()` + `engine.subscribe()` refresh pattern to copy | `frontend/src/routes/(journaler)/questions/+page.svelte:44-67` |
| Cached identity for an offline boot | `frontend/src/lib/sync/session.ts::readAuth` (`person_id`, `journal_id`) |
| The mirrored prompt shape (`author_person_id`, `state`, `is_deleted`) | `frontend/src/lib/sync/db.ts::MirrorPrompt`, `frontend/src/lib/api/prompts.ts::Prompt` |
| The existing bell count's markup, for visual consistency | `frontend/src/lib/components/NotificationBell.svelte:109-116` |
| Shell test module to extend | `frontend/src/lib/journaler/journalerShell.svelte.test.ts` |
| Elder-UX constraints on badges and tab labels | `docs/UX-PRINCIPLES.md` §8 (worded tabs, no icon-only), §10 (chrome does not appear and disappear), §19 |

## Approach

The count comes from the **mirror**, not from `/notifications`. Three reasons, in order of
weight:

1. `/notifications` is online-only by deliberate design — "a cached bell would be a cached
   permission decision" (`NotificationBell.svelte`'s own docstring). The Questions tab is the
   elder's map of what is waiting and it must be honest on a kitchen-table iPad with no signal.
2. A derived count needs no read-state. There is nothing to mark, nothing to sync, and the
   badge cannot get stuck showing 2 after the elder has dealt with both — it clears because the
   prompts left the waiting states, which the mirror already knows.
3. The pile is already mirrored with `author_person_id` and `author_display_name` (the pile
   renders "From Ruth" from them), so this is a filter over data on the device, not a new
   payload.

Because the badge and the `asked` notification are derived from the same underlying fact by two
different routes, they cannot disagree in a way anybody sees: the Journaler has no bell (that
was the phase-0 decision — see the strategy index), so the badge is the only Journaler-facing
surface.

The count is announced, not just drawn. A bare number beside a word is invisible to a screen
reader as anything meaningful, so the badge carries a `<span class="sr-only">` with the full
sentence and the numeral itself is `aria-hidden` — the same shape the codebase already uses for
decorative SVGs beside worded labels.

Considered and rejected: a dot rather than a number (an elder cannot tell one waiting question
from six, and §8's "worded, not icon-only" rule is the same instinct); putting the count on
Home's `TodaysQuestion` card instead (that card is about *one* question the app is offering,
which is a different promise); polling `/notifications` from the layout (a request on every
navigation, for a number the device already holds).

## Implementation Steps

### Step 1 — The pure count

**Model:** sonnet — small and pure, but the filter *is* the feature; every clause is a case in
the Tests table.

Create `frontend/src/lib/journaler/questionsBadge.ts`:

```ts
import type { MirrorPrompt } from '$lib/sync/db';

/**
 * How many questions from the family are still waiting for this writer.
 *
 * Derived from the mirror rather than from `/notifications`, deliberately. Three reasons:
 * the notification list is online-only by design (a cached bell would be a cached permission
 * decision), a derived count needs no read-state and so can never get stuck, and the pile is
 * already on the device with `author_person_id` on every row — the tab must be honest with no
 * signal, because the kitchen-table iPad is where it is read.
 *
 * "From the family" means somebody *else* asked. A question the writer composed for themselves
 * is not news to them, which is the same guard `notifications/service.py::record_question`
 * applies server-side; the two must agree or the badge and the email would tell different
 * stories about the same pile.
 *
 * Reservoir questions (`author_person_id === null`) are excluded for the same reason: nobody
 * asked, the app offered, and there is no person waiting on an answer.
 *
 * Fan-out children (`parent_prompt_id` set) are excluded to match `record_question` — one
 * deliberate Steward action should not read as six people waiting.
 */
export function waitingQuestionCount(
	prompts: MirrorPrompt[],
	ownPersonId: string | null
): number {
	return prompts.filter(
		(prompt) =>
			prompt.is_deleted === 0 &&
			prompt.author_person_id !== null &&
			prompt.author_person_id !== ownPersonId &&
			prompt.parent_prompt_id === null &&
			// `snoozed` counts: the elder pushed it back, they did not deal with it. `answered`,
			// `skipped` and `template` do not — which is what makes the badge clear itself with
			// nothing to mark read.
			(prompt.state === 'pile' || prompt.state === 'snoozed' || prompt.state === 'offered')
	).length;
}
```

### Step 2 — Copy

**Model:** haiku — two strings; `strings.copy.test.ts` and `strings.hardcoded.test.ts` verify.

Modify `frontend/src/lib/strings.ts`, inside `journaler:`:

```ts
		questionsWaiting: (count: number) =>
			count === 1 ? '1 question from your family is waiting' : `${count} questions from your family are waiting`,
```

### Step 3 — The badge in the shell

**Model:** sonnet — new state and an `engine.subscribe` effect in the layout, copying the
questions page's own refresh pattern; the markup is specified in full.

Modify `frontend/src/routes/(journaler)/+layout.svelte`.

1. Imports — add:

```ts
	import { waitingQuestionCount } from '$lib/journaler/questionsBadge';
	import { engine } from '$lib/sync/engine';
	import { getOffered, listPile } from '$lib/sync/prompts';
```

2. State, beside `hasGrants`:

```ts
	/**
	 * How many questions from the family are waiting. Mirror-derived, so it is right on an
	 * offline boot and clears itself when the elder answers or skips — there is no read-state
	 * to mark and nothing to get stuck.
	 */
	let waiting = $state(0);
	let ownPersonId: string | null = null;
	let ownJournal: string | null = null;
```

3. In `onMount`, extend the existing `readAuth` call and kick off a first count:

```ts
		void readAuth(db).then((auth) => {
			hasGrants = auth?.has_grants ?? false;
			ownPersonId = auth?.person_id ?? null;
			ownJournal = auth?.journal_id ?? null;
			return refreshWaiting();
		});
```

4. Add the refresh function and the subscription, modelled on
   `routes/(journaler)/questions/+page.svelte`:

```ts
	async function refreshWaiting(): Promise<void> {
		const journalId = ownJournal;
		if (journalId === null) return;
		const [pile, offered] = await Promise.all([listPile(journalId), getOffered(journalId)]);
		waiting = waitingQuestionCount(offered ? [...pile, offered] : pile, ownPersonId);
	}

	// A background sync can land a question with no tap from the writer — a granddaughter
	// asking while the app is open, or the first pull after a claim. Without this the badge
	// would be whatever the mirror held at mount and would never correct itself, which is the
	// same reason the Questions page and `TodaysQuestion` both subscribe.
	$effect(() =>
		engine.subscribe(() => {
			void refreshWaiting();
		})
	);
```

`listPile` excludes `offered` by design (the current question is surfaced separately), so the
offered one is folded in explicitly — a family question that the cadence has just put in front
of the elder is still a family question waiting.

5. In the Questions tab anchor (line 186), add the badge inside the existing `<span>` block,
   after the label:

```svelte
					<span class="break-words">{strings.journaler.tabQuestions}</span>
					{#if waiting > 0}
						<!-- Worded for a screen reader, numeric for the eye. A bare numeral beside a
							 word is meaningless when read aloud, and §8's "worded, not icon-only"
							 rule is the same instinct. `aria-hidden` on the numeral so the count is
							 announced once, not twice. -->
						<span
							class="rounded-full bg-neutral-900 px-2 py-0.5 text-base text-white"
							aria-hidden="true"
							data-testid="questions-badge"
						>
							{waiting}
						</span>
						<span class="sr-only">{strings.journaler.questionsWaiting(waiting)}</span>
					{/if}
```

The badge is inside the tab's existing flex column and adds a row to that tab, so the bar's own
`ResizeObserver` (`lib/shell/bottomBar.ts`) republishes `--bottom-bar` and `<main>`'s padding
follows — no constant to update. **Verify this at 200% font scale before considering the step
done**: that reservation is exactly what `docs/UX-AUDIT.md` finding #2 (a blocker) was about.

6. Confirm `sr-only` exists in `frontend/src/routes/layout.css` or as a Tailwind utility; if
   not, add the standard clip-rect class there.

### Step 4 — Tests

**Model:** haiku for the unit tables below; **sonnet** for the e2e spec, which drives two
browser contexts through a question and an answer.

Create `frontend/src/lib/journaler/questionsBadge.test.ts`; extend
`frontend/src/lib/journaler/journalerShell.svelte.test.ts`; create
`frontend/e2e/question-waiting.spec.ts`.

## Tests

Vitest, per `frontend/src/lib/journaler/*.test.ts`; use that directory's existing
`makePrompt` helper (or `frontend/src/lib/sync/mirror.test.ts`'s) for fixtures.

| Test name | Setup | Expected result |
|---|---|---|
| `counts a family question in the pile` | One prompt, `author_person_id: 'ruth'`, state `pile` | `1` |
| `counts a snoozed family question` | state `snoozed` | `1` — the elder pushed it back, they did not deal with it |
| `counts the offered one when it came from family` | state `offered`, family author | `1` |
| `does not count the writer's own question` | `author_person_id` equals `ownPersonId` | `0` |
| `does not count a reservoir draw` | `author_person_id: null` | `0` |
| `does not count a fan-out child` | `parent_prompt_id: 'tmpl'` | `0` |
| `does not count an answered question` | state `answered` | `0` |
| `does not count a skipped question` | state `skipped` | `0` |
| `does not count a template row` | state `template` | `0` |
| `does not count a retired question` | `is_deleted: 1` | `0` |
| `counts several` | Three family questions across `pile`, `snoozed`, `offered` | `3` |
| `treats a null ownPersonId as "not me"` | `ownPersonId: null`, one authored question | `1` — a session with no cached person id must over-count rather than hide a waiting question |
| `shell renders no badge at zero` | Mirror holds only reservoir prompts | No `questions-badge` element |
| `shell renders the count` | Mirror holds two family questions | `questions-badge` reads `2`; the `sr-only` sentence is present exactly once |
| `shell badge updates on a sync tick` | Mount with one, then a mirror write plus an `engine` notification | Badge goes `1` → `2` without a navigation |
| `shell badge is unaffected for a Viewer` | `readAuth` resolves `journal_id: null` | No badge, no crash, no mirror query |

Playwright (`frontend/e2e/question-waiting.spec.ts`):

| Test name | Setup | Expected result |
|---|---|---|
| `a question from family badges the Questions tab` | Journaler + Viewer with a grant; Viewer asks a question; Journaler's app syncs | `questions-badge` reads `1` |
| `answering clears the badge` | Journaler answers that question | The badge disappears with no further request |
| `the badge survives an offline relaunch` | After the first case, go offline and reload | `questions-badge` still reads `1` — the mirror-derived guarantee |
| `the tab bar still fits at 200% font scale` | 390px viewport, root font scaled ×2 | Every tab is reachable and `--bottom-bar` still reserves the bar's full height (the `UX-AUDIT.md` finding #2 regression) |

## Verification

```powershell
cd frontend; npm run lint
cd frontend; npm run check
cd frontend; npm run test:unit -- src/lib/journaler
cd frontend; npx playwright test e2e/question-waiting.spec.ts e2e/journaler-prompts.spec.ts e2e/offline.spec.ts e2e/a11y.spec.ts e2e/ux-rules.spec.ts
cd backend; uv run pytest tests/test_notifications_asked.py -q
```

`a11y.spec.ts` and `ux-rules.spec.ts` are not optional here: this adds content inside a fixed
bottom-bar tab, which is the element with a blocker-severity finding already against it.

Then update `docs/FUTURE-IDEAS.md`: strike Tier 1 item 3, and note under item 8 (web push) that
the `asked` notification kind it would carry now exists.
