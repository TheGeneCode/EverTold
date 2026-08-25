# Plan: Public and Private Questions — Phase 2: The asker chooses

## Phase Context

Phase 2 of 5. Phase 1 gave `Prompt` a `visibility` column and taught the ask API and the sync
push op to accept it; every existing row is `private` and a new Viewer ask already defaults to
`public` server-side, but nothing on screen says so and no client sends a choice.

This phase puts the choice in the asker's hands on both Viewer composers, in plain words, and
carries it through the offline outbox so a question asked in airplane mode keeps the audience it
was asked with.

Run this after `public-private-questions-phase-01.md` is complete and all its tests pass. Read
`plans/public-private-questions/strategy-public-private-questions.md` for the decisions this
phase implements. Sized for one `/implement-plan` session; if a limit interrupts the run, just
re-run `/implement-plan` — it resumes from its checkpoint file.

## Context

A Viewer asks from two places: the Ask tab (`(viewer)/ask/+page.svelte`, free-standing or about
an entry named by `?about=`) and inline under a story (`(viewer)/read/[id]/+page.svelte`). Both
mount the same plain `PromptComposer` with `context={null}`. The choice belongs beside that box,
not behind a dialog: `docs/UX-PRINCIPLES.md` §3 forbids burying it and §13 forbids a modal.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Wire type mirroring `PromptOut` | `frontend/src/lib/api/prompts.ts` (`Prompt`, `PromptSource`, `PromptState`) |
| Mirror row + Dexie schema (current max version is `6`) | `frontend/src/lib/sync/db.ts` (`MirrorPrompt`, `EvertoldDb`) |
| Optimistic ask + outbox enqueue | `frontend/src/lib/sync/prompts.ts::askQuestion` (line ~140) |
| The plain composer both callers mount | `frontend/src/lib/components/PromptComposer.svelte` |
| Pure viewer-side display helper precedent | `frontend/src/lib/viewer/asks.ts` (`askStatusLabel`) + `asks.test.ts` |
| Central copy module | `frontend/src/lib/strings.ts` (`viewer:` block, line ~426) |
| Component test precedent | `frontend/src/lib/viewer/askPage.svelte.test.ts` |

## Approach

A new pure module `lib/viewer/askVisibility.ts` owns which sentence applies to which choice, so
the copy decision is unit-testable apart from any component — the same split `asks.ts` and
`entryDisplay.ts` already use. A new `AskVisibilityChoice.svelte` renders two radios at elder
size and is mounted directly under `PromptComposer` on both pages. `PromptComposer` itself is
**not** modified: it is also mounted by the Journaler's Questions screen and the Steward's admin
screen, and neither of those has an audience to choose.

The choice is component-local state that resets to `public` after each send, because a second
question is a fresh decision, not a continuation of the first.

## Implementation Steps

**Model profile:** 0 opus · 5 sonnet · 2 haiku — assumes `/implement-plan` runs on Sonnet.
No escalation needed: no step touches the sync mirror's read path, a migration, or a visibility
predicate.

### Step 1 — Wire type and mirror schema

**Model:** sonnet — a Dexie version bump is small but must not be got wrong; the additive pattern
is documented in the file.

In `frontend/src/lib/api/prompts.ts`:

```ts
/** Mirrors `PromptVisibility` in backend/src/evertold/models/prompt.py. */
export type PromptVisibility = 'public' | 'private';
```

and add to `interface Prompt`, immediately after `state`:

```ts
	/**
	 * Who else may see this question. `private` is the server's column default, so every
	 * reservoir draw and every Journaler- or Steward-composed question carries it; only a
	 * Viewer's own ask is ever `public`. Write-once — no client op changes it.
	 */
	visibility: PromptVisibility;
```

In `frontend/src/lib/sync/db.ts`, add a seventh version after `this.version(6)`:

```ts
		// Additive index change, same reasoning as version(2) and version(3): earlier versions
		// are left untouched and no upgrade function is needed — Dexie re-indexes existing rows
		// against the new key path, and a row written before phase 1 simply has no `visibility`
		// to index, which is correct (it is not public).
		//
		// `[journal_id+visibility]` and `[about_entry_id+visibility]` are what phase 5's two
		// readers query on; without them, "the public questions on this story" would be a full
		// table scan on every render of a reading screen.
		this.version(7).stores({
			prompts:
				'id, journal_id, state, is_deleted, offered_at, position, visibility, about_entry_id, [journal_id+visibility], [about_entry_id+visibility]'
		});
```

