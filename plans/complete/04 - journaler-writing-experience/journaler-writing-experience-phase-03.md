# Plan: Journaler writing experience — Phase 3: Editor (autosave + memory date)

## Phase Context

Phase 3 of 5. Phase 2 delivered the `(journaler)` shell, the typed entry client
(`frontend/src/lib/api/entries.ts`), the XL-text preference, and Home.
This phase builds the writing surface itself: the autosave engine, the localStorage
belt-and-suspenders cache, the era-shortcut helper, the fuzzy memory date picker, and the
write/edit screens they compose into.
Run this after `journaler-writing-experience-phase-02.md` is complete and all its tests pass.
Strategy index: `plans/journaler-writing-experience/strategy-journaler-writing-experience.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

UX-PRINCIPLES §11 is absolute: autosave everything, and **no unsaved-changes modal may
exist**. `CLAUDE.md` reinforces it — "a local unsynced draft must never be silently lost".
That makes the autosave engine the highest-risk code in this whole feature, so it is built as
a pure, injectable, fully unit-tested module rather than as effects scattered through a
component. The memory date picker embodies the fuzzy date model already present in
`OccurredPrecision` (exact | year | range | era | unknown) and must never block saving.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Entry client | `createEntry`, `patchEntry`, `getEntry`, `Entry`, `OccurredPrecision` — `frontend/src/lib/api/entries.ts` |
| Journal client | `listJournals` — `frontend/src/lib/api/journals.ts` |
| Error type | `ApiError` — `frontend/src/lib/api/client.ts` |
| Copy module | `frontend/src/lib/strings.ts` |
| Shell + touch tokens | `frontend/src/routes/(journaler)/+layout.svelte`, `frontend/src/routes/layout.css` |
| Storage-guard pattern | `safeStorage()` in `frontend/src/lib/journaler/prefs.ts` — reuse the same guarded shape |
| Fuzzy-date column semantics | `Entry.occurred_precision/start/end/era_label` — `backend/src/evertold/models/entry.py` |
| Patch semantics | `EntryPatch._reject_explicit_nulls` — `backend/src/evertold/api/schemas.py` |

## Approach

`autosave.ts` is a factory — `createAutosave({ saveFn, delayMs, now })` — returning
`{ change, flush, status, dispose }`. It knows nothing about HTTP or Svelte: `saveFn` is
injected, which is precisely the seam phase 5 uses to swap the direct `PATCH` for the Dexie
outbox without touching the editor. Timers are injected too, so Vitest drives it with fake
timers and no real waiting.

Two rules make it safe rather than merely debounced. First, **flush is coalescing, not
cancelling**: a flush during an in-flight save queues the newest value rather than dropping
it, so the last keystroke always reaches the server. Second, **failure never clears the dirty
state** — a failed save leaves the value pending and the localStorage mirror intact, so a
reload recovers it. Status is a plain string union the editor renders as a quiet chip
(§13: offline is a status, never a dialog).

The draft is created server-side on the **first change**, not on mount, so tapping Write and
backing out leaves no empty rows behind. Until that create resolves, changes accumulate
locally and are applied to the freshly created entry.

`eras.ts` is a pure function of `(birthYear, now)`. With a birth year it emits life-stage
shortcuts with real year ranges; without one it emits plain decades. Phase 7 passes the real
birth year; this phase passes `null`.

## Implementation Steps

### Step 1 — Editor and date-picker copy
**Model:** haiku — pure copy, fully specified.

Modify `frontend/src/lib/strings.ts`, adding after the `settings` block:

```ts
	editor: {
		titleLabel: 'Give it a title (optional)',
		titlePlaceholder: 'Untitled',
		bodyLabel: 'Your story',
		bodyPlaceholder: 'Start anywhere. There is no wrong way to begin.',
		savingIdle: '',
		savingPending: 'Saving…',
		savingSaved: 'Saved',
		// §13: quiet failure. This is a chip, never a dialog, and it promises a retry.
		savingFailed: "We couldn't save that yet. We'll keep trying.",
		back: 'Back'
	},
	memoryDate: {
		heading: 'When did this happen?',
		explain: "If you're not sure, that's fine — you can leave it or change it later.",
		unknown: "I'm not sure",
		exact: 'A particular day',
		year: 'A year',
		range: 'Between two years',
		era: 'A time in my life',
		dayLabel: 'The day',
		yearLabel: 'The year',
		fromLabel: 'From year',
		toLabel: 'To year',
		eraLabel: 'Which time?',
		summaryUnknown: 'No date yet',
		summaryExact: (day: string) => day,
		summaryYear: (year: number) => `${year}`,
		summaryRange: (from: number, to: number) => `${from} to ${to}`,
		summaryEra: (era: string) => era
	},
