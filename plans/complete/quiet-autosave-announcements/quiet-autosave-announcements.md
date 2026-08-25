# Plan: Quiet autosave announcements for screen-reader users

## Context

The elder-UX audit's NVDA/TalkBack pass (UX-AUDIT Findings #6, `docs/UX-AUDIT.md:237`) found that
the composer speaks the save status on every keystroke pause: *"In both Android and PC versions of
the audio control, when writing a journal entry, it told me every time the message was saved. I
imagine this would get annoying."* Over a long dictation session that is one announcement per
1.2-second typing gap. This plan separates the **announced** status from the **visible** chip, so a
screen reader hears settled outcomes only — one announcement when the first save lands, and one more
only when the outcome actually changes (shared → saved-on-device when the phone drops offline, and
back). The visible chip is untouched, so sighted writers keep the live "Saving… / Shared ✓" feedback
and every existing e2e assertion still holds.

### Why the obvious fix is not the fix

The ticket's candidate fix — "only announce on a *state* change, not on every re-settle at the same
state" — is already how the code behaves. `createAutosave`'s `setStatus`
(`frontend/src/lib/journaler/autosave.ts:47-51`) short-circuits when the status is unchanged, and
Svelte 5 `$state` skips a re-render when a primitive is reassigned its current value. The real cause
is that the state *itself* churns: every keystroke drives `chip` to `pending` and every settle drives
it back to `shared`, so the live region's text really does change twice per pause. Suppressing the
`pending` half from the announced text is what makes a re-settle a no-op, because the text then never
leaves `shared` to return to it.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The component that owns the live region | `frontend/src/lib/components/EntryEditor.svelte` (241 lines) |
| Debounced save engine + `AutosaveStatus` union | `frontend/src/lib/journaler/autosave.ts` |
| `ChipState` union (`hidden`/`pending`/`local`/`shared`) and `chipFor` | `frontend/src/lib/sync/status.ts` |
| Central copy module (all user-facing strings live here) | `frontend/src/lib/strings.ts` — `editor:` block at line 819 |
| Copy-audit rules new strings must satisfy | `frontend/src/lib/strings.copy.test.ts` (banned glossary terms; blame vocabulary; success copy must name the family) |
| Precedent for a decoupled `sr-only` live region | `frontend/src/routes/(journaler)/journal/+page.svelte:84` (`<p class="sr-only" role="status" aria-live="polite" data-testid="journal-announcement">`) |
| Existing component-test harness (real Dexie mirror + outbox, only the engine stubbed) | `frontend/src/lib/components/EntryEditor.svelte.test.ts` |
| Fake-timer unit-test style for time-dependent logic | `frontend/src/lib/journaler/autosave.test.ts` |
| `sr-only` utility | Tailwind v4 built-in (not defined in `frontend/src/routes/layout.css`) |

## Approach

Split the one `<p>` that is both the visible chip and the live region into two elements: the existing
visible `<p data-testid="save-status">` keeps its text and testid but becomes `aria-hidden="true"`,
and a new `<p class="sr-only" role="status" aria-live="polite" data-testid="save-announcement">`
carries speech-shaped copy. What that second element says is decided by one pure function,
`nextAnnouncement`, in a new `frontend/src/lib/journaler/saveAnnouncement.ts` — a reducer over
`(previous text, {chip, edited, stalled})` that **holds the previous string while a save is pending**
rather than clearing it. Holding rather than clearing is the whole trick: writing `''` on each
keystroke and the outcome back on each settle would be exactly the same two DOM changes per pause.

Two guards ride along. `edited` keeps the region silent until the writer has actually changed
something, so opening an existing story does not greet a screen-reader user with "saved and shared"
they did not ask for. `stalled` — set by a timer at the `pending` edge, cleared on any settle — lets a
save that has not settled in `STALL_AFTER_MS` (8s) say so once, so a genuinely stuck save is not
silently misreported as the last good outcome. Because the timer is anchored to the *edge* into
`pending` and Svelte does not re-run an effect when `chip` is reassigned its current value, ordinary
typing never restarts it.

Rejected: a user-facing verbosity preference (UX-PRINCIPLES §7 — an elder should not have to find and
understand a settings knob for this; the quiet cadence is right for everyone); and a periodic
"still saved" heartbeat (re-introduces the chatter on a tuning constant nobody has data for).

