## Phase Context
Phase 4 of 5. Phases 1–3 shipped the backend and the frontend data layer:
`askQuestion(journalId, personId, text, aboutEntryId, visibility, tellingGroupId)` in
`lib/sync/prompts.ts`, `uuidv7` in `lib/sync/ids.ts`, `alsoAskCandidates` / `AskCandidate` in
`lib/tellings.ts`, `stewardAlsoAskCandidates` in `lib/admin/prompts.ts`,
`composeSharedQuestion(journalIds, text)` in `lib/api/adminPrompts.ts`, and the
`strings.tellings` group (`alsoAskHeading`, `alsoAskOption`, `alsoAskHint`, `joinNames`, …).
This phase adds the two places a person sends one question to several Journalers: the Viewer's
`/ask` screen and the Steward's prompt composer.
Strategy: `plans/multi-journaler-collaboration/strategy-multi-journaler-collaboration.md`.
Run after `multi-journaler-collaboration-phase-03.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes
from its checkpoint.

# Plan: Shared questions — asking surfaces

## Context
The header switcher stays the one "whose journal?" control (`/ask`'s own docstring explains
why a second picker caused mis-addressed questions). Extra recipients are an additive,
clearly-labelled checkbox list beneath the composer, never a replacement for the selected
journal.

Paths in the steps below that start with `lib/` or `routes/` are relative to `frontend/src/`.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Fieldset markup to model on | `frontend/src/lib/components/AskVisibilityChoice.svelte` (radio fieldset, `min-h-touch` labels) |
| Viewer ask screen | `frontend/src/routes/(viewer)/ask/+page.svelte` (`send` ~line 155; composer markup ~line 216; `about`, `journal`, `journals`, `askVisibility`) |
| Steward composer screen | `frontend/src/routes/admin/journals/[id]/prompts/+page.svelte` (`submitQuestion`, `compose`, `fanout` ~lines 136–157; composer markup ~line 230) |
| Admin people list | `frontend/src/lib/api/admin.ts::listPeople` |
| Existing page tests | `frontend/src/lib/viewer/askPage/composer.svelte.test.ts` (+ `askPage/helpers.ts`, `mocks.ts`), `frontend/src/lib/admin/promptsPage.svelte.test.ts` |
| UX rules | `docs/UX-PRINCIPLES.md` (≥48px targets, one primary action, plain copy) |

## Approach
One shared presentational component, `AlsoAskChoice.svelte`, used by both screens: a checkbox
fieldset that renders nothing when there are no candidates, so single-journal families never see
it. The Viewer path mints one group id and calls `askQuestion` once per recipient (offline-safe;
the server guard admits the asker's own group). The Steward path swaps to
`composeSharedQuestion` when any box is ticked. A follow-up about a story is never shared (the
story lives in one journal), so the list hides while `about` is set. On the Steward screen a
fan-out template with boxes ticked is sent to the shared endpoint anyway, so the server's
refusal copy is the single source of truth and the typed words stay in the box.

## Implementation Steps
**Model profile:** 0 opus · 4 sonnet · 0 haiku

### Step 1 — `AlsoAskChoice.svelte`
**Model:** sonnet — presentational component modelled on `AskVisibilityChoice.svelte`.
New `frontend/src/lib/components/AlsoAskChoice.svelte`:
- Props: `candidates: readonly AskCandidate[]`, `selected: readonly string[]`,
  `onchange: (next: string[]) => void`, `testId?: string = 'also-ask'`.
- `{#if candidates.length > 0}` a `<fieldset class="mt-4 flex flex-col gap-1" data-testid={testId}>`
  with `<legend class="text-lg">{strings.tellings.alsoAskHeading}</legend>`, one
  `<label class="flex min-h-touch items-start gap-3">` per candidate holding an
  `<input type="checkbox">` (checked = `selected.includes(c.journalId)`; on change emit the new
  array, preserving candidate order) and `strings.tellings.alsoAskOption(c.name)`; then
  `<p class="text-neutral-600">{strings.tellings.alsoAskHint}</p>`. Checkbox sized like the
  radios in `AskVisibilityChoice`. No local state: the parent owns `selected`.
- Docstring: why it is separate from `PromptComposer` (mounted by three screens, only two share
  questions) and why it renders nothing for one-journal families.

### Step 2 — `/ask` wiring
**Model:** sonnet — local state plus a loop in `send`.
In `frontend/src/routes/(viewer)/ask/+page.svelte`:
- Imports: `AlsoAskChoice`, `alsoAskCandidates` from `#lib/tellings.ts`, `uuidv7` from
  `#lib/sync/ids.ts`.
- State: `let alsoAsk = $state<string[]>([]);`
  `const candidates = $derived(about === null && personId !== null ? alsoAskCandidates(journals, journalId, personId) : []);`
  `const extraRecipients = $derived(candidates.filter((c) => alsoAsk.includes(c.journalId)));`
  (filtering through `candidates` drops a ticked journal that has just become the selected one
  via the header switcher, so nobody is asked twice.)
- `const visibilityName = $derived(journal === null ? '' : strings.tellings.joinNames([journal.journaler_display_name, ...extraRecipients.map((c) => c.name)]));`
  and pass `journalerName={visibilityName}` to `AskVisibilityChoice` so "only … and me" names
  everyone the question goes to.
- Mount `<AlsoAskChoice candidates={candidates} selected={alsoAsk} onchange={(next) => (alsoAsk = next)} />`
  between `AskVisibilityChoice` and the `sent` status.
- `send(text)`: after the existing null checks,
  ```ts
  const extra = extraRecipients.map((c) => c.journalId);
  const group = extra.length > 0 ? uuidv7() : null;
  await askQuestion(target, person, text, about?.id ?? null, askVisibility, group);
  for (const other of extra) await askQuestion(other, person, text, null, askVisibility, group);
  ```
  then the existing resets plus `alsoAsk = [];`. Sequential awaits on purpose: the outbox must
  hold the ops in this order so the server sees the group's first prompt before the rest.
- Extend the screen's docstring with one paragraph on extra recipients.

### Step 3 — Steward composer wiring
**Model:** sonnet — one data load and a branch in two handlers.
In `frontend/src/routes/admin/journals/[id]/prompts/+page.svelte`:
- Imports: `AlsoAskChoice`, `listPeople` from `#lib/api/admin.ts`, `stewardAlsoAskCandidates`
  from `#lib/admin/prompts.ts`, `composeSharedQuestion` from `#lib/api/adminPrompts.ts`,
  type `AskCandidate` from `#lib/tellings.ts`.
- State: `let candidates = $state<AskCandidate[]>([]); let alsoAsk = $state<string[]>([]);`
  Load once in the page's existing initial-load path:
  `candidates = stewardAlsoAskCandidates(await listPeople(), journalId)`. A failure here must not
  break the page — catch, leave `candidates = []` (the composer still works for one journal).
- `compose(text)`: `alsoAsk.length > 0 ? composeSharedQuestion([journalId, ...alsoAsk], text) : composeJournalPrompt(journalId, text)` inside `submitQuestion`; on success clear `alsoAsk`.
- `fanout(text)`: when `alsoAsk.length > 0`, route to `composeSharedQuestion([journalId, ...alsoAsk], text)`
  (the server refuses fan-out there with its own copy, surfaced by `submitQuestion`'s error path
  while the typed words stay); otherwise unchanged.
- Mount `<AlsoAskChoice candidates={candidates} selected={alsoAsk} onchange={(next) => (alsoAsk = next)} testId="admin-also-ask" />`
  directly below `PromptComposer`, before the variables help.

### Step 4 — Component and page tests
**Model:** sonnet — cases from the table, using each file's existing helpers/mocks.
New `frontend/src/lib/components/AlsoAskChoice.svelte.test.ts`; extend
`frontend/src/lib/viewer/askPage/composer.svelte.test.ts` and
`frontend/src/lib/admin/promptsPage.svelte.test.ts`.

## Tests
| Test name | Setup | Expected |
|---|---|---|
| `AlsoAskChoice renders nothing with no candidates` | `candidates=[]` | no fieldset in DOM |
| `AlsoAskChoice emits ticked ids in candidate order` | 3 candidates, tick 3rd then 1st | `onchange` last called with `[first, third]` |
| `ask: one recipient sends one op without a group` | two readable journals, nothing ticked | one `askQuestion` call, group `null` |
| `ask: ticking a second Journaler sends two linked ops` | tick the other journal, send | two calls, same non-null group, second has `about=null`, same visibility |
| `ask: list hidden while asking about a story` | `?about=<entry id>` | no `also-ask` fieldset |
| `ask: privacy option names every recipient` | tick one extra | private option copy contains both names |
| `admin: ticked journal uses the shared endpoint` | mock `listPeople` with two writers | `composeSharedQuestion([current, other], text)` called; `composeJournalPrompt` not |
| `admin: people load failure leaves composer working` | `listPeople` rejects | no fieldset; plain compose still calls `composeJournalPrompt` |
| `admin: fan-out with a tick surfaces the server refusal and keeps the text` | `composeSharedQuestion` rejects with ApiError copy | error copy shown; composer text unchanged |

## Verification
- `just check-fast`
- `just test-matrix-fast` (new fieldset on two screens; 200% font-scale profiles)