```

### Step 2 — The autosave engine
**Model:** opus — the single highest-risk module in the feature; a silent failure here loses a memory.

Create `frontend/src/lib/journaler/autosave.ts`:

```ts
/**
 * Debounced autosave with coalescing flush.
 *
 * UX-PRINCIPLES §11 forbids any unsaved-changes modal, which means nothing may ever depend
 * on the writer confirming anything — the engine alone is responsible for getting the last
 * keystroke to the server. Two rules make that true:
 *
 *  1. A flush that arrives while a save is in flight does not cancel or drop; it queues the
 *     newest value and runs again when the in-flight save settles. Dropping it would lose
 *     exactly the final edit someone made before navigating away.
 *  2. A failed save leaves the value dirty. It is never marked saved on a rejection, so the
 *     next change (or flush) retries it and the local mirror stays authoritative.
 *
 * `saveFn` is injected so phase 5 can replace the direct PATCH with the offline outbox
 * without the editor changing at all.
 */
export type AutosaveStatus = 'idle' | 'pending' | 'saved' | 'failed';

export interface AutosaveOptions<T> {
	/** Persists a value. Rejecting marks the save failed and keeps the value dirty. */
	saveFn: (value: T) => Promise<unknown>;
	/** Quiet period after the last change before saving. */
	delayMs?: number;
	/** Called on every status transition, so a component can render the chip. */
	onStatus?: (status: AutosaveStatus) => void;
}

export interface Autosave<T> {
	/** Record a new value and restart the debounce window. */
	change(value: T): void;
	/** Save any pending value now. Resolves once nothing is left in flight or queued. */
	flush(): Promise<void>;
	status(): AutosaveStatus;
	/** Cancel the pending timer. Does NOT flush — callers that need the value saved must
	 *  await `flush()` first. */
	dispose(): void;
}

export const DEFAULT_DELAY_MS = 1200;

export function createAutosave<T>(options: AutosaveOptions<T>): Autosave<T> {
	const { saveFn, delayMs = DEFAULT_DELAY_MS, onStatus } = options;

	let timer: ReturnType<typeof setTimeout> | null = null;
	let pending: { value: T } | null = null;
	let inFlight: Promise<void> | null = null;
	let status: AutosaveStatus = 'idle';

	function setStatus(next: AutosaveStatus): void {
		if (status === next) return;
		status = next;
		onStatus?.(next);
	}

	function clearTimer(): void {
		if (timer !== null) {
			clearTimeout(timer);
			timer = null;
		}
	}

	async function run(): Promise<void> {
		// Loop rather than recurse: changes that land mid-save are picked up on the next
		// pass, so the final value always wins and the stack stays flat.
		while (pending !== null) {
			const { value } = pending;
			pending = null;
			try {
				await saveFn(value);
				// Only clean if nothing new arrived while this was in flight.
				if (pending === null) setStatus('saved');
			} catch {
				// Keep it dirty: put the value back unless a newer one already replaced it.
				if (pending === null) pending = { value };
				setStatus('failed');
				return;
			}
		}
	}

	function start(): Promise<void> {
		if (inFlight !== null) return inFlight;
		inFlight = run().finally(() => {
			inFlight = null;
		});
		return inFlight;
	}

	return {
		change(value: T): void {
			pending = { value };
			setStatus('pending');
			clearTimer();
			timer = setTimeout(() => {
				timer = null;
				void start();
			}, delayMs);
		},

		async flush(): Promise<void> {
			clearTimer();
			// Await the in-flight save first, then run again for anything queued behind it.
			if (inFlight !== null) await inFlight;
			if (pending !== null) await start();
		},

		status: () => status,

		dispose(): void {
			clearTimer();
		}
	};
}
```

### Step 3 — Autosave tests
**Model:** sonnet — fake-timer async tests are subtle enough to warrant more than mechanical generation.

Create `frontend/src/lib/journaler/autosave.test.ts` using `vi.useFakeTimers()`. Cover every
row of the autosave block in the Tests table below. Note the pattern for advancing past the
debounce *and* letting the promise microtasks settle:

```ts
await vi.advanceTimersByTimeAsync(DEFAULT_DELAY_MS);
```

### Step 4 — Era shortcuts
**Model:** opus — date arithmetic with a null branch; off-by-one year boundaries are easy to get wrong.

Create `frontend/src/lib/journaler/eras.ts`:

```ts
/**
 * The "a time in my life" shortcuts on the memory date picker.
 *
 * With a birth year these are real life stages with real year ranges, which is what makes
 * "Childhood" a usable answer for someone who cannot recall a date. Without one — the state
 * this phase always runs in, since the life-facts API arrives in phase 7 — they degrade to
 * plain decades, which are still far easier to answer than a calendar.
 *
 * `era` entries store their label in `Entry.era_label` and their span in
 * `occurred_start`/`occurred_end`, so an era is searchable and sortable like any other date.
 */
