# Plan: Ask edit/withdraw — the Ask screen

## Phase Context
Phase 2 of 2 (index: `plans/ask-edit-withdraw/strategy-ask-edit-withdraw.md`). Phase 1 added the
server half. Two prompt sync verbs now exist: `update` with payload `{text: string}` rewords a
question, and `withdraw` with payload `{withdrawn: boolean}` takes it back or undoes that. Both
are applied only for the question's author and only while `state !== 'answered'`, otherwise the
op comes back `rejected`. This phase adds the client: mirror + outbox functions and the "Questions
you have asked" row controls on the Viewer's Ask screen.
Run after `ask-edit-withdraw-phase-01.md` is complete and green. Sized for one `/implement-plan`
session; if interrupted, re-run `/implement-plan` and it resumes from its checkpoint.

## Context
On `/ask`, every waiting question in "Questions you have asked" gets a **Change this question**
button. It opens an inline edit box prefilled with the asker's words: **Save the change**, **Keep it
as it was**, and further down, **Remove this question**. Removing shows "Your question was
removed." with **Undo**. Answered rows show neither control. Everything is offline-capable:
optimistic mirror write + outbox op, the same as asking.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Optimistic write + enqueue pattern | `frontend/src/lib/sync/prompts.ts::askQuestion`, `retirePrompt` (L145-220) |
| Outbox + coalescing rules | `frontend/src/lib/sync/outbox.ts::enqueue` (same `[entity+entity_id+action]` coalesces in place, keeps queue position) |
| Outbox verb union | `frontend/src/lib/sync/db.ts::OutboxAction` (L78-91) |
| Mirror row + tombstone derivation | `db.ts::toMirrorPrompt` (`is_deleted` from `deleted_at`), `mirror.ts::putPrompt`, `myAsks` |
| Ask status | `frontend/src/lib/viewer/asks.ts::AskStatus`, `AskListItem`, `askStatus`, `mergeAsks` |
| Text box | `frontend/src/lib/components/PromptComposer.svelte` (`data-primary` submit, 280 max, never blanks words on failure) |
| Screen | `frontend/src/routes/(viewer)/ask/+page.svelte` (row markup L239-262, `refreshAsked`, `send`) |
| Copy | `frontend/src/lib/strings.ts` → `strings.viewer` (ask block L517-540) |
| Unit test helpers | `frontend/src/lib/sync/test-helpers.ts::makePrompt`; `askPage.svelte.test.ts::seedViewer`, `seedAsked`, `VIEWER`, `MARY` |
| E2E helpers | `frontend/e2e/viewer.ts::aFamily`, `answerPileQuestion`, `reloadUntil`; `frontend/e2e/viewer-family-loop.spec.ts` |

## Approach
Two new sync functions sit beside `askQuestion`. `editAsk` enqueues `update`; repeat edits
coalesce and the newest text wins. `setAskWithdrawn(prompt, withdrawn)` enqueues `withdraw`,
one desired-state verb, so remove → undo → remove coalesces to `{withdrawn: true}` instead of
misordering. It takes the **row**, not an id, because a pull may already have deleted a
withdrawn question out of the mirror by the time Undo is tapped. Whether a row can change is
`canChangeAsk(item) := item.status.kind === 'waiting'`, the client twin of the server's
`authoring.is_locked`. It uses the merged status, so a server-resolved answer locks the row even
before the mirror hears about it. The row UI moves into a new `AskRow.svelte` so the page stays
small, and it reuses `PromptComposer` for the edit box through two new props: `initialText`, and
`primary={false}` so the screen keeps exactly one `[data-primary]` (UX §7). Removal is undone,
not confirmed, and lives one level down inside "Change", never beside Save (UX §12). Rejected
alternatives: a separate edit form component (it would duplicate the 280 limit and the failure
handling); a confirm dialog for removal (UX §12).

## Implementation Steps
**Model profile:** 0 opus · 7 sonnet · 0 haiku

### Step 1 — Outbox verb + sync functions
**Model:** sonnet — follows `askQuestion`/`retirePrompt` exactly.
- `C:\Users\localuser\dev\evertold\frontend\src\lib\sync\db.ts`: add `| 'withdraw'` to `OutboxAction`
  after `'retire'`.
