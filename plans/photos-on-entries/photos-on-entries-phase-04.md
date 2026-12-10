## Notes for future plans
- `PendingRecordings` is now `PendingUploads` (testids `pending-uploads`, `pending-photo`, `pending-recording`); `voice.pendingHeading` is gone, use `strings.uploads.pendingHeading`.
- `EntryEditor` re-mounts `MemoryDatePicker` via `{#key datePickerKey}` because the picker snapshots props once; any new programmatic date change must bump the key.
- Fixed during phase 3: `refreshFeatures()` reads its state `untrack`ed (a tracked read inside the root layout's engine `$effect` looped features fetch + sync until the sync rate limit 429'd pushes), and the editor's save chip is latest-wins (`refreshChip`). Never call a rune-reading helper synchronously inside an effect that starts the engine.

## Phase Context
Phase 4 of 5. Phases 1-3 built the photo upload path, on-device preparation, and the editor's
capture UI (`PhotoPicker`, `PendingUploads`, the date suggestion). An uploaded photo reaches every
client's mirror on `entry.attachments` with `kind: 'photo'`, but nothing displays it yet. This
phase shows photos to both roles, lets the Journaler caption and remove them (with "Put it back"),
prints them, and adds the e2e spec. Strategy: `plans/photos-on-entries/strategy-photos-on-entries.md`.
Run after `photos-on-entries-phase-03.md` is complete and green. Sized for one `/implement-plan`
session; if interrupted, re-run `/implement-plan <this file>`, which resumes from its checkpoint.

# Plan: Photos on entries — display, captions, removal

## Context
This is where "tell me about your wedding" becomes a page with the actual photo. Viewers see
photos full-width under the memory's words. The Journaler can add words under a photo, or take
it off and put it back (UX-PRINCIPLES §12: undo instead of confirm). There is no carousel and no
lightbox (§6). Photo bytes are never cached offline (substrate rule), so an offline reader gets a
kind line instead of a broken image.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Attachment type + blob URL | `import { type Attachment, attachmentBlobUrl, setCaption, trashAttachment, restoreAttachment } from '#lib/api/attachments.ts'` (setCaption/restoreAttachment from phase 1) |
| Kind filter to generalise | `frontend/src/lib/voice/transcript.ts::audioAttachments` (line ~58) |
| Action busy/error logic to extract | `frontend/src/lib/components/AudioAttachment.svelte` `run()` (lines ~53-70) and its `busy`/`error` state |
| Runes-in-a-module precedent | `frontend/src/lib/features/store.svelte.ts` |
| Reader article | `frontend/src/lib/components/EntryArticle.svelte` (recordings section after body) |
| Editor host | `frontend/src/lib/components/EntryEditor.svelte`: the mirror `liveQuery` that sets `recordings` (~141-155), `online` state (~158-170), `PhotoPicker` mount (phase 3) |
| Print rules | `frontend/src/routes/layout.css` `@media print` block (~93-135; `[data-print='entry'] …`) |
| e2e helpers | `frontend/e2e/fixtures.ts` (`test`, `expect`), `frontend/e2e/journaler.ts` (`signInAsNewJournaler`, `warmShell`, `writeBody`), `frontend/e2e/viewer.ts` (`aFamily`, `reloadUntil`); template `frontend/e2e/voice-recording.spec.ts` |
| EXIF fixture | `frontend/src/lib/photos/exifFixture.ts::withExif` (phase 2). e2e specs import from `../src/lib/...` (see `e2e/a11y.spec.ts`) |

## Approach
`attachmentsOfKind(entry, kind)` replaces the audio-only filter (`audioAttachments` stays as a
one-line wrapper so its callers are untouched). `AudioAttachment`'s inline `run()` moves into an
`AttachmentAction` runes class that both attachment components use: zero duplication.
`PhotoAttachment` is one `<figure>`. `PhotoList` owns a session-local "removed" list. Without it,
the sync pull that follows a trash would drop the photo from `entry.attachments` and unmount the
"Put it back" button a moment after it appeared. Removed photos stay listed, in removed mode,
until restored or the screen is left (the row is still in the 30-day trash either way). Rejected:
a lightbox (§6, and pinch-zoom is free), and per-photo offline caching (substrate rule: blobs ride
the HTTP cache only).

## Implementation Steps
**Model profile:** 0 opus · 8 sonnet · 0 haiku