export interface EraShortcut {
	/** Shown on the button and stored in `era_label`. */
	label: string;
	startYear: number;
	endYear: number;
}

/** Life stages, in years since birth, inclusive of start and exclusive of end. */
const LIFE_STAGES: ReadonlyArray<{ label: string; fromAge: number; toAge: number }> = [
	{ label: 'Childhood', fromAge: 0, toAge: 13 },
	{ label: 'Teens', fromAge: 13, toAge: 20 },
	{ label: 'Young adult', fromAge: 20, toAge: 30 },
	{ label: 'Married years', fromAge: 30, toAge: 50 },
	{ label: 'Later years', fromAge: 50, toAge: 70 }
];

const DECADES_BACK = 8;

/**
 * `now` is injected so tests are not hostage to the system clock.
 *
 * Stages are clipped to the current year: a 25-year-old must not be offered "Married years
 * (1995–2015)" ending in the future, and a stage entirely in the future is dropped.
 */
export function eraShortcuts(birthYear: number | null, now: Date): EraShortcut[] {
	const thisYear = now.getFullYear();

	if (birthYear === null || !Number.isInteger(birthYear) || birthYear > thisYear) {
		// Plain decades, newest first, starting from the decade we are currently in.
		const currentDecade = Math.floor(thisYear / 10) * 10;
		return Array.from({ length: DECADES_BACK }, (_unused, index) => {
			const start = currentDecade - index * 10;
			return { label: `The ${start}s`, startYear: start, endYear: start + 9 };
		});
	}

	return LIFE_STAGES.flatMap((stage) => {
		const startYear = birthYear + stage.fromAge;
		if (startYear > thisYear) return [];
		const endYear = Math.min(birthYear + stage.toAge - 1, thisYear);
		return [{ label: `${stage.label} (${startYear}–${endYear})`, startYear, endYear }];
	});
}
```

Create `frontend/src/lib/journaler/eras.test.ts` per the Tests table.

### Step 5 — localStorage draft cache
**Model:** sonnet — small and fully specified, modelled on the existing `prefs.ts` guard pattern.

Create `frontend/src/lib/journaler/draftCache.ts`. Reuse the guarded-storage shape from
`prefs.ts` (extract `safeStorage` into this module too rather than importing across — or, if
`/implement-plan` prefers, lift `safeStorage` into `frontend/src/lib/journaler/storage.ts`
and import it in both; zero duplication is the `CLAUDE.md` rule, so prefer the lift).

```ts
export interface CachedDraft {
	entryId: string | null;
	title: string | null;
	body: string;
	savedAt: number;
}
```

Exports: `readDraft(key: string): CachedDraft | null`, `writeDraft(key: string, draft: CachedDraft): void`,
`clearDraft(key: string): void`. Key format: `evertold.draft.${entryId ?? 'new'}`.
Malformed JSON returns `null` rather than throwing — a corrupt cache must not break the editor.
Add `frontend/src/lib/journaler/draftCache.test.ts`.

### Step 6 — Memory date picker
**Model:** opus — five-mode state machine feeding three nullable columns; wrong output corrupts entry data.

Create `frontend/src/lib/components/MemoryDatePicker.svelte`.

- Props: `precision: OccurredPrecision`, `start: string | null`, `end: string | null`,
  `eraLabel: string | null`, `birthYear: number | null` (callers pass `null` this phase), and
  `onchange: (value: { occurred_precision, occurred_start, occurred_end, era_label }) => void`.
- Mode selector: five radio inputs with real `<label>`s and `min-h-touch`, in this order —
  "I'm not sure" (default, checked when `precision === 'unknown'`), "A particular day",
  "A year", "Between two years", "A time in my life". Radios, not a dropdown: the current
  answer must be readable without opening anything.
- Each mode reveals only its own inputs:
  - `exact` → one `<input type="date">`; emits `occurred_start = the date`, `occurred_end = null`.
  - `year` → one `<input type="number" inputmode="numeric">`; emits
    `occurred_start = "YYYY-01-01"`, `occurred_end = "YYYY-12-31"`.
  - `range` → two year inputs; emits `"FROM-01-01"` / `"TO-12-31"`. If from > to, swap them
    before emitting rather than showing an error — §12 prefers forgiveness over confrontation.
  - `era` → the `eraShortcuts(birthYear, new Date())` buttons, each `min-h-touch`; the chosen
    one emits `era_label = label`, `occurred_start = "startYear-01-01"`,
    `occurred_end = "endYear-12-31"`.
  - `unknown` → no inputs; emits all three date fields `null` and `era_label = null`.
- **Never blocks saving.** No validation gate, no required attributes, no error state that
  prevents `onchange` from firing. A half-typed year simply does not emit until it parses as
  a 4-digit integer.
- `era_label` is cleared whenever the mode is not `era`, so a stale label never survives a
  mode switch.
- Every input has an associated `<label>`; the group is a `<fieldset>` with a `<legend>` of
  `strings.memoryDate.heading`.
- `data-testid`: `memory-date`, `memory-date-mode-{unknown|exact|year|range|era}`,
  `memory-date-year`, `memory-date-era-option`.

### Step 7 — The editor screen
**Model:** opus — composes autosave, the cache, and draft creation; the §11 invariant lives or dies here.

Create `frontend/src/lib/components/EntryEditor.svelte`, used by both routes in Step 8.

- Props: `entry: Entry | null` (null = a brand-new entry), `journalId: string`.
- State: `title`, `body`, and the four date fields, seeded from `entry` when present.
- **Draft creation on first change**: if `entry` is null, the first `change` calls
  `createEntry(journalId, { body })` and stores the returned id. Concurrent first changes must
  not create two rows — guard with a single in-progress promise that later changes await.
- One `createAutosave` instance whose `saveFn` writes the cache first, then `patchEntry`:
  ```ts
  const autosave = createAutosave<EntryFields>({
  	saveFn: async (fields) => {
  		writeDraft(cacheKey(), { entryId, title: fields.title, body: fields.body, savedAt: Date.now() });
  		const id = await ensureEntryId(fields);
  		await patchEntry(id, fields);
  		clearDraft(cacheKey());
  	},
  	onStatus: (next) => (saveStatus = next)
  });
  ```
  Writing the cache *before* the network call is the point: if the request never lands, the
  text is already on disk.
- Flush triggers, all three: `on:blur` of the textarea and title, `beforeNavigate` (SvelteKit),
  and `visibilitychange` when the document becomes hidden — the only reliable signal on iOS
  when someone switches apps. Never `beforeunload` with a prompt; §11 forbids the dialog.
- On mount, if a cached draft exists for this key and is newer than `entry.updated_at`, restore
  its text into the fields and immediately mark the autosave dirty so it re-saves. Never
  discard the cached copy silently.
- The writing surface: `<textarea>` with `class="min-h-[50vh] w-full text-lg"` and an explicit
  `font-size: 1.125rem` floor. **≥16px is mandatory** — anything smaller makes iOS Safari zoom
  the viewport on focus and the writer loses their place. No formatting toolbar; plain
  paragraphs only. `autocapitalize="sentences" autocorrect="on" spellcheck="true"`.
- The title `<input>` is optional and clearly labelled as such.
- `<MemoryDatePicker>` below the body, wired to the same autosave `change`.
- A quiet status chip rendering `strings.editor.saving*` from `saveStatus`, with
  `aria-live="polite"` and `data-testid="save-status"`. No dialog, ever, on failure.
- `data-testid`: `entry-editor`, `entry-title`, `entry-body`.

Publishing, the Private override, and the confirmation are **phase 4** — this phase's editor
leaves the entry a draft. Leave a clearly marked slot in the markup where phase 4's save bar
mounts.

### Step 8 — The write and edit routes
**Model:** sonnet — thin route wrappers around the Step 7 component.

Create `frontend/src/routes/(journaler)/write/+page.svelte`:
- On mount, `listJournals()` and pick the one whose `journaler_person_id` matches the signed-in
  person. On failure show `strings.errors.offline`; while loading show `strings.errors.loading`.
- Render `<EntryEditor entry={null} journalId={journal.id} />`.

Create `frontend/src/routes/(journaler)/entries/[id]/edit/+page.svelte`:
- On mount, `getEntry(page.params.id)`; render `<EntryEditor {entry} journalId={entry.journal_id} />`.
- A 404 renders a kind not-found message from `strings.errors.generic`, never a crash.

## Tests

Vitest units. No component harness exists in this project (see the note in
`frontend/e2e/audiences.spec.ts`), so the components are covered by phase 5's Playwright specs;
these tests cover the pure modules.

| Test name | Setup | Expected result |
|---|---|---|
| `autosave saves once after the debounce window` | 3 rapid `change` calls, advance past `DEFAULT_DELAY_MS` | `saveFn` called exactly once, with the **third** value |
| `autosave does not save before the window elapses` | 1 `change`, advance `DEFAULT_DELAY_MS - 1` | `saveFn` not called; status `'pending'` |
| `flush saves immediately without waiting` | `change`, then `await flush()` with no timer advance | `saveFn` called once; status `'saved'` |
| `flush is a no-op when nothing is pending` | `flush()` on a fresh instance | `saveFn` never called; status stays `'idle'` |
| `a change during an in-flight save is not dropped` | `saveFn` returns a deferred promise; `change(a)`, flush, `change(b)` mid-flight, resolve | `saveFn` called with `a` then `b`; final status `'saved'` |
| `a failed save leaves the value dirty` | `saveFn` rejects once; `change`, flush | Status `'failed'`; a subsequent `flush()` retries the **same** value |
| `a failed save recovers on the next change` | Reject once then resolve; `change(a)`, flush, `change(b)`, flush | Final status `'saved'`; last call carries `b` |
| `dispose cancels the pending timer` | `change`, `dispose()`, advance past the window | `saveFn` never called |
| `eraShortcuts falls back to decades without a birth year` | `eraShortcuts(null, new Date('2026-07-20'))` | 8 entries, first `label === 'The 2020s'`, `startYear === 2020`, `endYear === 2029` |
| `eraShortcuts builds life stages from a birth year` | `eraShortcuts(1945, new Date('2026-07-20'))` | First is `Childhood (1945–1957)`; `startYear === 1945`, `endYear === 1957` |
| `eraShortcuts clips a stage to the current year` | `eraShortcuts(2010, new Date('2026-07-20'))` | The `Teens` entry ends at `2026`, not `2029` |
| `eraShortcuts drops stages entirely in the future` | `eraShortcuts(2020, new Date('2026-07-20'))` | No `Married years` entry; `Childhood` present |
| `eraShortcuts falls back for a future birth year` | `eraShortcuts(2099, new Date('2026-07-20'))` | Decade list, not life stages |
| `readDraft returns null for a missing key` | Empty storage | `null` |
| `readDraft returns null for malformed JSON` | Storage holds `'{not json'` | `null`, no throw |
| `writeDraft then readDraft round-trips` | Write a draft, read it back | Deep-equal to what was written |
| `clearDraft removes the entry` | Write then clear then read | `null` |

## Verification

```bash
cd frontend
npm run test
npm run check
npm run lint
npm run build
```

Manual smoke (`npm run dev`, iPhone viewport in devtools):

1. `/write` → type a paragraph → the chip reads "Saving…" then "Saved".
2. Hard-reload the page → navigate to the entry → the text is intact.
3. Type, then immediately kill the network in devtools → the chip reads the kind failure copy,
   **no dialog appears**, and reloading still shows the text (localStorage mirror).
4. Focus the body on a real iPhone viewport → the page must **not** zoom.
5. Set a memory date via a decade shortcut, then switch back to "I'm not sure" → saving is
   never blocked and `era_label` clears.
