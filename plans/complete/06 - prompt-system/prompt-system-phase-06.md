## Notes for future plans (from phase 5)

- `sync/prompts.ts` has no `answerPrompt` by design — phase 6 must flip the mirror prompt to
  `state: 'answered'` itself (via `putPrompt` from `sync/mirror.ts`) and enqueue the op inline
  in its own `createEntry`/answer-flow code, not by adding a function to `prompts.ts`.
- The `answer` outbox op's payload must be `{ entry_id: string }` — the backend
  (`sync/service.py::_apply_prompt_op`) reads `op.payload.get("entry_id")` and 422s
  (`OpPayloadError`) without it. `entity: 'prompt'`, `action: 'answer'`.
- `OutboxAction`/`OutboxOp.entity` already allow `'answer'`/`'prompt'` (added in phase 5's
  `db.ts`) — no type widening needed here.
- `PullResponse`'s tombstone fields are `entry_tombstones`/`prompt_tombstones` (renamed from
  the old single `tombstones` in phase 5) — relevant only if this phase touches pull/mirror
  wire types.

# Plan: Prompt Engine — Phase 6: Home "Today's question" + answer flow

## Phase Context

Phase 6 of 7. Phase 3 gave the server the `today`/`draw` endpoints; phase 5 put prompts in the
client mirror with an offline write module. This phase makes the Journaler's **Home** real: the
current question big and centered, "Answer it" opening the phase-4 editor pre-linked so the
resulting entry carries `answered_prompt_id` and shows the question as heading context, with
Skip / Save-for-later (snooze) / "A different question" as secondary actions. Run after
`prompt-system-phase-05.md` (and phase 3). See `strategy-prompt-system.md`. Sized for one
`/implement-plan` session; re-run on interrupt.

## Context

This is the moment the product does its job: an elder opens the app and there is one warm
question waiting, one primary action to answer it, and answering lands a linked memory. Home
already reserves the container (`question-slot` in `home/+page.svelte`) for exactly this.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Home shell + reserved slot | `frontend/src/routes/(journaler)/home/+page.svelte` (`data-testid="question-slot"`) |
| Write screen mounting the editor | `frontend/src/routes/(journaler)/write/+page.svelte` |
| Editor + lazy create-on-first-change | `frontend/src/lib/components/EntryEditor.svelte` (`ensureEntryId`, `createEntry`) |
| Client create-entry (mirror + op) | `frontend/src/lib/sync/entries.ts` `createEntry` |
| Prompt mirror reads/writes | `frontend/src/lib/sync/prompts.ts` (`getOffered`, `skipPrompt`, `snoozePrompt`) |
| Draw endpoint (give-me / different) | `frontend/src/lib/api/prompts.ts` `drawPrompt` |
| Own journal id | `frontend/src/lib/journaler/ownJournal.ts` `ownJournalId` |
| Central copy | `frontend/src/lib/strings.ts` (add `strings.prompts.*`) |
| One-primary-action / ≥48px / autosave rules | `docs/UX-PRINCIPLES.md` (binding) |

## Approach

A `TodaysQuestion.svelte` component reads the offered prompt from the **mirror** first (offline
same code path), and if none is mirrored, calls `drawPrompt(journalId)` (online) to surface one
— matching the "give me a question always works" rule, while staying silent/offline-friendly
when the mirror already has one. "Answer it" navigates to `/write?prompt=<id>`; the write page
passes `answeredPromptId` + the question text into `EntryEditor`, which threads
`answered_prompt_id` into its lazy `createEntry` and shows the question as heading context.
Answering optimistically flips the mirror prompt to `answered` (the server also does, per
phase 4). Skip/snooze use `sync/prompts.ts`; "a different question" calls `drawPrompt(…, true)`.

## Implementation Steps

### Step 1 — Thread answered_prompt_id through create
**Model:** opus — the answer-link invariant on the client write path.
- `frontend/src/lib/api/entries.ts`: `EntryDraft` gains `answered_prompt_id?: string | null`.
- `frontend/src/lib/sync/entries.ts` `createEntry`: include `answered_prompt_id` in the new
  `Entry` object (default null) and in the `create` op payload, so the offline entry carries
  the link from the first keystroke (server marks the prompt answered on apply, per phase 4).