### Step 1 — `attachmentsOfKind`
**Model:** sonnet — small refactor.
`C:\Users\localuser\dev\evertold\frontend\src\lib\api\attachments.ts`: add
```ts
/** Live attachments of one kind, in the Journaler's order. Legacy mirror rows may lack the array. */
export function attachmentsOfKind(
	entry: { attachments?: Attachment[] | null },
	kind: Attachment['kind']
): Attachment[] {
	return (entry.attachments ?? [])
		.filter((a) => a.kind === kind)
		.sort((a, b) => a.position - b.position || a.created_at.localeCompare(b.created_at));
}
```
`frontend/src/lib/voice/transcript.ts::audioAttachments` becomes
`return attachmentsOfKind(entry, 'audio');` and keeps its signature and doc.

### Step 2 — `AttachmentAction` and the AudioAttachment refactor
**Model:** sonnet — extraction with existing component tests as backstop.
New `C:\Users\localuser\dev\evertold\frontend\src\lib\attachments\action.svelte.ts`:
```ts
import { ApiError } from '#lib/api/client.ts';

/** One attachment REST call at a time, with the shared busy/error copy. The server's own kind
 *  copy wins on 409 (e.g. "That recording belongs to another memory."). */
export class AttachmentAction {
	busy = $state(false);
	error = $state('');
	#fallback: string;
	#onchanged: () => void;
	constructor(fallback: string, onchanged: () => void) { … }
	async run(call: () => Promise<unknown>): Promise<boolean> { /* body of AudioAttachment.run */ }
}
```
In `AudioAttachment.svelte`, replace `busy`, `error` and `run` with
`const action = new AttachmentAction(strings.voice.actionFailed, () => actions?.onchanged());`.
Template reads become `action.busy` / `action.error`. Calls become `action.run(...)`. No
behaviour change, and the existing `AudioAttachment.svelte.test.ts` must pass unedited.

### Step 3 — Display copy
**Model:** sonnet — strings.
`C:\Users\localuser\dev\evertold\frontend\src\lib\strings.ts`, inside the `photos` block from phase 3:
```ts
photosLabel: 'Photos',
altFallback: 'A photo from this memory',
unavailable: "We couldn't show this photo.",
unavailableOffline: "This photo will show when you're connected.",
addCaption: 'Add words about this photo',
editCaption: 'Change the words',
captionLabel: 'Words about this photo',
saveCaption: 'Save the words',
cancel: 'Never mind',
remove: 'Take this photo off',
removed: "Taken off. It's in the trash for 30 days if you change your mind.",
putBack: 'Put it back',
needsConnection: 'This needs an internet connection. Your photo is safe.',
actionFailed: "That didn't work. Please try again in a moment."
```

### Step 4 — `PhotoAttachment.svelte`
**Model:** sonnet — modelled on AudioAttachment.
New `C:\Users\localuser\dev\evertold\frontend\src\lib\components\PhotoAttachment.svelte`.
```ts
interface Props {
	attachment: Attachment;
	/** Journaler-only; absent for Viewers. */
	actions?: {
		online: boolean;
		onchanged: () => void;
		onremoved: (attachment: Attachment) => void;
		onrestored: (id: string) => void;
	};
	/** Shown as "Taken off" with Put it back (PhotoList decides). */
	removed?: boolean;
}
```
- `const action = new AttachmentAction(strings.photos.actionFailed, () => actions?.onchanged());`
- `removed` → `<div class="rounded-xl border border-neutral-300 p-4" data-testid="photo-removed">`
  containing `<p class="text-lg">{removed}</p>` and a bordered `min-h-touch` button `putBack`,
  `data-testid="photo-put-back"`, disabled when `action.busy || !actions?.online`. On click:
  `if (await action.run(() => restoreAttachment(id))) actions?.onrestored(id)`.