`MirrorPrompt` needs no change — it extends `Prompt`.

### Step 2 — `askQuestion` carries the choice

**Model:** sonnet — a single well-specified function change with an outbox payload that must match
the server's key exactly.

In `frontend/src/lib/sync/prompts.ts::askQuestion`, add a fifth parameter and thread it through:

```ts
export async function askQuestion(
	journalId: string,
	personId: string,
	text: string,
	aboutEntryId: string | null = null,
	visibility: PromptVisibility = 'public'
): Promise<MirrorPrompt> {
```

- import `type PromptVisibility` from `$lib/api/prompts`;
- set `visibility` on the optimistic `created` row (it is the value the server will confirm, so
  the mirror is right from the first keystroke, offline included);
- add `visibility` to the enqueued payload:
  `payload: { journal_id: journalId, text, about_entry_id: aboutEntryId, visibility }`.

The default matches `ViewerAskIn.visibility` on the server, so an existing caller that has not yet
been updated behaves identically to the REST route.

### Step 3 — The copy, and the pure chooser

**Model:** haiku — pure string selection with a named unit test; a mistake is caught by
`askVisibility.test.ts`.

In `frontend/src/lib/strings.ts`, inside the existing `viewer:` block, after `askSent`:

```ts
		// The audience control under the ask box. Deliberately says what *happens*, not what the
		// setting is called: "public"/"private" are our words, not a family's. §18.
		askWhoHeading: 'Who can see this question?',
		askWhoPublic: 'Everyone who reads this journal',
		askWhoPublicHint:
			'They will see the question, so nobody has to wonder whether it was already asked.',
		askWhoPrivate: (name: string) => `Just ${name} and you`,
		askWhoPrivateHint: (name: string) =>
			`Nobody else will see it, and ${name} will be told the answer is meant for you alone.`,
```

Create `frontend/src/lib/viewer/askVisibility.ts`:

```ts
import type { PromptVisibility } from '$lib/api/prompts';
import { strings } from '$lib/strings';

/**
 * The asker's audience control, as copy.
 *
 * Same shape as `viewer/asks.ts` and `journaler/entryDisplay.ts`: this module chooses which
 * sentence applies, it never authors one. Every string lives in `strings.ts`.
 */

export interface AskVisibilityOption {
	value: PromptVisibility;
	label: string;
	hint: string;
}

/**
 * Both options, public first.
 *
 * Public leads because it is the default and because it is the one that makes the family's
 * questions visible to each other — the reason this control exists. Private is the deliberate
 * second choice, and its copy names the Journaler rather than saying "private", so the reader
 * knows exactly who is on the other side of it.
 */
export function askVisibilityOptions(journalerName: string): AskVisibilityOption[] {
	return [
		{
			value: 'public',
			label: strings.viewer.askWhoPublic,
			hint: strings.viewer.askWhoPublicHint
		},
		{
			value: 'private',
			label: strings.viewer.askWhoPrivate(journalerName),
			hint: strings.viewer.askWhoPrivateHint(journalerName)
		}
	];
}
```

### Step 4 — `AskVisibilityChoice.svelte`

**Model:** sonnet — a new component, but modelled directly on the radio group already inside
`VisibilityOverride.svelte`'s dialog.

Create `frontend/src/lib/components/AskVisibilityChoice.svelte`:

- Props: `{ value, journalerName, onchange }: { value: PromptVisibility; journalerName: string;
  onchange: (next: PromptVisibility) => void }`.
- Renders a `<fieldset>` with a `<legend>` of `strings.viewer.askWhoHeading`, then one
  `<label class="flex min-h-touch items-start gap-3">` per option from `askVisibilityOptions`,
  each containing a `<input type="radio" name="ask-visibility">` whose `checked` is
  `option.value === value` and whose `onchange` calls `onchange(option.value)`.
- The hint renders as a `<span class="block text-neutral-600">` under the label text — visible
  copy, not a `title` or `aria-describedby` only, per §18.
- `data-testid="ask-visibility"` on the fieldset and `data-testid={`ask-visibility-${option.value}`}`
  on each radio.
- A leading comment explaining why this is a separate component rather than a `PromptComposer`
  prop: `PromptComposer` is also mounted by the Journaler's Questions screen and the Steward's
  admin screen, and neither of those is choosing an audience.

Touch targets are `min-h-touch` (≥48px) per `docs/UX-PRINCIPLES.md` §4; do not shrink them to fit
two options on one line.