### Step 2 — EntryEditor accepts a prompt link + heading
**Model:** opus — editor state ownership; must not double-create or lose the link.
Edit `frontend/src/lib/components/EntryEditor.svelte`:
- New props `answeredPromptId?: string | null = null` and `promptText?: string | null = null`.
- `ensureEntryId`: pass `answered_prompt_id: answeredPromptId` into `createEntry(journalId, {
  body: value.body, answered_prompt_id: answeredPromptId })` — only on create (a link is set
  once, never patched).
- When `promptText` is set, render it above the title as read-only heading context
  (`data-testid="prompt-context"`, `strings.prompts.answeringHeading`), so the entry is
  visibly "an answer to this question". Existing (unprompted) Write is unaffected
  (`answeredPromptId` null → identical behaviour).
- On successful first create with a prompt, optimistically `skipPrompt`? No — call a new
  `sync/prompts.ts` `markAnswered(id)` helper (mirror `state=answered`; no op — the entry op
  carries the truth) so Home stops showing it immediately.

### Step 3 — Write page accepts ?prompt=<id>
**Model:** sonnet — read a query param, load the prompt, pass props; small and well-specified.
Edit `frontend/src/routes/(journaler)/write/+page.svelte`:
- Read `page.url.searchParams.get('prompt')`. If present, `getPrompt(id)` from the mirror to
  get its `rendered_text`; pass `answeredPromptId={id}` and `promptText={rendered_text}` to
  `EntryEditor`. Absent → today's plain Write, unchanged.

### Step 4 — TodaysQuestion component
**Model:** opus — mirror-first with an online fallback; the core surfacing logic.
Create `frontend/src/lib/components/TodaysQuestion.svelte`:
- Prop `journalId`. On mount: `getOffered(journalId)` from the mirror. If null and online,
  `drawPrompt(journalId)` then `putPrompt`/re-read; if offline and null, show a gentle
  "no question right now — tap for one" that calls `drawPrompt` on tap (fails soft offline via
  `ApiError(status 0)`, surfaced as a quiet status, never a dialog — UX-PRINCIPLES §13).
- Renders the `rendered_text` large and centered. **One primary action**: "Answer it" →
  `goto('/write?prompt=' + prompt.id)`. Secondary (visually subordinate, still ≥48px):
  "Skip" → `skipPrompt`; "Save for later" → `snoozePrompt(id, +3 days)`; "A different
  question, please" → `drawPrompt(journalId, true)` then refresh. After skip/snooze/shuffle,
  re-read the offered prompt.
- Subscribe to `engine` so a background sync landing a freshly-offered prompt updates the card
  (same pattern EntryEditor uses for its chip).

### Step 5 — Wire TodaysQuestion into Home + strings
**Model:** sonnet — replace the placeholder in the reserved slot; add copy.
- `frontend/src/routes/(journaler)/home/+page.svelte`: inside the existing
  `data-testid="question-slot"` section, replace the placeholder paragraph with
  `<TodaysQuestion journalId={...} />` (resolve the journal id via `ownJournalId()` like the
  Write page). Keep the heading + testid.
- `frontend/src/lib/strings.ts`: add `strings.prompts` — `answeringHeading`, `answerIt`, `skip`,
  `saveForLater`, `differentQuestion`, `noQuestionYet`, `giveMeOne`. Plain, warm, elder-first.

## Tests

Vitest for the create-link plumbing; Playwright for the surfacing loop (both projects). Reuse
the e2e journaler harness (`frontend/e2e/journaler.ts`, `journaler-write.spec.ts`).

| Test | Setup | Expected result |
|---|---|---|
| `createEntry carries answered_prompt_id` (unit) | `createEntry(j, {body, answered_prompt_id:'p1'})` | mirror entry + create op both carry `answered_prompt_id:'p1'` |
| `EntryEditor shows prompt context` (unit/component) | mount with `promptText` | `prompt-context` rendered; unprompted mount omits it |
| `write?prompt loads and links` (e2e) | seed an offered prompt, visit `/write?prompt=<id>`, type, autosave | created entry has `answered_prompt_id`; question shown as context |
| `home surfaces todays question` (e2e) | journal with an offered prompt | Home shows its text large; "Answer it" primary |
| `answer marks prompt answered` (e2e) | answer from Home, return | Home no longer shows that question (mirror `answered`) |
| `different question changes it` (e2e) | tap "A different question" | card shows a different prompt; old one can reappear later (returned to pile) |
| `skip and snooze` (e2e) | tap Skip / Save-for-later | card advances / question disappears for now; no blocking dialog |

## Verification

```
cd frontend && npm run test:unit -- --run
cd frontend && npm run lint && npm run check
just test-e2e   # builds, runs desktop + iPhone projects
```