- Otherwise `<figure class="flex flex-col gap-2" data-print="photo" data-testid="photo-attachment">`:
  - `{#key retry}<img src={attachmentBlobUrl(attachment.id)} alt={attachment.caption ?? strings.photos.altFallback}
    width={attachment.width ?? undefined} height={attachment.height ?? undefined} loading="lazy"
    decoding="async" class="h-auto w-full rounded-lg" onerror={() => (failed = true)}
    data-testid="photo-image" />{/key}`. `width`/`height` reserve the box (no layout jump).
    Hide the img (`class:hidden={failed}`) when failed and show
    `<p class="text-neutral-600" data-testid="photo-unavailable">` with
    `navigator.onLine ? unavailable : unavailableOffline`.
  - `$effect`: a `window` `online` listener that, when `failed`, sets `failed = false; retry++`.
    The `{#key}` re-mounts the `<img>`, which re-requests. Removed on cleanup.
  - Caption: `{#if attachment.caption && !editing}<figcaption class="text-lg" data-testid="photo-caption">{attachment.caption}</figcaption>{/if}`.
  - `{#if actions}` → `<div class="no-print flex flex-wrap gap-3">`. Editing mode shows a
    `<label>` (`captionLabel` as visible text), a `<textarea maxlength="2000" class="min-h-24 w-full
    rounded-xl border border-neutral-400 p-3 text-lg" style="font-size: 1.125rem"
    data-testid="photo-caption-edit">`, Save (`saveCaption`, `photo-caption-save`, disabled
    offline/busy; on success `editing = false`) and Cancel (`photo-caption-cancel`). Otherwise a
    button `attachment.caption ? editCaption : addCaption` (`photo-caption-start`, disabled
    offline/busy) and `remove` (`photo-remove`, disabled offline/busy). Remove does
    `if (await action.run(() => trashAttachment(id))) actions.onremoved(attachment)`. Every
    button is `min-h-touch rounded-xl border border-neutral-400 px-4 text-lg disabled:opacity-50`.
  - `{#if actions && !actions.online}` → `needsConnection` line (`photo-needs-connection`).
    `{#if action.error}` → `role="alert"` line (`photo-error`).

### Step 5 — `PhotoList.svelte`
**Model:** sonnet — bookkeeping spelled out below.
New `C:\Users\localuser\dev\evertold\frontend\src\lib\components\PhotoList.svelte`.
Props `{ photos: Attachment[]; actions?: { online: boolean; onchanged: () => void } }`.
```ts
/** Photos taken off in this session, kept on screen with "Put it back". Without this, the pull
 *  that follows a trash removes the photo from `entry.attachments` and unmounts the undo. */
let removed = $state<Attachment[]>([]);
const removedIds = $derived(new Set(removed.map((a) => a.id)));
const shown = $derived(
	[...photos.filter((p) => !removedIds.has(p.id)), ...removed].sort(
		(a, b) => a.position - b.position || a.created_at.localeCompare(b.created_at)
	)
);
```
- `onremoved(a)`: `removed = [...removed.filter((r) => r.id !== a.id), a]`.
- `onrestored(id)`: `removed = removed.filter((r) => r.id !== id)`, then `actions.onchanged()`.
- Render nothing when `shown.length === 0`. Otherwise
  `<section aria-label={strings.photos.photosLabel} class="mt-6 flex flex-col gap-6" data-print="photos" data-testid="photo-list">`
  with `{#each shown as photo (photo.id)}<PhotoAttachment attachment={photo} removed={removedIds.has(photo.id)} actions={actions ? { ...actions, onremoved, onrestored } : undefined} />{/each}`.

### Step 6 — Wire into article, editor, print
**Model:** sonnet — additive wiring.
- `C:\Users\localuser\dev\evertold\frontend\src\lib\components\EntryArticle.svelte`:
  `const photos = $derived(attachmentsOfKind(entry, 'photo'));`. Render `<PhotoList {photos} />`
  after the body `<div data-print="body">` and **before** the recordings section.
- `C:\Users\localuser\dev\evertold\frontend\src\lib\components\EntryEditor.svelte`: add
  `let photos = $state<Attachment[]>([]);`. In the existing mirror `liveQuery` `next`, also set
  `photos = row ? attachmentsOfKind(row, 'photo') : []`, and reset it where `recordings = []` is
  reset. Render `<PhotoList {photos} actions={{ online, onchanged: () => void engine.syncNow() }} />`
  directly after the `PhotoPicker` wrapper.
- `C:\Users\localuser\dev\evertold\frontend\src\routes\layout.css`, inside `@media print`:
  ```css
  /* A photo is part of the memory on paper: never split it across pages, and keep a tall
     portrait from running past the page. */
  [data-print='entry'] [data-print='photo'] {
  	break-inside: avoid;
  	margin: 0 0 12pt;
  }
  [data-print='entry'] [data-print='photo'] img {
  	max-width: 100%;
  	max-height: 18cm;
  	width: auto;
  	height: auto;
  }
  ```

