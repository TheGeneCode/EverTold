## Phase Context
Phase 3 of 5. Phase 1 added `queuePhoto` (`frontend/src/lib/sync/uploads.ts`), dimensions on the
upload path, and `setCaption`/`restoreAttachment`. Phase 2 added `preparePhoto`
(`#lib/photos/prepare.ts`), `readTakenDate` (`#lib/photos/exif.ts`) and `suggestMemoryDate`
(`#lib/photos/dateSuggestion.ts`). This phase adds the capture UI to the entry editor: an "Add a
photo" button, the on-device "still on this phone" list generalised from recordings to photos,
and the "Use that date?" suggestion. Uploaded photos are *displayed* in phase 4.
Strategy: `plans/photos-on-entries/strategy-photos-on-entries.md`.
Run after `photos-on-entries-phase-02.md` (and phase 1) are complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>`, which resumes
from its checkpoint.

# Plan: Photos on entries — capture UI

## Context
A Journaler should be able to tap one button, pick or take a photo, and trust that it is safe.
It must be safe even offline or with the app closed straight after. The photo is prepared on the
device, written to IndexedDB, and only then sent. If the photo carries a believable "taken on"
date and the memory is undated, the editor offers that date. It never applies the date silently.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Recorder → ensureEntry → queue → onqueued pattern | `frontend/src/lib/components/VoiceRecorder.svelte::persist` (lines ~80-105) |
| Pending/stuck list to generalise | `frontend/src/lib/components/PendingRecordings.svelte` (116 lines) + `PendingRecordings.svelte.test.ts` |
| Editor host | `frontend/src/lib/components/EntryEditor.svelte`: `ensureEntryId` (~78), `pendingKey`/`onRecordingQueued` (~128-137), `memoryDate` state (~54), `onMemoryDateChange` (~178), recorder markup (~323-349), `MemoryDatePicker` (~351) |
| Date picker seeds once (`untrack`) | `frontend/src/lib/components/MemoryDatePicker.svelte` lines 31-42. A new value from the parent is NOT picked up without a re-mount |
| Format a `YYYY-MM-DD` memory date without a day shift | `import { calendarDateLabel } from '#lib/journaler/entryDisplay.ts'` |
| Prepare / queue / suggest | `import { preparePhoto, PhotoUnreadableError } from '#lib/photos/prepare.ts'`; `import { queuePhoto } from '#lib/sync/uploads.ts'`; `import { suggestMemoryDate } from '#lib/photos/dateSuggestion.ts'` |
| Kick a sync after queueing | `import { engine } from '#lib/sync/engine.ts'` → `engine.syncNow()` |
| Copy module | `frontend/src/lib/strings.ts` (`voice` block ~906-943) |
| Editor test analogue | `frontend/src/lib/components/EntryEditorVoice.svelte.test.ts` |
| Tests referencing pending testids | `frontend/e2e/voice-recording.spec.ts` lines 38/44/54 (`pending-recording`), `EntryEditorVoice.svelte.test.ts` line 98 |

## Approach
`PhotoPicker.svelte` owns one secondary button and a hidden `<input type="file" accept="image/*"
multiple>`. There is no `capture` attribute, so iOS offers camera *and* library. Each file is
prepared first and only then calls `ensureEntry()`, so an unreadable file never creates an empty
memory. Files are processed one at a time to keep peak memory to one decoded image. The pending
list is renamed to `PendingUploads.svelte` and renders a photo row or a recording row per mime.
It keeps exactly the save-a-copy/release safety flow, so photos and recordings share one
"still on this phone" story. The date suggestion is a separate small banner just above the date
picker. Accepting it calls the editor's existing `onMemoryDateChange` (the autosave path) and
re-mounts the picker with `{#key}` so it shows the new date. Rejected: auto-applying the EXIF date
(scan dates lie), and a separate `PendingPhotos` component (duplicates the stuck/release flow).

## Implementation Steps
**Model profile:** 0 opus · 6 sonnet · 0 haiku

### Step 1 — Copy
**Model:** sonnet — strings only, but wording matters.
`C:\Users\localuser\dev\evertold\frontend\src\lib\strings.ts`. Add a top-level `uploads` block and a
`photos` block next to `voice`, then remove `voice.pendingHeading`. Its only reader is
`PendingRecordings.svelte`, which step 3 replaces.
```ts
uploads: {
	pendingHeading: 'Still on this phone'
},
photos: {
	add: 'Add a photo',
	preparing: 'Getting your photo ready…',
	added: (count: number) =>
		count === 1
			? "Your photo is saved on this phone. We'll send it along as soon as we can."
			: `${count} photos are saved on this phone. We'll send them along as soon as we can.`,
	unreadable:
		"We couldn't open that picture on this device. If it's on an iPhone, try adding it from the iPhone.",
	addFailed: "We couldn't put that photo away. Please try again.",
	pendingAlt: 'A photo waiting to be sent',
	dateSuggestion: (when: string) =>
		`This photo looks like it was taken on ${when}. Is that when this memory happened?`,
	useDate: 'Yes, use that date',
	noThanks: 'No thanks',
	stuck: {
		tooBig: "This photo is too large for us to take. Please save a copy so it isn't lost.",
		format: "We couldn't read this photo. Please save a copy so it isn't lost.",
		full: "This memory already has as many photos and recordings as it can hold. Please save a copy so it isn't lost.",
		gone: "This memory was removed, so the photo couldn't be added. Please save a copy.",
		other: "This photo couldn't be sent. Please save a copy so it isn't lost."
	}
}
```
`voice.waitingToSend`, `voice.saveCopy`, `voice.releaseCopy` are already kind-neutral and stay
where they are. Phase 4 adds the display strings.

### Step 2 — `PhotoPicker.svelte`
**Model:** sonnet — modelled on `VoiceRecorder.svelte::persist`.
New `C:\Users\localuser\dev\evertold\frontend\src\lib\components\PhotoPicker.svelte`.
```ts
interface Props {
	/** Creates the entry on first use (EntryEditor.ensureEntryId); resolves its id. */
	ensureEntry: () => Promise<string>;
	onqueued?: (row: PendingUpload) => void;
	/** The first readable EXIF date in a batch, YYYY-MM-DD. */
	ontakendate?: (taken: string) => void;
	busy?: boolean; // $bindable(false)
}
```
- Markup: a `<button type="button">` with `min-h-touch w-full rounded-xl border border-neutral-400
  px-4 text-lg` (secondary, because the screen's one primary action stays Save, UX-PRINCIPLES §7),
  label `strings.photos.add`, or `strings.photos.preparing` while `busy`, disabled while busy,
  `data-testid="photo-add"`. `onclick` → `input.click()`.
- `<input type="file" accept="image/*" multiple class="sr-only" tabindex="-1" aria-hidden="true"
  bind:this={input} onchange={onPicked} data-testid="photo-input">`. Comment: no `capture`
  attribute, so iOS offers "Take Photo" *and* "Photo Library". `image/*` (not `image/heic`) makes
  iOS Safari hand over a JPEG.
- `onPicked`: copy `Array.from(input.files ?? [])`, then clear `input.value = ''` straight away
  (so the same file can be picked again). Then `busy = true` and process files **sequentially**:
  `prepared = await preparePhoto(file)`; `entryId = await ensureEntry()`;
  `row = await queuePhoto(db, { entryId, blob: prepared.blob, width: prepared.width, height: prepared.height })`;
  `onqueued?.(row)`. Call `ontakendate?.(prepared.takenDate)` for the first non-null `takenDate`
  in the batch only. Count successes. A `PhotoUnreadableError` counts as unreadable. Anything else
  goes to `console.error` and counts as failed. **Do not stop the batch** on one bad file. In
  `finally`: `busy = false`. If any succeeded, `void engine.syncNow()`.
- Messages: `<p class="mt-2" role="status" aria-live="polite" data-testid="photo-status">` shows
  `strings.photos.added(n)` when n > 0. `<p class="mt-2 text-red-800" role="alert"
  data-testid="photo-error">` shows `unreadable` and/or `addFailed` (one line each, only if they
  occurred). Clear both at the start of each batch.
- `db` from `#lib/sync/db.ts`, as `VoiceRecorder` imports it.

### Step 3 — `PendingRecordings` → `PendingUploads`
**Model:** sonnet — rename plus a per-kind branch.
`git mv frontend/src/lib/components/PendingRecordings.svelte frontend/src/lib/components/PendingUploads.svelte`
and the same for its `.svelte.test.ts`. Then, in `PendingUploads.svelte`:
- Update the doc comment ("recordings and photos still on this device").
- `const isPhoto = (row: PendingUpload) => row.mime.startsWith('image/');`
- Section `data-testid="pending-uploads"`. Heading `strings.uploads.pendingHeading`.
- Per row: photo → `<img src={urlFor(row.id)} alt={strings.photos.pendingAlt}
  width={row.width ?? undefined} height={row.height ?? undefined} class="h-auto max-h-64 w-full
  rounded-lg object-contain">`, row `data-testid="pending-photo"`. Audio → the existing `<audio>`
  plus the clock, shown only when `row.duration_ms !== null` (phase 1's interim guard stays), with
  the row testid unchanged `pending-recording`. Shared for both: status line, save-a-copy link,
  release button.
- `stuckCopy(status, photo: boolean)`: photo → `strings.photos.stuck` with 413 → `tooBig`, 415 →
  `format`, 409 → `full`, 404 → `gone`, else `other`. Audio → today's mapping, unchanged.
- Download name: `` `${isPhoto(row) ? 'photo' : 'recording'}.${extension(row)}` ``.
- Update the importer in `EntryEditor.svelte` (step 5) and the comment in
  `frontend/src/lib/voice/clock.ts` line 2 ("pending-recordings list" → "pending-uploads list").
- In the renamed test, update the section testid. Keep every existing case.

### Step 4 — `PhotoDateSuggestion.svelte`
**Model:** sonnet — small presentational component.
New `C:\Users\localuser\dev\evertold\frontend\src\lib\components\PhotoDateSuggestion.svelte`.
Props `{ suggestion: MemoryDate; onaccept: () => void; ondismiss: () => void }`.
- Format `suggestion.occurred_start` (a `YYYY-MM-DD`) with
  `calendarDateLabel(suggestion.occurred_start, { dateStyle: 'long' })` from
  `#lib/journaler/entryDisplay.ts`. Do not inline `toLocaleDateString`: that helper formats in UTC
  so a bare ISO date (UTC midnight) does not show the day before in US time zones, and it is the
  same formatter the reading views use, so the banner and the saved memory name the same day.
- `<div role="region" aria-label={strings.photos.useDate} class="mt-4 rounded-xl border border-neutral-400 p-4" data-testid="photo-date-suggestion">`
  with a `<p class="text-lg">` holding `strings.photos.dateSuggestion(formatted)`. Two buttons in a
  `flex flex-wrap gap-3`, each `min-h-touch rounded-xl px-4 text-lg`: `useDate` (filled
  `bg-neutral-900 text-white`, `data-testid="photo-date-accept"`) and `noThanks` (bordered,
  `data-testid="photo-date-dismiss"`).

### Step 5 — Editor wiring
**Model:** sonnet — additive wiring in one component.
`C:\Users\localuser\dev\evertold\frontend\src\lib\components\EntryEditor.svelte`
- Imports: `PhotoPicker`, `PhotoDateSuggestion`, `PendingUploads` (replacing `PendingRecordings`),
  `suggestMemoryDate`.
- Rename `onRecordingQueued` → `onUploadQueued` (both pickers bump `pendingKey`).
- State: `let photoBusy = $state(false); let dateSuggestion = $state<MemoryDate | null>(null); let datePickerKey = $state(0);`
- `function onTakenDate(taken: string): void { dateSuggestion = suggestMemoryDate(taken, memoryDate, new Date()); }`
- `function acceptDateSuggestion(): void { if (!dateSuggestion) return; onMemoryDateChange(dateSuggestion); dateSuggestion = null; datePickerKey++; }`
- Markup: directly after the body `<label>` and before the `{#if voiceOffered}` block:
  `<div class="mt-4"><PhotoPicker bind:busy={photoBusy} ensureEntry={() => ensureEntryId(fields())} onqueued={onUploadQueued} ontakendate={onTakenDate} /></div>`.
  Replace `<PendingRecordings …>` with `<PendingUploads {entryId} refreshKey={pendingKey} />`.
  Directly above `MemoryDatePicker`:
  `{#if dateSuggestion}<PhotoDateSuggestion suggestion={dateSuggestion} onaccept={acceptDateSuggestion} ondismiss={() => (dateSuggestion = null)} />{/if}`.
  Wrap `MemoryDatePicker` in `{#key datePickerKey} … {/key}` with the comment: the picker
  snapshots its props once (`untrack`, MemoryDatePicker.svelte:31-35), so an accepted suggestion
  only shows if it re-mounts.
- If the Journaler sets a date by hand while a suggestion is showing, the suggestion is now
  stale: in `onMemoryDateChange`, set `dateSuggestion = null` (harmless when accepting, because
  `acceptDateSuggestion` clears it anyway).

### Step 6 — Tests
**Model:** sonnet — from the table below.
New `frontend/src/lib/components/PhotoPicker.svelte.test.ts` and
`PhotoDateSuggestion.svelte.test.ts`. New `EntryEditorPhotos.svelte.test.ts` modelled on
`EntryEditorVoice.svelte.test.ts` (same mocks and fake-indexeddb setup). Update
`e2e/voice-recording.spec.ts` only if it references the section testid (today it references only
`pending-recording`, which is unchanged). `vi.mock('#lib/photos/prepare.ts')` so no canvas is
needed.

## Tests
| Test name | Setup | Expected |
|---|---|---|
| PhotoPicker queues a prepared photo | mock `preparePhoto` → `{blob: jpeg, width: 4, height: 3, takenDate: null}`; `ensureEntry` resolves `'e1'`; `fireEvent.change` input with one `File` | one `pendingUploads` row for `e1` with 4×3; `onqueued` called once; status shows `added(1)` |
| PhotoPicker: unreadable file creates no entry | `preparePhoto` rejects `PhotoUnreadableError` | `ensureEntry` never called; `photo-error` shows `unreadable`; no row |
| PhotoPicker: one bad file doesn't stop the batch | 3 files, the 2nd unreadable | 2 rows; both `added(2)` and the `unreadable` line shown |
| PhotoPicker reports the first taken date only | files with `takenDate` `'1998-06-20'`, `'2001-01-01'` | `ontakendate` called once with `'1998-06-20'` |
| PendingUploads renders photo rows | seed a queued `image/jpeg` row | `pending-photo` with `<img alt=pendingAlt>`; no `<audio>` |
| PendingUploads stuck photo 409 | `state:'stuck', last_status:409`, image mime | text `photos.stuck.full` |
| PendingUploads recordings unchanged | existing cases | pass |
| PhotoDateSuggestion names the chosen day | suggestion `1998-06-20`; set `process.env.TZ = 'America/Chicago'` in `beforeEach`, restore in `afterEach` (pattern: `entryDisplay.test.ts` "in a time zone west of UTC") | text contains `new Date(1998, 5, 20).toLocaleDateString(undefined, { dateStyle: 'long' })` (built from local parts, so it does not share the code's parsing) |
| Editor offers suggestion for undated memory | render editor (undated), trigger picker `ontakendate('1998-06-20')` via mocked prepare | `photo-date-suggestion` visible |
| Editor: accept fills the picker and autosaves | click `photo-date-accept` | banner gone; date picker's exact-day input value `1998-06-20`; autosave called with `occurred_precision:'exact'` |
| Editor: dated memory gets no suggestion | entry `occurred_precision:'year'` | no banner |

## Verification
```powershell
just check-fast
just check-e2e-smoke e2e/voice-recording.spec.ts
```
Smoke (intent): `just dev-api` and `just dev-web` in two terminals. As a Journaler open Write, tap
**Add a photo**, and pick a JPEG older than 60 days that has EXIF. "Still on this phone" shows the
photo, the suggestion banner names the right day, and accepting it fills the date picker. In
DevTools → Network → Offline, add another photo: it stays in the list. Back online, the list empties.
