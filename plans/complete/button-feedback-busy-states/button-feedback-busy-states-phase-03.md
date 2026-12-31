# Plan: Button feedback and busy states, phase 3: public and Steward pages, guard, docs

## Notes for future plans

- Where several buttons share one flag, the flag is a key naming the pressed control
  (`during(step, …)` in `TodaysQuestion.svelte`, `AttachmentAction.run(call, key)`). Pass a key to every
  new `run` call: without one the buttons grey out and none says why.
- The three conflict buttons carry no marker on purpose: the `data-busy` working line under them speaks
  for all three. A source guard must allow that.
- `e2e/journaler-publish.spec.ts` "the override switches an entry to private" fails about 1 run in 16 on
  `mobile-iphone`, also without phases 1 and 2 (the tap on the toggle has no effect). It is not a sign
  that this work broke it.

## Phase Context

Phase 3 of 3. Phase 1 added the global hover, press and `[data-busy]` CSS and `strings.busy`. Phase 2
converted the Journaler and Viewer screens. This phase converts the public and Steward pages, adds a test
that keeps the convention, and updates the docs. Run after `button-feedback-busy-states-phase-02.md` is
complete and green. Sized for one `/implement-plan` session; if interrupted, re-run
`/implement-plan <this file>` and it resumes from its checkpoint.

## Context

On the invitation, unsubscribe and Steward pages, some buttons only grey out while they work and some show
nothing. Once these are converted, a source test can hold every future button to the same rule.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Busy strings: `working`, `saving`, `removing`, `creating`, `signingOut` | `strings.busy` in `#lib/strings.ts` |
| Keyed busy state | `busy = $state('')` in `frontend/src/routes/admin/journals/[id]/facts/+page.svelte` |
| Test that reads `.svelte` sources | `frontend/src/lib/strings.hardcoded.test.ts` |

## Approach

Same contract as phase 2: `data-busy={flag ? '' : undefined}` on the pressed button plus a changed label,
and a bare `data-busy` on loading lines. "Marker" below means that attribute. The guard reads sources
instead of rendering, because the forgotten button is the one no test renders.

## Implementation Steps

**Model profile:** 0 opus · 7 sonnet · 0 haiku

### Step 1 — Public pages
**Model:** sonnet — two pages gain state, three gain an attribute

- Marker only (the label already changes): `frontend/src/routes/forgot-password/+page.svelte`
  `forgot-submit` on `working`; `frontend/src/routes/reset-password/+page.svelte` `reset-submit` on
  `submitting`; `frontend/src/routes/setup/+page.svelte` `setup-submit` on `working`.
- Bare `data-busy` on the lines `reset-working`, `join-working` (`frontend/src/routes/join/+page.svelte`),
  `unsubscribe-working` (`frontend/src/routes/unsubscribe/+page.svelte`) and `health-loading`
  (`frontend/src/routes/+page.svelte`).
- `frontend/src/routes/join/+page.svelte`: add `let leaving = $state<'' | 'open' | 'save'>('');`.
  `leaveForApp` becomes `leaveForApp(step: 'open' | 'save' = 'open')`: set `leaving = step`, then the
  existing body in `try`, with `leaving = ''` in `finally`. `keepEmail` returns early when
  `leaving !== ''`, sets `leaving = 'save'` before its request, and ends with `leaveForApp('save')`.
  Change the three `onclick={leaveForApp}` to `onclick={() => void leaveForApp()}`, since the event would
  otherwise arrive as `step`. All four buttons get `disabled={leaving !== ''}` and `disabled:opacity-60`.
  Both `join-action` buttons and `join-email-skip`: marker on `leaving === 'open'`, label
  `strings.busy.working`. `join-email-save`: marker on `leaving === 'save'`, label `strings.busy.saving`.
- `frontend/src/routes/unsubscribe/+page.svelte`: add `let resubscribing = $state(false);`, set around the
  request in `resubscribe` with `finally`. `unsubscribe-resubscribe` gets `disabled`,
  `disabled:opacity-60`, the marker, and the label `strings.busy.saving` while set.

### Step 2 — Steward buttons whose label already changes
**Model:** sonnet — attribute only