## Implementation Steps

**Model profile:** 1 opus · 3 sonnet · 1 haiku — assumes `/implement-plan` runs on Sonnet; `opus`
steps escalate to a subagent.

---

### Step 1 — Add the spoken copy to the strings module

**Model:** sonnet — small, but the copy has to thread three separate audit rules in
`strings.copy.test.ts`.

File: `frontend/src/lib/strings.ts`. In the `editor:` block (starts line 819), immediately after the
`savingFailed` entry and before `back: 'Back'`, add three keys:

```ts
		// Spoken, not seen. The visible chip is terse and uses a glyph ("Shared ✓"); a screen
		// reader wants a sentence, and reads a bare ✓ as "check mark". These strings are what
		// the sr-only live region carries — see journaler/saveAnnouncement.ts for the cadence
		// rule that decides *when* they are spoken (UX-AUDIT Findings #6).
		announceShared: 'Your story is saved and shared with your family.',
		announceSavedLocally:
			'Saved on this device. It will share with your family when you are back online.',
		announceStillSaving: 'Still saving your story. Nothing is lost.',
```

Constraints these strings already satisfy — do not reword without re-checking them:
- **Banned glossary terms** (`strings.copy.test.ts:64-79`): none of `prompt`, `audience`, `entry`,
  `entries`, `journaler`, `viewer`, `steward`, `sync`, `mirror`, `outbox`, `revision`, `tombstone`
  may appear. Use "story", never "entry".
- **Blame vocabulary** (`BLAME`, line ~96): no `invalid`, `failed`, `error`, `cannot`, `can't`.
- **Success copy** (`strings.copy.test.ts:261`): any leaf whose *path* matches `/confirm|saved/i`
  must be ≥20 characters and mention one of `family|they|saved|kept|safe|read`. This is why
  `announceSavedLocally` names the family rather than stopping at "Saved on this device."

---

### Step 2 — New pure module: the announcement cadence rule

**Model:** sonnet — a small, fully specified pure function modelled on the existing
`sync/status.ts` shape.

Create `frontend/src/lib/journaler/saveAnnouncement.ts`:

```ts
import { strings } from '$lib/strings';
import type { ChipState } from '$lib/sync/status';

/**
 * What a screen reader hears about autosave, and — more importantly — what it does *not* hear.
 *
 * The visible chip flips `pending` → `shared` on every keystroke pause, and a polite live region
 * announces every one of those flips: one announcement per typing gap for as long as someone is
 * writing (UX-AUDIT Findings #6). The rule here is that the announced text carries settled
 * *outcomes* only. Re-settling at the same outcome writes back the identical string, the DOM does
 * not change, and nothing is announced — so a long dictation session is silent after the first save.
 *
 * The `pending` state is held, never cleared. Clearing to '' on each keystroke and writing the
 * outcome back on each settle would be the same two DOM changes per pause that this exists to
 * remove; the previous outcome standing for 1.2 seconds is the quieter and more useful lie.
 */

/** How long a save may sit unsettled before the silence itself becomes the wrong answer. */
export const STALL_AFTER_MS = 8000;

export interface AnnouncementInput {
	/** What the visible chip currently says. */
	chip: ChipState;
	/** True once the writer has changed something in this editing session. */
	edited: boolean;
	/** True when the current pending run has been unsettled for `STALL_AFTER_MS`. */
	stalled: boolean;
}

/**
 * The next live-region text, given what it currently says. Returning `previous` unchanged is the
 * silent case: the caller assigns it back and Svelte's equality check makes the write a no-op.
 */
export function nextAnnouncement(previous: string, input: AnnouncementInput): string {
	// Opening an old story must not greet somebody with "saved and shared" they did not ask for.
	if (!input.edited) return previous;
	if (input.chip === 'shared') return strings.editor.announceShared;
	if (input.chip === 'local') return strings.editor.announceSavedLocally;
	// A save that has not settled in eight seconds says so once; typing through it says nothing,
	// because the same string written twice is not a change.
	if (input.chip === 'pending' && input.stalled) return strings.editor.announceStillSaving;
	// `pending` (not yet stalled) and `hidden` (nothing written yet) both hold their ground.
	return previous;
}
```