- `C:\Users\localuser\dev\evertold\frontend\src\lib\sync\prompts.ts`: append after `askQuestion`:
```ts
/**
 * Reword a question this person asked. The server refuses it once answered
 * (prompts/authoring.py); a refused edit is corrected by the next pull, which carries the
 * answered row. `rendered_text` mirrors the typed words until the push ack brings the
 * server's render — same reasoning as `askQuestion`. Repeat edits coalesce (newest wins).
 */
export async function editAsk(promptId: string, text: string): Promise<MirrorPrompt> {
	const current = await requirePrompt(promptId);
	const updated: MirrorPrompt = { ...current, template_text: text, rendered_text: text };
	await putPrompt(db, updated);
	await enqueue(db, { entity: 'prompt', entity_id: promptId, action: 'update', payload: { text } });
	void engine.syncNow();
	return updated;
}

/**
 * Take a question back, or undo that. One verb carrying the desired state (the reaction `set`
 * pattern): the outbox coalesces same-action ops *in place*, so a withdraw/restore pair would
 * push remove → undo → remove as (withdraw, restore) and end up restored.
 *
 * Takes the row rather than an id: a pull may already have tombstoned a withdrawn question out
 * of the mirror by the time Undo is tapped, and the row the screen still holds puts it back.
 */
export async function setAskWithdrawn(
	prompt: MirrorPrompt,
	withdrawn: boolean
): Promise<MirrorPrompt> {
	const updated: MirrorPrompt = {
		...prompt,
		deleted_at: withdrawn ? new Date().toISOString() : null,
		is_deleted: withdrawn ? 1 : 0
	};
	await putPrompt(db, updated);
	await enqueue(db, {
		entity: 'prompt',
		entity_id: prompt.id,
		action: 'withdraw',
		payload: { withdrawn }
	});
	void engine.syncNow();
	return updated;
}
```
- Update the module docstring's first paragraph to say Viewers also write here (`askQuestion`,
  `editAsk`, `setAskWithdrawn`).

### Step 2 — `canChangeAsk`
**Model:** sonnet — one pure function.
`C:\Users\localuser\dev\evertold\frontend\src\lib\viewer\asks.ts`, after `askStatusLabel`:
```ts
/**
 * Whether the asker may still reword or remove this question. The client twin of the server's
 * `prompts/authoring.py::is_locked`: only a waiting question can change. Reads the merged
 * status, not `prompt.state`, so an answer the server has resolved locks the row even before
 * this device's mirror has pulled it.
 */
export function canChangeAsk(item: AskListItem): boolean {
	return item.status.kind === 'waiting';
}
```

### Step 3 — Copy
**Model:** sonnet — small strings edit.
`C:\Users\localuser\dev\evertold\frontend\src\lib\strings.ts`, in `strings.viewer` right after
`askOpenAnswer`:
```ts
		// Changing or taking back a question — only while it waits (prompts/authoring.py locks it
		// once answered). §12: removing lives one level down inside "Change", never beside Save,
		// and is undone rather than confirmed.
		askChange: 'Change this question',
		askChangeLabel: 'Your question',
		askChangeSave: 'Save the change',
		askChangeKeep: 'Keep it as it was',
		askRemove: 'Remove this question',
		askRemoved: 'Your question was removed.',
		askRemoveUndo: 'Undo',
```