### Step 5 — Mount it on the Ask page

**Model:** sonnet — a page edit with an existing send path to thread state through.

In `frontend/src/routes/(viewer)/ask/+page.svelte`:

- `let askVisibility = $state<PromptVisibility>('public');`
- Render `<AskVisibilityChoice value={askVisibility} journalerName={journal.journaler_display_name}
  onchange={(next) => (askVisibility = next)} />` **directly under** the `<PromptComposer />`
  inside the same `<section>`, above the `{#if sent}` status line.
- `send()` passes it: `await askQuestion(target, person, text, about?.id ?? null, askVisibility);`
  then `askVisibility = 'public';` after the send, with the comment: `// A second question is a
  fresh decision, not a continuation of the first.`

### Step 6 — Mount it on the story page

**Model:** sonnet — the same wiring against the follow-up disclosure.

In `frontend/src/routes/(viewer)/read/[id]/+page.svelte`:

- `let askVisibility = $state<PromptVisibility>('public');`
- Inside the `{#if asking}` `<section data-testid="viewer-followup-section">`, render
  `<AskVisibilityChoice value={askVisibility} journalerName={writerName}
  onchange={(next) => (askVisibility = next)} />` under the `<PromptComposer />`.
- `ask()` passes it:
  `await askQuestion(current.journal_id, person, text, current.id, askVisibility);`
  then resets to `'public'` for the same reason. The composer here deliberately stays open after
  a send (existing comment), so the reset is what stops the second question silently inheriting
  the first one's privacy.

### Step 7 — Tests

**Model:** haiku — bodies transcribed from the Tests table, verified by Vitest and `npm run check`.

Create `frontend/src/lib/viewer/askVisibility.test.ts` and
`frontend/src/lib/components/askVisibilityChoice.svelte.test.ts`, and extend
`frontend/src/lib/viewer/askPage.svelte.test.ts` and `frontend/src/lib/sync/prompts` unit
coverage per the Tests table. Follow the mocking style already in `askPage.svelte.test.ts`.

## Tests

Shared setup: `frontend/src/lib/components/test-setup.ts`; Dexie fixtures from
`frontend/src/lib/sync/test-helpers.ts` (`freshDb`, `makePrompt` — extend `makePrompt` to accept
`visibility`, defaulting `'private'` so existing callers are unchanged).

| Test name | Setup | Expected result |
|---|---|---|
| `askVisibilityOptions puts public first` | `askVisibilityOptions('Ruth')` | `[0].value === 'public'`, `[1].value === 'private'` |
| `the private option names the journaler` | `askVisibilityOptions('Ruth')` | `[1].label` and `[1].hint` both contain `'Ruth'`; neither contains the word `'private'` |
| `the choice renders two radios at touch size` | Mount `AskVisibilityChoice` with `value='public'` | Two `[data-testid^="ask-visibility-"]` radios; the `public` one is checked |
| `picking private calls onchange once` | Mount, click `ask-visibility-private` | `onchange` called once with `'private'`; the component does not mutate `value` itself |
| `askQuestion mirrors the chosen visibility` | `askQuestion(j, p, 'text', null, 'private')` against `freshDb()` | The mirrored row's `visibility === 'private'` before any sync |
| `askQuestion enqueues the visibility` | Same | The outbox row's payload contains `visibility: 'private'` alongside `journal_id`, `text`, `about_entry_id` |
| `askQuestion defaults to public` | `askQuestion(j, p, 'text')` | Mirror row and payload both `'public'` |
| `the ask page sends the chosen visibility` | Mount `/ask`, pick private, submit the composer | `askQuestion` called with `'private'` as its fifth argument |
| `the choice resets after a send` | Same, then inspect the radio group | `ask-visibility-public` is checked again |
| `the story page sends the chosen visibility` | Mount `/read/[id]`, open Ask, pick private, submit | `askQuestion` called with the entry id and `'private'` |
| `the story page resets between follow-ups` | Same, then send a second question without touching the control | Second `askQuestion` call is `'public'` |

## Verification

```powershell
cd frontend; npm run test:unit
cd frontend; npm run check
cd frontend; npm run lint
```

Manual smoke test: `cd frontend; npm run dev`, sign in as a Viewer, open a shared story, tap Ask.
The audience control is visible under the box without scrolling at 200% font scale on a 390px
viewport, both options are tappable, and the private option names the Journaler.