Use the `if`-chain exactly as written rather than a `switch` — no exhaustiveness helper is needed and
there is a single fall-through return, which keeps `strict` + `noImplicitReturns` happy.

---

### Step 3 — Wire the two regions in the composer

**Model:** opus — Svelte 5 rune reactivity where a mis-wired effect silently re-announces (or goes
mute) and no compiler or linter would say a word; it also touches a live region the a11y sign-off
depends on.

**Self-contained context for this step.** File:
`c:\Users\localuser\dev\evertold\frontend\src\lib\components\EntryEditor.svelte` (241 lines, Svelte 5
runes: `$state`, `$derived`, `$props`, `$effect`, `untrack`). It already imports `untrack` from
`'svelte'` (line 2) — do not add a second import. Existing state you are extending, near line 145:

```ts
	let chip = $state<ChipState>('hidden');
	$effect(() => {
		const status = saveStatus;
		const id = entryId;
		void chipFor(id, status === 'pending').then((next) => (chip = next));
	});
```

`chip` is a `ChipState` from `$lib/sync/status` — `'hidden' | 'pending' | 'local' | 'shared'`.
`change()` (around line 114) is the single funnel every keystroke and the memory-date picker go
through. `statusText` (line 167) maps `chip` to the visible copy. Make exactly these four edits:

**3a. Import the new module.** Alongside the existing
`import { createAutosave, type AutosaveStatus } from '$lib/journaler/autosave';` (line 8), add:

```ts
	import { nextAnnouncement, STALL_AFTER_MS } from '$lib/journaler/saveAnnouncement';
```

**3b. Mark the session edited.** In `change()`, set the flag before delegating:

```ts
	function change(): void {
		// The live region stays silent until this is true — see the `edited` declaration below.
		edited = true;
		autosave.change(fields());
	}
```

**3c. Add the announcement state and its two effects**, immediately after the existing
`engine.subscribe` effect (the one ending around line 165) and before the `statusText` `$derived`:

```ts
	/**
	 * What a screen reader hears. Deliberately not `statusText`: the chip flips pending → shared on
	 * every keystroke pause and a polite live region speaks every flip, which is one announcement
	 * per typing gap for a whole dictation session (UX-AUDIT Findings #6). This region carries
	 * settled outcomes only, so re-settling writes back the same string and says nothing.
	 */
	let announcement = $state('');
	/** Set by the first change of this session. Opening an old story announces nothing. */
	let edited = $state(false);
	/** Set when a save has been unsettled long enough that silence would be the wrong answer. */
	let stalled = $state(false);

	// Anchored to the *edge* into `pending`: Svelte skips this effect when `chip` is reassigned its
	// current value, so typing on through a pending save does not restart the clock. Any settle
	// re-runs it down the `!== 'pending'` branch and clears the flag.
	$effect(() => {
		if (chip !== 'pending') {
			stalled = false;
			return;
		}
		const timer = setTimeout(() => (stalled = true), STALL_AFTER_MS);
		return () => clearTimeout(timer);
	});

	// Reads `announcement` untracked and writes it: tracking its own output here would be a loop.
	// `chip`, `edited`, and `stalled` are the tracked inputs.
	$effect(() => {
		announcement = nextAnnouncement(untrack(() => announcement), { chip, edited, stalled });
	});
```

Invariants this wiring must preserve — all four are silent failures if broken:
- The two effects must stay **separate**. One effect that both reads and writes `stalled` self-
  triggers; Svelte 5 will either loop or raise `state_unsafe_mutation`.
- `announcement` must be read through `untrack` inside its own effect, for the same reason.
- The stall timer's cleanup is the returned closure — do **not** hoist it into the `onMount` teardown
  at line 118, which is for the `visibilitychange` listener and `autosave.dispose()`.
- Do not make `announcement` a `$derived`. It is a reducer over its own previous value, which
  `$derived` cannot express.

**3d. Replace the single status paragraph.** At lines 178-180 the markup is currently:

```svelte
	<!-- aria-live="polite" so the chip is announced without stealing focus, and it stays a chip:
		 a failed save is a status, never a dialog (UX-PRINCIPLES §13). -->
	<p class="min-h-6 text-neutral-600" aria-live="polite" data-testid="save-status">{statusText}</p>
```

Replace those three lines with:

