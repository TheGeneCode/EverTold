## Notes for future plans (from phase 5)
- `pickResumableDraft` (`journaler/resumeDraft.ts`) only resumes drafts with title/body words, so an entry created by a voice-only recording is not reopened by `/write`; its pending row is visible only inside that entry's editor until uploaded. Decide here whether an entry with attachments counts as resumable.
- `EntryEditor` gates `<VoiceRecorder>` on the `features.voiceRecording` value read at mount, following live changes only while the recorder is idle (`busy` bindable). `PendingRecordings` always renders when rows exist.
- `formatClock(ms)` in `#lib/voice/clock.ts` is the shared `m:ss` formatter; reuse it for playback durations.

## Phase Context
Phase 6 of 7. Uploaded recordings now reach the server (phases 4-5) and, when a worker runs
(phase 3), get words: every mirrored `Entry.attachments[]` item carries `kind`, `duration_ms`,
`transcript`, `transcript_status` (`none|pending|done|failed`) and `transcript_source`
(`machine|journaler|null`). `#lib/api/attachments.ts` has `attachmentBlobUrl`, `setTranscript`,
`retryTranscription`, `trashAttachment` (phase 2). This phase **plays recordings and shows their
words** to Journalers and Viewers, and gives the Journaler: "Add these words to my memory", fix
the words, try again, remove the recording. Strategy:
`plans/voice-capture-transcription/strategy-voice-capture-transcription.md`.
Run after `voice-capture-transcription-phase-05.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes from
its checkpoint.

# Plan: Playback + transcript UI

## Context
The recording is the heirloom; the words make it readable, searchable, and printable. The server
never writes the entry body (that would race unsynced edits into conflict copies), so the
Journaler chooses to bring the words in with one tap through the editor's ordinary autosave.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Shared reading article (both roles) | `frontend/src/lib/components/EntryArticle.svelte` (used by `routes/(journaler)/entries/[id]/+page.svelte` and `routes/(viewer)/read/[id]/+page.svelte`) |
| Editor | `frontend/src/lib/components/EntryEditor.svelte` (`body` state, `change()`, `current: Entry`) |
| Blob URL | `#lib/api/attachments.ts::attachmentBlobUrl(id)` — hand straight to `<audio src>` (Range + cookie + HTTP cache) |
| Online state | `#lib/sync/engine.ts` state (`'offline'`) / the existing online store used by fan-out's offline-disable (grep `strings.*offline` near `PromptComposer.svelte`) |
| Copy | `frontend/src/lib/strings.ts` (`strings.voice` from phase 5) |
| Display helpers precedent | `frontend/src/lib/journaler/entryDisplay.ts` (+ `.test.ts`) |

## Approach
Pure logic in `voice/transcript.ts` (status → copy key, "already in body" detection, append
rule, `m:ss`) so it is unit-tested without a DOM. One `AudioAttachment.svelte` renders a player,
optional caption, and the words; Journaler actions are passed in as optional callbacks so the
Viewer variant is the same component with none. Edit/retry/remove are direct REST calls (the
caption precedent), disabled offline with a reason; after each, `engine.syncNow()` refreshes the
mirror. Rejected: a server "insert transcript into body" endpoint (body conflicts); routing
transcript edits through the outbox (no outbox entity for attachments; deferred).

## Implementation Steps
**Model profile:** 0 opus · 4 sonnet · 1 haiku