| File under `frontend/src/routes/admin/` | `data-testid` → marker condition |
|---|---|
| `+page.svelte` | `admin-journaler-submit`, `admin-viewer-submit` → `working` |
| `audiences/+page.svelte` | `audience-save` → `busy === audience.id`; `audience-delete-yes` → `` busy === `delete:${audience.id}` `` |
| `import/+page.svelte` | `import-submit` → `applying` |
| `journals/[id]/export/+page.svelte` | `admin-export-submit` → `working` |
| `journals/[id]/prompts/+page.svelte` | `cadence-save` → `busy === 'cadence'` |
| `people/[id]/+page.svelte` | `person-give-journal` → `makingJournal`; `link-send-email` → `sendingEmail`; `grant-revoke` → `revokingGrant === grant.journal_id`; `grant-submit` → `granting`; `device-rename-save` → `renaming === device.id`; `device-revoke` → `revoking === device.id`; `person-restore` → `restoringPerson`; `person-remove` → `removingPerson` |

### Step 3 — Steward buttons that only grey out
**Model:** sonnet — marker plus label

| File under `frontend/src/routes/admin/` | `data-testid` | Marker condition | Busy label |
|---|---|---|---|
| `audiences/+page.svelte` | `audience-create-submit` | `` busy === `new:${journal.journalId}` `` | `strings.busy.creating` |
| `email/+page.svelte` | `email-retry` | `retrying === job.id` | `strings.busy.working` |
| `people/[id]/+page.svelte` | `link-reissue` / `link-issue` (one button) | `working` | `strings.busy.creating` |
| `journals/[id]/facts/+page.svelte` | `admin-facts-confirm` | `` busy === `confirm:${fact.id}` `` | `strings.busy.saving` |
| same | `admin-facts-decline` | `` busy === `decline:${fact.id}` `` | `strings.busy.removing` |
| same | `admin-fact-edit-save` | `` busy === `edit:${fact.id}` `` | `strings.busy.saving` |
| same | `admin-fact-remove-yes` | `` busy === `remove:${fact.id}` `` | `strings.busy.removing` |
| same | `admin-facts-add-submit` | `busy === 'add'` | `strings.busy.saving` |
| `journals/[id]/prompts/+page.svelte` | `admin-prompt-up` | `` busy === `move:${prompt.id}:-1` `` | `strings.busy.working` |
| same | `admin-prompt-down` | `` busy === `move:${prompt.id}:1` `` | `strings.busy.working` |
| same | `admin-prompt-retire` | `` busy === `retire:${prompt.id}` `` | `strings.busy.removing` |

For the up and down buttons, change the key in `move()` to `` `move:${prompt.id}:${direction}` ``.
`retire()` clears `confirmingRetire` before the request, so `admin-prompt-retire` is the button on screen
while it runs. That is why the marker goes there and not on `admin-prompt-retire-yes`.

### Step 4 — Steward controls with no state, and loading lines
**Model:** sonnet — two new flags and eight attributes

- `frontend/src/routes/admin/+layout.svelte`: add `let signingOut = $state(false);` handled as in
  `frontend/src/lib/components/SettingsSheet.svelte` `signOut` (early return, `finally` after `goto`).
  `admin-sign-out` gets `disabled`, `disabled:opacity-60`, the marker, and `strings.busy.signingOut`.
- `frontend/src/routes/admin/import/+page.svelte`: add `let downloading = $state('');`.
  `saveConflictCopy` returns early when it is set, sets it to `entryId`, and clears it in `finally`.
  `import-result-conflict-link` gets `disabled={downloading !== ''}`, the marker on
  `downloading === entryId`, and the label `strings.exportArchive.working`.
- Bare `data-busy` on the `<p>` showing `strings.admin.loading` in these files under
  `frontend/src/routes/admin/`: `+page.svelte`, `backups/+page.svelte`, `email/+page.svelte`,
  `journals/[id]/export/+page.svelte`, `journals/[id]/facts/+page.svelte`,
  `journals/[id]/prompts/+page.svelte`, `people/[id]/+page.svelte`. Also on the
  `strings.adminVoice.loading` line in `voice/+page.svelte` and on `import-preview-working`.

### Step 5 — Source guard
**Model:** sonnet — regexes given, modelled on an existing test

New file `frontend/src/lib/busyFeedback.test.ts` (the `server` Vitest project picks it up). Read the same
files as `strings.hardcoded.test.ts` (`routes/**/*.svelte`, `lib/components/**/*.svelte`), and export
nothing. Put the two checks in pure functions that take source text, so they can be tested directly:

```ts
/** An opening <button> tag, allowing `>` inside `{…}` (arrow functions) and one nested `{}`. */
const BUTTON_TAG = /<button\b(?:[^>{]|\{(?:[^{}]|\{[^{}]*\})*\})*>/g;
const DISABLED = /\bdisabled=\{((?:[^{}]|\{[^{}]*\})*)\}/;
/** `busy`, `phase`, or an -ing name such as `saving` or `revokingGrant`. */
const IN_FLIGHT = /\b(?:busy|phase|\w+ing(?:[A-Z]\w*)?)\b/;
const LOADING_LINE = /<p\b([^>]*)>\s*\{strings\.[\w.]*\.(?:loading|working|previewWorking)\}\s*<\/p>/g;
```