```svelte
	<!-- Two regions, one status. The chip stays a chip (a failed save is a status, never a dialog —
		 UX-PRINCIPLES §13) but is hidden from assistive tech, because its pending → shared churn is
		 what made the old single live region speak on every keystroke pause. The sr-only region
		 below carries the same truth at a cadence somebody can write through. -->
	<p class="min-h-6 text-neutral-600" aria-hidden="true" data-testid="save-status">{statusText}</p>
	<p class="sr-only" role="status" aria-live="polite" data-testid="save-announcement">
		{announcement}
	</p>
```

The `save-status` testid, its classes, and its text are unchanged, which is what keeps the twelve
existing e2e assertions in `frontend/e2e/{conflict,journaler,offline,prompt-loop,public-private-questions,question-waiting,viewer}.ts|spec.ts`
passing — Playwright's `getByTestId` + `toHaveText` read the DOM and are indifferent to `aria-hidden`.

---

### Step 4 — Unit-test the cadence rule

**Model:** haiku — a whole new test file generated mechanically from the Tests table below, against a
pure function with no timers or DOM; every mistake is caught by `vitest` or `svelte-check`.

Create `frontend/src/lib/journaler/saveAnnouncement.test.ts`. Import
`{ nextAnnouncement, STALL_AFTER_MS }` from `$lib/journaler/saveAnnouncement` and `{ strings }` from
`$lib/strings`; import `{ describe, expect, it }` from `vitest`. No fake timers are needed — the
function takes `stalled` as a boolean input. Write one `it` per row of the **Cadence rule** table in
the Tests section, using its exact name. Add a leading file docstring in the house style stating that
the silent cases are the point of the module: a returned-unchanged string is a DOM write Svelte
discards, which is what buys the silence. Also assert `STALL_AFTER_MS === 8000` in the stall test so
the constant cannot drift unnoticed.

---

### Step 5 — Component tests for the two regions

**Model:** sonnet — testing-library + Dexie + `vi.waitFor` interplay and a MutationObserver assertion;
needs judgment about what to await, not transcription.

File: `frontend/src/lib/components/EntryEditor.svelte.test.ts` (106 lines). Keep the existing mocks
and `beforeEach` exactly as they are (`$lib/sync/engine` and `$lib/sync/api` stubbed; `db.entries` and
`db.outbox` cleared). Append a new `describe('the autosave announcement', ...)` block with the three
tests named in the **Composer regions** table below.

Notes for the implementer:
- Mount with `props: { entry: null, journalId: JOURNAL }` for the typing tests; for the
  "opening an old story" test pass a seeded `entry` object with an `id`, `title`, `body`, and
  `occurred_precision: 'unknown'`, and assert the announcement stays `''` after a `vi.waitFor` that
  gives the `chipFor` promise a chance to settle.
- Drive a save with `fireEvent.input` on `screen.getByTestId('entry-body')` followed by
  `fireEvent.blur`, which calls `autosave.flush()` — the same pattern the existing audience-notice
  tests use, and it avoids depending on the 1200 ms debounce.
- For the "announces once across two save cycles" test, attach a `MutationObserver` to
  `screen.getByTestId('save-announcement')` with `{ childList: true, characterData: true, subtree: true }`
  **after** the first announcement has landed, then run a second input+blur cycle and assert the
  observer recorded no mutations and the text is still `strings.editor.announceShared`. That
  assertion is the regression guard for Findings #6 itself; a plain text-equality check would pass
  even if the region flickered through "Saving…" and back.

---

### Step 6 — Close the audit finding in the docs

**Model:** sonnet — small, but it must not overclaim: the manual screen-reader run has not happened
yet, and the audit row has to say so.

**`docs/UX-AUDIT.md`** — the Findings row `| 6 | polish | journaler-home | §20 | …` at line 237.
Replace its **Disposition** cell (currently begins "Ticketed, not fixed: `docs/FUTURE-IDEAS.md` ›…")
with:

> Fixed, pending manual confirmation: the visible chip keeps its `pending → shared` churn but is now
> `aria-hidden`, and a separate `sr-only` `role="status"` region (`save-announcement`) carries settled
> outcomes only (`frontend/src/lib/journaler/saveAnnouncement.ts`), so a dictation session is silent
> after the first save instead of speaking on every keystroke pause. The cadence is asserted in
> `saveAnnouncement.test.ts` and `EntryEditor.svelte.test.ts`; it still owes the screen-reader
> confirmation run scripted in `plans/quiet-autosave-announcements/quiet-autosave-announcements.md`
> › Manual validation.