### Step 1 — `voice/transcript.ts`
**Model:** sonnet — pure functions with table tests
Create `frontend/src/lib/voice/transcript.ts`:
```ts
export type TranscriptView = 'none' | 'working' | 'words' | 'silent' | 'failed';
export function transcriptView(a: Pick<Attachment, 'transcript' | 'transcript_status'>, transcriptionOn: boolean): TranscriptView
	// pending → working when transcriptionOn, else none (the job is parked, not running — never a
	// forever "we're writing it down" promise); done + non-empty → words (shown regardless of the
	// switch: existing words are never hidden); done + ''/null → silent; failed → failed; none → none
export function normaliseForCompare(text: string): string   // lowercase, collapse whitespace, strip punctuation
export function alreadyInBody(body: string, transcript: string): boolean  // normalised body includes normalised transcript
export function appendToBody(body: string, transcript: string): string
	// '' body → transcript; else body.trimEnd() + '\n\n' + transcript.trim()
export function formatDuration(ms: number | null): string | null   // 61_000 → '1:01'; null → null
export function audioAttachments(entry: Pick<Entry, 'attachments'>): Attachment[]   // kind==='audio', by position then created_at
```

### Step 2 — `AudioAttachment.svelte`
**Model:** sonnet — presentational component from a full spec
Create `frontend/src/lib/components/AudioAttachment.svelte`. Props:
```ts
{
	attachment: Attachment;
	/** Journaler-only actions; absent for Viewers. */
	actions?: {
		online: boolean;
		bodyText?: string;                       // present only inside the editor
		oninsert?: (words: string) => void;      // present only inside the editor
		onchanged: () => void;                   // after a REST call succeeds
	};
}
```
Renders, in a bordered card (`data-testid="audio-attachment"`):
- Heading line: `strings.voice.recordingHeading` + `formatDuration` when known; caption if any.
- `<audio controls preload="none" src={attachmentBlobUrl(attachment.id)} class="w-full">` — `preload="none"` so a feed of memories never downloads ten recordings over a family DSL.
- Words section by `transcriptView`: `working` → `strings.voice.wordsComing`; `words` → the text
  in a `<p class="whitespace-pre-wrap text-lg leading-relaxed">` (plain text — **never** `{@html}`);
  `silent` → `strings.voice.noWordsHeard`; `failed` → `strings.voice.wordsFailed`; `none` → nothing.
  For a Viewer with `working`, show the same line (sets expectations, harmless).
- Journaler actions (when `actions`):
  - **Add these words to my memory** (`oninsert` present, view `words`, and
    `!alreadyInBody(bodyText, transcript)`), else when already in body show quiet
    `strings.voice.wordsAdded`. Works offline (it is a body edit).
  - **Fix the words**: toggles a `<textarea>` seeded with the transcript; Save calls
    `setTranscript(id, text)`; Cancel restores. Disabled offline with `strings.voice.needsConnection`.
  - **Try again** (view `failed`, or `none` and source not journaler) — **only while
    `features.transcription` is true** (phase-2 store); with transcription off the button is absent,
    not disabled: `retryTranscription(id)`;
    a 409 shows the server's `detail` (kind copy from phase 2) rather than a generic error.
  - **Remove this recording**: `trashAttachment(id)` then `strings.voice.removed` ("It's in the
    trash for 30 days…"). No confirm modal (UX: forgiveness via trash, not dialogs). Disabled offline.
  All buttons `min-h-touch`; one visually primary button at most (Add these words), rest secondary.
  After any successful REST call: `actions.onchanged()`.

### Step 3 — Wire into reading article and editor
**Model:** sonnet — host wiring
- `EntryArticle.svelte`: after the body `<div data-print="body">`, render
  `{#each audioAttachments(entry) as a (a.id)}<AudioAttachment attachment={a} />{/each}` inside a
  `<section aria-label={strings.voice.recordingsLabel} class="mt-6 flex flex-col gap-4">` (only when
  non-empty). Viewer and Journaler reading pages both get playback + words. For **print**, add
  `class="no-print"` to the `<audio>` element only, so printed pages keep the words but not a dead player.
  Journaler reading page (`routes/(journaler)/entries/[id]/+page.svelte`) passes actions? — **No**:
  keep EntryArticle role-neutral; Journaler actions live in the editor, where "Add these words" has
  a body to add to. (Reading page offers its existing Edit link.)
- `EntryEditor.svelte`: render the entry's audio attachments (from the live mirror row for
  `entryId` — use the existing mirror read helper `getEntry`/`liveQuery`, so a transcript that
  arrives while the editor is open appears without reload) **above** `PendingRecordings`, each with
  `actions={{ online, bodyText: body, oninsert: (w) => { body = appendToBody(body, w); change(); }, onchanged: () => void engine.syncNow() }}`.
  `change()` is the existing autosave entry point, so the insert is an ordinary, conflict-safe edit.