1. A button whose `disabled` expression matches `IN_FLIGHT` must carry `data-busy=`, unless its
   `data-testid` is in `BLOCKED_ONLY`: `Record<string, string>` with a reason for each entry. These
   buttons are only blocked while a neighbour works: `audio-fix-words`, `photo-caption-start`,
   `conflict-keep-kept`, `conflict-keep-other`, `conflict-keep-both` (the line under them speaks for all
   three), `audience-delete`, `admin-fact-edit`, `admin-fact-remove`, `admin-prompt-retire-cancel`,
   `admin-prompt-retire-yes` (gone from the screen before the request starts).
2. A `LOADING_LINE` match must have `data-busy` in its attributes.
3. Every `BLOCKED_ONLY` id must still exist in some source file, so the list cannot go stale.

Report failures as `file:line data-testid`. If the guard finds a button this plan missed, convert that
button; do not add it to the list unless it really is only blocked.

### Step 6 — Unit tests for the new behaviour
**Model:** sonnet — cases listed under Tests

### Step 7 — Docs
**Model:** sonnet — short edits, wording given

- `docs/UX-PRINCIPLES.md`. Keep 22 numbered rules: `uxAudit.test.ts` counts them, and the audit's
  sign-off names that number.
  - Rule 5, append: "Hover and press styling may decorate a control, never reveal one."
  - Rule 13, append: "Anything that is not instant says so on the control that was tapped: its words
    change, and a spinner joins them where motion is allowed."
- `docs/UX-AUDIT.md`, evidence cells only. Row 5, append: "Hover and press tints are global in
  `layout.css` and reveal nothing." Row 13, append: "`src/lib/busyFeedback.test.ts`: every button disabled
  by work in flight carries `data-busy`; `e2e/button-feedback.spec.ts` checks the hover, press and working
  states." Do not edit the Sign-off section.
- `docs/DEVELOPMENT.md` § Frontend shape, after the design-token paragraph, add: "Hover, press and focus
  styling is global in the same file, so new controls need no classes for it. A control that starts slow
  work sets `data-busy={flag ? '' : undefined}` and changes its label; a loading line carries a bare
  `data-busy`. The words matter most: with reduced motion there is no spinner.
  `src/lib/busyFeedback.test.ts` enforces this."
- `CHANGELOG.md`: one entry in the file's existing style, under its unreleased section: "Buttons and links
  now react to the mouse and to a press, and anything that takes a moment says so."

## Tests

| File | Test name | Setup | Expected |
|---|---|---|---|
| `frontend/src/lib/busyFeedback.test.ts` | every button that waits on work says so | all sources | no findings |
| same | every loading line is marked | all sources | no findings |
| same | the blocked-only list has no stale ids | all sources | every id found |
| same | flags an unmarked button whose handler holds an arrow function | `<button onclick={() => go()} disabled={saving}>` | one finding |
| same | ignores a button disabled for another reason | `<button disabled={stepNumber === 1}>` | no finding |
| same | reads a disabled expression with a template literal | `` <button disabled={busy === `new:${id}`}> `` | one finding |
| `frontend/src/routes/join/joinPage.svelte.test.ts` | saving an email marks that button and runs once | viewer claim, `saveMyEmail` held, click twice | called once; `join-email-save` busy; `join-email-skip` disabled, not busy |
| same | a failed email save still opens the app | `saveMyEmail` rejects | `goto` called; no busy button left |
| `frontend/src/routes/unsubscribe/unsubscribePage.svelte.test.ts` | resubscribe is busy, then recovers from a failure | `saveMyPrefs` held, then rejected | busy with `strings.busy.saving`; afterwards enabled with the original label |
| `frontend/src/lib/admin/promptsPage.svelte.test.ts` | moving down marks only that arrow | two reorderable Questions, `reorderPrompt` held | `admin-prompt-down` busy on that row; `admin-prompt-up` not busy on any row |
| `frontend/src/lib/admin/emailPage.svelte.test.ts` | retrying one email marks only its row | two failed jobs, `retryEmailJob` held | one `email-retry` busy |

## Verification

- `just check-fast`
- `just check-e2e-smoke e2e/button-feedback.spec.ts e2e/auth.spec.ts e2e/audiences.spec.ts`
- `just lint-docs`
- `just test-matrix-fast`
- By hand, before release: the PC, phone and slow-network checks listed under End-to-End Verification in
  `plans/button-feedback-busy-states/strategy-button-feedback-busy-states.md`.