Also update the §20 row at line 70, where the sentence "The manual pass raised two open findings (#5,
#6), both severity `polish`…" now overstates what is open: change it to name #5 as the remaining open
finding and #6 as fixed-pending-confirmation.

**`docs/FUTURE-IDEAS.md`** — leave the bullet at lines 146-151 in place for now but replace its final
sentence ("Candidate fix: … not a developer's guess.") with a pointer to the shipped fix and the
outstanding manual run, so the parking lot does not advertise a defect that no longer exists:

> Fixed in `plans/quiet-autosave-announcements/`: the announced text now carries settled outcomes
> only. Delete this bullet once the Manual validation run in that plan passes with a real screen
> reader.

Do not delete the bullet in this step — the file's own preamble reserves it for capability the app
does not have, and until a screen-reader user has confirmed the cadence, this is still an open
question rather than a closed one.

## Tests

Shared fixtures: none needed for Step 4 (pure function). Step 5 reuses the existing mocks and
`beforeEach` at the top of `frontend/src/lib/components/EntryEditor.svelte.test.ts` (real Dexie mirror
and outbox; only `$lib/sync/engine` and `$lib/sync/api` stubbed).

### Cadence rule — `frontend/src/lib/journaler/saveAnnouncement.test.ts`

| Test name | Setup | Expected result |
|---|---|---|
| `says nothing until the writer has changed something` | `nextAnnouncement('', { chip: 'shared', edited: false, stalled: false })` | `''` — opening an existing story is silent |
| `announces the outcome once the first save settles` | `nextAnnouncement('', { chip: 'shared', edited: true, stalled: false })` | `strings.editor.announceShared` |
| `returns the identical string when the same outcome settles again` | `nextAnnouncement(strings.editor.announceShared, { chip: 'shared', edited: true, stalled: false })` | `strings.editor.announceShared` — asserted with `toBe`, so the caller's write is a no-op |
| `holds the previous outcome while a save is pending` | `nextAnnouncement(strings.editor.announceShared, { chip: 'pending', edited: true, stalled: false })` | `strings.editor.announceShared`, **not** `''` and not `strings.editor.savingPending` |
| `announces the on-device outcome when the save has not shared yet` | `nextAnnouncement(strings.editor.announceShared, { chip: 'local', edited: true, stalled: false })` | `strings.editor.announceSavedLocally` — an outcome flip is worth speaking |
| `announces a stalled save, then stays quiet while it is still stalled` | Call with `{ chip: 'pending', edited: true, stalled: true }` from `''`, then again from the result | first `strings.editor.announceStillSaving`; second call returns the same string; `STALL_AFTER_MS` is `8000` |
| `announces the outcome when a stalled save finally settles` | `nextAnnouncement(strings.editor.announceStillSaving, { chip: 'shared', edited: true, stalled: false })` | `strings.editor.announceShared` |
| `holds its ground when there is nothing written yet` | `nextAnnouncement(strings.editor.announceShared, { chip: 'hidden', edited: true, stalled: false })` | `strings.editor.announceShared` |

### Composer regions — `frontend/src/lib/components/EntryEditor.svelte.test.ts`

| Test name | Setup | Expected result |
|---|---|---|
| `says nothing when an existing story is opened` | Mount with a seeded `entry` prop and no interaction; `vi.waitFor` past the `chipFor` promise | `screen.getByTestId('save-announcement')` has empty text content |
| `announces once, not on every keystroke pause` | Mount with `entry: null`; input + blur, wait for the announcement to read `strings.editor.announceShared`; attach a `MutationObserver`; input + blur a second time and wait for the new save to land in the outbox | The observer records **zero** mutations and the text is still `strings.editor.announceShared` |
| `keeps the visible chip out of the screen reader while it still reads Saving…` | Mount with `entry: null`; fire an input event | `save-status` has `aria-hidden="true"`, has no `aria-live` attribute, and its text becomes `strings.editor.savingPending`; `save-announcement` has `role="status"` and `aria-live="polite"` |