### Step 7 — Component tests
**Model:** sonnet — from the Tests table.
New `frontend/src/lib/components/PhotoAttachment.svelte.test.ts`, `PhotoList.svelte.test.ts`,
`frontend/src/lib/attachments/action.svelte.test.ts`. Extend `frontend/src/lib/api/attachments.test.ts`
for `attachmentsOfKind`. Mock `#lib/api/attachments.ts` REST functions with `vi.mock`, keeping
`attachmentBlobUrl`/`attachmentsOfKind` real via `vi.importActual`.

### Step 8 — e2e spec
**Model:** sonnet — modelled on `e2e/voice-recording.spec.ts`.
New `C:\Users\localuser\dev\evertold\frontend\e2e\photos.spec.ts`. Build the photo **in the browser**
so no binary fixture is committed:
```ts
const dataUrl = await app.evaluate(() => {
	const c = document.createElement('canvas'); c.width = 40; c.height = 30;
	const g = c.getContext('2d')!; g.fillStyle = '#c33'; g.fillRect(0, 0, 40, 30);
	return c.toDataURL('image/jpeg', 0.9);
});
const jpeg = withExif(Buffer.from(dataUrl.split(',')[1], 'base64'), '1998:06:20 14:03:00');
await app.getByTestId('photo-input').setInputFiles({ name: 'wedding.jpg', mimeType: 'image/jpeg', buffer: Buffer.from(jpeg) });
```
Use the same page/`app` handle and sign-in helpers that `voice-recording.spec.ts` uses. Cases are
in the Tests table.

## Tests
| Test name | Setup | Expected |
|---|---|---|
| attachmentsOfKind filters + orders, tolerates missing array | mixed kinds, positions 2/0/1; `{}` | photos in position order; `[]` |
| AttachmentAction 409 uses server detail | `run` rejecting `ApiError(409,'X')` | `error === 'X'`, returns false, `busy` false |
| AttachmentAction success calls onchanged | resolving call | true; `onchanged` once |
| PhotoAttachment viewer: no actions | no `actions` | img with `width`/`height` attrs and `loading="lazy"`; caption shown; no buttons |
| PhotoAttachment alt falls back | `caption: null` | `alt === strings.photos.altFallback` |
| PhotoAttachment offline disables actions | `actions.online=false` | caption/remove buttons disabled; `photo-needs-connection` shown |
| PhotoAttachment caption save | click start, type, save; `setCaption` resolves | `setCaption(id,'Ruth')` called; editor closes |
| PhotoAttachment image error | fire `error` on img with `navigator.onLine=false` | `photo-unavailable` with `unavailableOffline` |
| PhotoList keeps a removed photo with undo after it leaves `photos` | remove → `trashAttachment` resolves → rerender with `photos=[]` | `photo-removed` + `photo-put-back` still visible |
| PhotoList put back | click put back; `restoreAttachment` resolves | removed row gone; `onchanged` called |
| AudioAttachment suite | existing | passes unedited |
| e2e: Journaler adds a photo, suggestion, caption | new Journaler on Write: body text, set photo | `pending-photo` appears then disappears; `photo-attachment` appears; `photo-date-suggestion` → accept → date shows 1998; caption "Ruth's wedding" saved |
| e2e: stored bytes are clean | `app.request.get('/api/attachments/{id}/blob')` (id from the `photo-image` `src`) | body starts `FF D8`, contains no `Exif\0\0`, length > 0 |
| e2e: Viewer sees photo + caption | the `aFamily` flow from the voice spec | Viewer's entry page shows `photo-image` (naturalWidth > 0) and `photo-caption` |
| e2e: remove and put back | Journaler clicks `photo-remove` then `photo-put-back` | after `reloadUntil`, `photo-attachment` present again |

## Verification
```powershell
just check-fast
just test-matrix-fast
just check-e2e-smoke e2e/photos.spec.ts e2e/voice-recording.spec.ts
```
`test-matrix-fast` because `routes/layout.css` changes. Smoke (intent): `just dev-api` + `just
dev-web`. Open a memory with two photos as a Viewer at 200% font scale on a 390 px viewport:
photos are full-width, captions are readable, and nothing scrolls sideways. Print the memory
(browser print preview): each photo sits whole on a page under the words. Scroll fast through it
first so the lazy images load, because a lazy image never scrolled into view may print blank.
Note the result in the plan run's report.
