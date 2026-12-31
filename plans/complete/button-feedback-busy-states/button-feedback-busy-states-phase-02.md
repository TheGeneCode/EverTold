# Plan: Button feedback and busy states, phase 2: Journaler and Viewer screens

## Notes for future plans

- Always change the words along with `data-busy`: under reduced motion the spinner does not exist.
- The `opacity: 1` rule covers only `button[data-busy]:disabled`. A busy link or label styled with
  `opacity-*` stays faded.
- Never put a `shadow-*` or `ring-*` utility on a control: it replaces the inset `box-shadow` that is
  the hover and press tint.
- `e2e/ux-rules.spec.ts` "every tab stays on screen…" already failed on `/feed` before phase 1 (likely the help
  footer lands between its poll and its re-measure). It is not a sign that this work broke layout.

## Phase Context

Phase 2 of 3. Phase 1 established the `[data-busy]` CSS in `frontend/src/routes/layout.css`, the `busy`
group in `frontend/src/lib/strings.ts`, and the login page as the example. This phase makes every slow
control on the elder-facing screens say what it is doing. Run after
`button-feedback-busy-states-phase-01.md` is complete and green. Sized for one `/implement-plan`
session; if interrupted, re-run `/implement-plan <this file>` and it resumes from its checkpoint.

## Context

"Skip", "save for later" and "different question" can wait more than three seconds with no visible change
at all. Photo and recording actions only grey out, and saving a file or signing out shows nothing. After this phase the control that was pressed changes its words and spins until the work is done.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Busy strings: `working`, `saving`, `removing`, `signingOut`, `findingQuestion`, `gettingReady` | `strings.busy` in `#lib/strings.ts` |
| Spinner | `[data-busy]` in `frontend/src/routes/layout.css` |
| Shared photo/recording action state | `AttachmentAction` in `#lib/attachments/action.svelte.ts` |
| Test mocks for the question card | `frontend/src/lib/components/TodaysQuestion.svelte.test.ts` |

## Approach

On a button, add `data-busy={flag ? '' : undefined}` and switch the label. On a status line, add a bare
`data-busy`. Only the pressed control is marked, so where several share one flag the flag becomes a key
that names the control. Existing `disabled` conditions keep their meaning. Actions that only write to
IndexedDB (reactions, trash, restore, asking or withdrawing a question) finish at once and stay as they
are, as does the bell's "mark all", which updates the screen first.

## Implementation Steps

**Model profile:** 0 opus · 7 sonnet · 0 haiku

### Step 1 — Today's question
**Model:** sonnet — small state refactor, exact shape given

File: `frontend/src/lib/components/TodaysQuestion.svelte`. `working` is a boolean that `requestNew` also
resets while `skip` is still running. Replace it with a key and one wrapper:

```ts
	type Step = 'skip' | 'snooze' | 'shuffle' | 'new';
	/** Which control is working, so only that one says so. */
	let working = $state<Step | ''>('');

	async function during(step: Step, run: () => Promise<void>): Promise<void> {
		if (working !== '') return;
		working = step;
		try {
			await run();
		} finally {
			working = '';
		}
	}
```

- Rename `requestNew(shuffle)` to `draw(shuffle)`. Keep its body and its `catch` comment, and remove its
  `working = …` lines and the `finally`.
- Replace `ensureOffered()` with `showOffered(): Promise<boolean>`: load the offered prompt from the
  mirror; when there is one set `prompt` and `noQuestion = false` and return `true`, else return `false`.
  Keep the "Mirror-first" comment.
- `onMount`: replace `void ensureOffered()` with
  `void (async () => { if (!(await showOffered())) await during('new', () => draw(false)); })();`
- `skip`: `if (prompt === null) return; const id = prompt.id; await during('skip', async () => { … })`
  with the existing body, ending in `if (!(await showOffered())) await draw(false);`. Keep the comment
  about waiting for the push. `saveForLater` is the same with `'snooze'` and the existing `until`.
- `shuffle`: `await during('shuffle', () => draw(true));`
- Buttons: `disabled={working !== ''}` and the class `disabled:opacity-60` on all four (they have no
  disabled styling today). Markers and labels:

| `data-testid` | Busy when | Busy label |
|---|---|---|
| `todays-question-skip` | `working === 'skip'` | `strings.busy.findingQuestion` |
| `todays-question-snooze` | `working === 'snooze'` | `strings.busy.saving` |
| `todays-question-shuffle` | `working === 'shuffle'` | `strings.busy.findingQuestion` |
| `todays-question-empty` | `working === 'new'` | show one `<span>` with `strings.busy.findingQuestion` in place of the two spans |

  The empty button calls `() => void during('new', () => draw(false))`.
- After the `{:else if noQuestion}` branch add:
  `{:else if working === 'new'}<p class="text-center text-neutral-700" role="status" data-testid="todays-question-loading" data-busy>{strings.busy.findingQuestion}</p>`.
  Update the comment on `noQuestion`: before a draw starts the card still renders nothing.

### Step 2 — Photo and recording actions
**Model:** sonnet — shared class plus two components

`frontend/src/lib/attachments/action.svelte.ts`: add `running = $state('');` with the doc comment "Which
action is in flight, so only the button that was pressed says so." Change the signature to
`run(call: () => Promise<unknown>, key = '')`, set `this.running = key` beside `this.busy = true`, and
reset it to `''` in `finally`.

In both components pass a key and mark the matching button with
`data-busy={action.running === '<key>' ? '' : undefined}`:

| File | Function | Key | Button `data-testid` | Busy label |
|---|---|---|---|---|
| `frontend/src/lib/components/AudioAttachment.svelte` | `saveWords` | `save` | `audio-save-words` | `strings.busy.saving` |
| same | `retry` | `retry` | `audio-retry` | `strings.busy.working` |
| same | `remove` | `remove` | `audio-remove` | `strings.busy.removing` |
| `frontend/src/lib/components/PhotoAttachment.svelte` | `saveCaption` | `save` | `photo-caption-save` | `strings.busy.saving` |
| same | `remove` | `remove` | `photo-remove` | `strings.busy.removing` |
| same | `putBack` | `restore` | `photo-put-back` | `strings.busy.working` |

### Step 3 — Writing screen
**Model:** sonnet — four components, exact conditions given

- `frontend/src/lib/components/SaveBar.svelte`: `entry-save` gets the marker on `saving`. `save-retry`
  cannot be seen while saving (`error` is cleared first), but `saving` disables it, so give it the marker
  too with the label `saving ? strings.publish.saving : strings.publish.retry`.
- `frontend/src/lib/components/VisibilityOverride.svelte`: `visibility-toggle` gets the marker on `busy`
  and the label `busy ? strings.busy.saving : toggleLabel`.
- `frontend/src/lib/components/PhotoPicker.svelte`: `photo-add` gets the marker on `busy`.
- `frontend/src/lib/components/VoiceRecorder.svelte`: `voice-record` is the button on screen while the
  recorder starts and while it saves. Marker: `phase !== 'idle'`. Label in its `<span>`:
  `phase === 'starting' ? strings.busy.gettingReady : phase === 'saving' ? strings.busy.saving : strings.voice.record`.
  `voice-try-again`: marker on `phase === 'saving'`, label
  `phase === 'saving' ? strings.busy.saving : strings.voice.tryAgain`. Change no recording logic.

### Step 4 — Asking, searching, downloading
**Model:** sonnet — mostly one attribute each

- `frontend/src/lib/components/PromptComposer.svelte`: the submit button (`` data-testid={`${testId}-submit`} ``)
  gets the marker on `busy`.
- `frontend/src/lib/components/SearchScreen.svelte`: `search-submit` gets the marker on `busy`.
- `frontend/src/routes/(journaler)/export/+page.svelte`: `export-submit` gets the marker on `working`.
- `frontend/src/lib/components/EntryKeepsakeActions.svelte`: add `let saving = $state(false);`. In
  `saveAsFile`, return early when `saving`, set it `true` before the `try` and `false` in a `finally`.
  `entry-export` gets `disabled={saving}`, the marker, the class `disabled:opacity-60`, and the label
  `saving ? strings.exportArchive.working : strings.exportArchive.entrySave`.

### Step 5 — Settings sheet
**Model:** sonnet — two new flags

File: `frontend/src/lib/components/SettingsSheet.svelte`.
- `settings-refresh`: marker on `refreshing`.
- Add `let savingEmail = $state(false);`, set around the request in `saveStewardEmail` with `finally`.
  `settings-email-save` gets `disabled={savingEmail}`, `disabled:opacity-60`, the marker, and the label
  `savingEmail ? strings.busy.saving : strings.settings.emailSave`.