### Step 4 — `PromptComposer` props: `initialText`, `primary`
**Model:** sonnet — two optional props with defaults that keep every current caller unchanged.
`C:\Users\localuser\dev\evertold\frontend\src\lib\components\PromptComposer.svelte`:
- `import { tick, untrack } from 'svelte';`
- Add to the props destructure: `initialText = ''` and `primary = true`, typed
  `initialText?: string;` (doc: "Prefills the box, e.g. rewording an existing question.") and
  `primary?: boolean;` (doc: "False when another composer on the screen already owns the one
  primary action (UX §7), e.g. the Ask screen's inline edit.").
- `let text = $state(untrack(() => initialText));`. `untrack` makes it explicit that this seeds
  the state once and is not a binding, which keeps svelte-check at 0 warnings.
- On the submit button, replace the bare `data-primary` with
  `data-primary={primary ? '' : undefined}`.
- Update the component docstring: a third caller rewords an Ask on the Viewer's Ask screen.

### Step 5 — New `AskRow.svelte`
**Model:** sonnet — new component on the page's existing markup.
Create `C:\Users\localuser\dev\evertold\frontend\src\lib\components\AskRow.svelte`:
- Props: `item: AskListItem`, `onchange: (text: string) => Promise<unknown>`,
  `onremove: () => Promise<unknown>`.
- State: `let editing = $state(false);` and
  `const open = $derived(editing && canChangeAsk(item));`. If an answer lands while the box
  is open (the page's engine subscription re-merges), the box closes and the row reads
  "answered". The server would refuse the save anyway.
- Renders the whole `<li class="rounded-2xl border border-neutral-300 p-4" data-testid="ask-row">`.
  Move the existing text / status / "Read the answer" markup from `+page.svelte` L242-259 here
  unchanged (keep testids `ask-row-text`, `ask-row-status`, `ask-row-open`, and their comments).
- When `canChangeAsk(item) && !open`: a secondary button
  `class="mt-3 min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"`
  `data-testid="ask-row-change"` → `editing = true`, labelled `strings.viewer.askChange`.
- When `open`:
  - `<PromptComposer onsubmit={save} context={null} initialText={item.prompt.template_text}
    label={strings.viewer.askChangeLabel} submitLabel={strings.viewer.askChangeSave}
    primary={false} testId="ask-row-edit" />`. Prefill `template_text`, the words the asker
    typed, not the server's render.
  - Secondary button `data-testid="ask-row-keep"` (same classes) → `editing = false`, labelled
    `strings.viewer.askChangeKeep`.
  - `<div class="mt-6 border-t border-neutral-300 pt-4">` containing a secondary button
    `data-testid="ask-row-remove"` labelled `strings.viewer.askRemove` → `void onremove()`.
- `async function save(text: string): Promise<void> { await onchange(text); editing = false; }`.
  If it throws, PromptComposer keeps the words and shows its failure line; `editing` stays true.
- Every button ≥48px (`min-h-touch`) so the `ux-rules` sweep stays green.

### Step 6 — Ask screen wiring
**Model:** sonnet — wiring onto the page's existing `send`/`refreshAsked` pattern.
`C:\Users\localuser\dev\evertold\frontend\src\routes\(viewer)\ask\+page.svelte`:
- Imports: `AskRow` from `$lib/components/AskRow.svelte`; `editAsk, setAskWithdrawn` added to the
  `$lib/sync/prompts` import; `type MirrorPrompt` added to the `$lib/sync/db` import.
- State: `let removed = $state<MirrorPrompt | null>(null);`. The last question taken back,
  held so Undo still works after a pull has tombstoned it out of the mirror.
- Handlers:
```ts
	async function change(prompt: MirrorPrompt, text: string): Promise<void> {
		const person = personId;
		if (person === null) return;
		await editAsk(prompt.id, text);
		await refreshAsked(person);
	}

	async function remove(prompt: MirrorPrompt): Promise<void> {
		const person = personId;
		if (person === null) return;
		removed = await setAskWithdrawn(prompt, true);
		await refreshAsked(person);
	}

	async function undoRemove(): Promise<void> {
		const person = personId;
		const target = removed;
		if (person === null || target === null) return;
		removed = null;
		await setAskWithdrawn(target, false);
		await refreshAsked(person);
	}
```
- In `send`, set `removed = null` after the ask (a new question is a fresh decision).
- In the "Questions you have asked" section, directly under the `<h2>` and **before**
  `{#if asked.length === 0}` (removing the last question must still offer Undo):
```svelte
		{#if removed}
			<p class="mt-3 text-lg" role="status" data-testid="ask-removed">
				{strings.viewer.askRemoved}
				<button
					class="ml-2 inline-flex min-h-touch items-center underline"
					onclick={undoRemove}
					data-testid="ask-removed-undo">{strings.viewer.askRemoveUndo}</button
				>
			</p>
		{/if}
```
- Replace the `<li>…</li>` body inside `{#each asked as item (item.prompt.id)}` with
  `<AskRow {item} onchange={(text) => change(item.prompt, text)} onremove={() => remove(item.prompt)} />`.
- Extend the page docstring: waiting rows can be reworded or removed (with Undo) until answered.

### Step 7 — Unit tests
**Model:** sonnet — from the Tests table. `QA mode: wiring` for the qa-boundary-tester
handoff; the highest-risk areas are outbox coalescing of `withdraw` and the one-primary rule
while editing.
Files: `frontend/src/lib/sync/viewerAsks.test.ts`, `frontend/src/lib/viewer/asks.test.ts`,
`frontend/src/lib/components/PromptComposer.svelte.test.ts`,
`frontend/src/lib/viewer/askPage.svelte.test.ts` (new `describe('changing a question you asked')`
using `seedViewer`/`seedAsked`).

### Step 8 — E2E join
**Model:** sonnet — one spec on the existing family-loop helpers.
Append to `C:\Users\localuser\dev\evertold\frontend\e2e\viewer-family-loop.spec.ts` a
`test('an asker can change a question until it is answered', …)` with `test.slow()`, following
the file's waiting rules (UI signals and `reloadUntil`, never `waitForTimeout`; all copy from
`strings`):
1. `aFamily(browser, page, 'Reword')`. Ruth goes to `/ask`, types into
   `ask-composer-text`, clicks `ask-composer-submit`.
2. On her `ask-row`: `ask-row-change` → fill `ask-row-edit-text` with a reworded question →
   `ask-row-edit-submit`. The row text shows the new wording.
3. Ruth asks a second question, opens Change, and clicks `ask-row-remove`; `ask-removed` shows;
   it stays removed (no Undo clicked).
4. Mary: `reloadUntil(mary.page, '/questions', …)` finds the **reworded** text; the original
   wording and the removed question have count 0 on that page.
5. `answerPileQuestion(mary.page, reworded, title, body)`.
6. Ruth: `reloadUntil(reader, '/ask', …)` until that row's `ask-row-status` reads
   `strings.viewer.askAnswered(maryName)`; then `ask-row-change` has count 0 in that row.

## Tests
Shared helpers: `frontend/src/lib/sync/test-helpers.ts` (`makePrompt`), the page test's
`seedViewer`/`seedAsked`.

| Test | Setup | Expected |
|---|---|---|
| `editAsk rewords the mirror row and queues one update` | `putPrompt` an ask, `editAsk(id, 'New?')` | mirror `template_text`/`rendered_text` = `'New?'`; one outbox op `{action:'update', payload:{text:'New?'}}` |
| `two edits coalesce into one update with the newest text` | `editAsk` twice | one `update` op, payload text = second |
| `setAskWithdrawn(true) tombstones the row and queues withdraw` | ask in mirror | row `is_deleted === 1`; op `{action:'withdraw', payload:{withdrawn:true}}` |
| `remove, undo, remove ends withdrawn` | `setAskWithdrawn` true → false → true | exactly one `withdraw` op, payload `{withdrawn:true}` |
| `undo puts back a row the mirror no longer has` | snapshot row, `db.prompts.delete(id)`, `setAskWithdrawn(snapshot, false)` | row back with `is_deleted === 0`, `deleted_at === null` |
| `canChangeAsk` (asks.test.ts) | items with status `waiting` / `answered` / `answered-unresolved` | `true` / `false` / `false` |
| `PromptComposer prefills initialText` | mount with `initialText: 'Hi?'` | textarea value `'Hi?'`, submit enabled |
| `PromptComposer primary=false drops data-primary` | mount with `primary: false`; and default | no `[data-primary]`; default has one |
| `a waiting row offers Change; an answered one does not` (page) | `seedAsked()` + `seedAsked({id:'p-2', state:'answered'})` | `ask-row-change` present only on `p-1` |
| `saving a change rewords the row and queues an update` (page) | open Change, input, submit | `ask-row-text` shows new text; outbox has `update` |
| `Keep it as it was closes the box without writing` (page) | open Change, type, `ask-row-keep` | original text; outbox has no `update` |
| `removing shows Undo, and Undo brings it back` (page) | open Change → `ask-row-remove` | row gone, `ask-removed` visible; `ask-removed-undo` → row back, status line gone |
| `the screen keeps one primary action while editing` (page) | open Change | `document.querySelectorAll('[data-primary]').length === 1` |
| `an asker can change a question until it is answered` (e2e) | Step 8 | reworded text reaches Mary; removed one never shows; answered row has no Change |

## Verification
- `just check-fast` (once, `/implement-plan` Step 5b, after the QA handoff).
- `just check-e2e-smoke e2e/viewer-family-loop.spec.ts e2e/ux-rules.spec.ts`. `ux-rules` sweeps
  `/ask` for ≥48px targets and at most one `[data-primary]`.
- Manual smoke: as a Viewer, ask → Change → Save → Remove → Undo. Answer as the Journaler. The
  Viewer's row reads answered with no Change button. Offline: airplane-mode the Viewer, reword a
  waiting question, reconnect, and the Journaler's Home/pile shows the new wording after a sync.