### Step 4 — Strings
**Model:** haiku — copy only
Add to `strings.voice`: `recordingHeading: 'Recording'`, `recordingsLabel: 'Recordings'`,
`wordsComing: 'We\'re writing down the words. This can take a little while.'`,
`noWordsHeard: 'We couldn\'t hear any words in this recording.'`,
`wordsFailed: 'We couldn\'t write down the words for this one.'`,
`addWords: 'Add these words to my memory'`, `wordsAdded: 'These words are in your memory.'`,
`fixWords: 'Fix the words'`, `saveWords: 'Save the words'`, `cancel: 'Never mind'`,
`removeRecording: 'Remove this recording'`,
`removed: 'Removed. It\'s in the trash for 30 days if you change your mind.'`,
`needsConnection: 'This needs an internet connection. Your recording is safe.'`.

### Step 5 — Tests
**Model:** sonnet — unit + component + extend phase-5 e2e
Per the Tests table. E2E extends `frontend/e2e/voice-recording.spec.ts`: after upload, complete
the transcript server-side through the worker API with `request.post` (Bearer token from the e2e
backend's env — check `frontend/e2e/instances.ts` for how per-worker backends get env; set
`EVERTOLD_TRANSCRIBER_TOKEN` there if absent).

## Tests
| Test | Setup | Expected |
|---|---|---|
| `transcriptView covers every status` | five attachments, `transcriptionOn = true` | none/working/words/silent/failed |
| `transcriptView with transcription off` | pending → `none`; done with words → `words`; failed → `failed` | parked jobs show nothing; existing words stay visible |
| `AudioAttachment hides Try again and the "writing it down" line when transcription is off` | `features.transcription = false`, pending row | neither shown; player and Remove still present |
| `Viewer still sees player and existing words when both switches are off` | both false, done row | player + words rendered |
| `alreadyInBody ignores case, spacing, punctuation` | body has transcript with different spacing | true; unrelated → false |
| `appendToBody on empty and non-empty body` | `''`, `'Hello.'` | transcript; `'Hello.\n\n<words>'` |
| `formatDuration` | 0, 59_999, 61_000, null | `0:00`, `0:59`, `1:01`, null |
| `AudioAttachment renders words as text, not HTML` | transcript `<b>x</b>` | literal text shown, no `<b>` element |
| `Viewer variant shows no action buttons` | no `actions` | no buttons except native audio |
| `Add words hidden once words are in body` | bodyText contains transcript | `wordsAdded` copy, no button |
| `Fix the words disabled offline` | `online: false` | button disabled + needsConnection copy |
| `Try again shows server detail on 409` | `retryTranscription` rejects ApiError(409, detail) | detail text shown |
| `EntryEditor insert goes through autosave` | click Add words | body updated, autosave `change` path invoked (patchEntry called) |
| `EntryArticle lists audio attachments only` | entry with photo + audio | one `audio-attachment` |
| e2e `viewer hears the recording and reads its words` | upload, post worker result, publish+share, sign in as Viewer | audio element `src` = blob URL; words visible |

## Verification
- `just check-fast`
- `just check-e2e-smoke e2e/voice-recording.spec.ts e2e/viewer-family-loop.spec.ts e2e/journaler-write.spec.ts`
- Manual: on an iPhone, the player seeks (Range works through the tunnel); at 200% font scale the
  card's buttons wrap without overlap.