- Add `let signingOut = $state(false);`. `signOut` returns early when it is set, sets it before
  `logout()`, and clears it in a `finally` after `goto`. `settings-sign-out` gets
  `disabled={signingOut}`, `disabled:opacity-60`, the marker, and the label
  `signingOut ? strings.busy.signingOut : strings.journaler.signOut`.

The notification toggles and the non-Steward email autosave do not change.

### Step 6 — Loading lines
**Model:** sonnet — one attribute per line, small

Add a bare `data-busy` to the `<p>` with each of these test ids:

- `frontend/src/routes/(journaler)/`: `about/+page.svelte` `about-loading`; `entries/[id]/+page.svelte`
  `entry-read-loading`; `entries/[id]/edit/+page.svelte` `edit-loading`; `home/+page.svelte`
  `home-loading`; `journal/+page.svelte` `journal-loading`; `questions/+page.svelte`
  `questions-loading`; `write/+page.svelte` `write-loading`; `conflicts/[id]/+page.svelte`
  `conflict-loading`, and the `strings.conflicts.working` line in the same file.
- `frontend/src/routes/(viewer)/`: `feed/+page.svelte` `feed-loading`; `journals/[id]/+page.svelte`
  `viewer-journal-loading`; `read/[id]/+page.svelte` `viewer-entry-loading`.

The three conflict buttons keep their labels: the working line directly under them says it for all three.

### Step 7 — Unit tests
**Model:** sonnet — cases listed under Tests

Hold a mocked call open with a promise the test resolves:

```ts
let release!: (value?: unknown) => void;
const held = new Promise((resolve) => (release = resolve));
```

For the skip case, mock `engine.syncNow` as `async () => { await held; await db.outbox.clear(); }`.
Without the clear, `pushAndWait` keeps polling for three seconds.

## Tests

Extend the existing files. `EntryKeepsakeActions` tests live in `entryKeepsakeActions.svelte.test.ts` and
the settings tests in `settingsSheet.svelte.test.ts`, both in `frontend/src/lib/components/`.

| File | Test name | Setup | Expected |
|---|---|---|---|
| `TodaysQuestion.svelte.test.ts` | different question marks only the pressed button | offered prompt in the mirror, `drawPrompt` held, click shuffle | shuffle has `data-busy` and `strings.busy.findingQuestion`; skip and snooze are disabled without `data-busy`; after release nothing is busy |
| same | skip stays busy until the next question is ready | `engine.syncNow` held as above, `drawPrompt` returns a second prompt | skip has `data-busy` while held; after release the second question shows and nothing is busy |
| same | a failed draw stops being busy | `drawPrompt` rejects on shuffle | the question is still shown, shuffle enabled, no `data-busy` |
| same | the first draw says it is looking | empty mirror, `drawPrompt` held | `todays-question-loading` visible; after a rejection `todays-question-empty` replaces it |
| `frontend/src/lib/attachments/action.svelte.test.ts` | names the running action and clears it | `run(() => held, 'save')`, then the same with a rejecting call | `running` is `'save'` while held, `''` after success and after failure |
| `PhotoAttachment.svelte.test.ts` | taking a photo off marks that button only | `trashAttachment` held | `photo-remove` busy with `strings.busy.removing`; `photo-caption-start` disabled, not busy |
| `VoiceRecorder.svelte.test.ts` | says it is getting ready while the microphone starts | recorder start held through the file's existing `deps` seam | `voice-record` busy with `strings.busy.gettingReady` |
| `entryKeepsakeActions.svelte.test.ts` | a second tap while preparing does not download twice | `downloadArchive` held, click twice | called once; button busy; after release the label is back |
| `settingsSheet.svelte.test.ts` | sign out says so and runs once | Steward session, `logout` held, click twice | called once; label `strings.busy.signingOut` |

## Verification

- `just check-fast`
- `just check-e2e-smoke e2e/journaler-prompts.spec.ts e2e/journaler-publish.spec.ts e2e/photos.spec.ts`
- Smoke: run the dev app with browser throttling at "Slow 3G". On Home tap "different question": that
  button spins with new words, the other two grey out, and the next question replaces the old one.