Existing suites that must stay green unmodified (they assert the *visible* chip's text and are the
reason Step 3d leaves `save-status` alone): `frontend/e2e/conflict.ts:50,60`,
`frontend/e2e/journaler.ts:113,126`, `frontend/e2e/offline.spec.ts:105,115`,
`frontend/e2e/prompt-loop.spec.ts:132`, `frontend/e2e/public-private-questions.spec.ts:89-90`,
`frontend/e2e/question-waiting.spec.ts:68`, `frontend/e2e/viewer.ts:195-196`.

## Verification

Run from `c:\Users\localuser\dev\evertold` (each `just` target wraps the `frontend/` npm script):

```powershell
just test-web                                  # vitest --run: the two new suites + strings.copy.test.ts
just lint-web                                  # prettier --check . && eslint . (0 warnings)
npm --prefix frontend run check                # svelte-check, TypeScript strict
just test-e2e                                  # Playwright: the twelve save-status assertions above
```

A targeted loop while implementing:

```powershell
npm --prefix frontend run test:unit -- --run src/lib/journaler/saveAnnouncement.test.ts
npm --prefix frontend run test:unit -- --run src/lib/components/EntryEditor.svelte.test.ts
npm --prefix frontend run test:unit -- --run src/lib/strings.copy.test.ts
```

Do not hand-fix prettier/eslint-fixable findings (import order, quotes, wrapping) — run
`npm --prefix frontend run format`.

Then hand the change to the **qa-boundary-tester** agent per the user-global workflow before
committing.

## Manual validation

This is the part of Findings #6 that code cannot close. The audit's own disposition says the right
cadence "needs a screen-reader user's judgment, which this phase does not have on hand" — this script
is what gives a later session that judgment in a form it can act on. Run it exactly as numbered and
record the answers in `docs/UX-AUDIT.md`'s Manual validation notes.

**Setup.** Start the servers for LAN access (`just dev-api-lan <IP>`, `just dev-web-lan`; get `<IP>`
from `ipconfig`). Claim a Journaler link on the device under test.

### A. NVDA on Windows (Firefox or Chrome)

1. Turn NVDA on. Open the app and sign in as the Journaler. Tap **Write**.
2. Put the cursor in the story box and type a sentence of roughly twenty words at a natural pace,
   pausing between phrases the way dictation does. **Count the announcements.**
   - *Expected:* exactly one — "Your story is saved and shared with your family." — after the first
     phrase settles. Nothing further while you keep typing.
   - *Failure to record:* any repeat, or hearing "Saving…" at all.
3. Keep typing for a full two minutes without leaving the box. *Expected:* still silent.
4. Turn Wi-Fi and mobile data off. Type another sentence. *Expected:* one announcement — "Saved on
   this device. It will share with your family when you are back online."
5. Turn the network back on and wait for the sync to settle. *Expected:* one announcement — back to
   "Your story is saved and shared with your family."
6. Navigate to the status line with NVDA's element-by-element browsing (`↓`). *Expected:* the status
   is reachable and reads as a sentence; the visible "Shared ✓" chip is **not** double-read and no
   "check mark" is spoken.

### B. TalkBack on Android (Chrome)

Repeat A1-A6 on a real Android phone with the app installed to the home screen. Step A4's airplane-
mode equivalent is Settings → Network & internet → turn Wi-Fi off, mobile data off.

### C. The judgment questions — the actual point of the run

Ask the screen-reader user, and write the answers down verbatim:

1. Was the single confirmation at the start of writing enough reassurance, or did the long silence
   make you doubt your words were being kept?
2. If it was not enough: what would you want to hear, and how often? (This is the only evidence that
   would justify revisiting the "periodic reassurance" option this plan rejected.)
3. When the phone went offline, did the announcement arrive soon enough to be useful?
4. Was the eight-second "Still saving your story" ever heard, and if so, was it welcome or alarming?

### D. Closing the finding

If A, B, and C1 all pass: delete the Findings #6 bullet from `docs/FUTURE-IDEAS.md` (lines 146-151),
and update the `docs/UX-AUDIT.md` row from "Fixed, pending manual confirmation" to fixed, naming the
tester and the date in the same form as the §20 row's existing "Manual: NVDA (Windows) + TalkBack
(Android), Gene, 8/13/26." If C2 produces a concrete counter-request, that is a new
`/plan-feature` — not a patch to this one.
