## Phase Context
Phase 5 of 7. Phase 2 allowed the microphone (`Permissions-Policy: microphone=(self)`). Phase 4
added the durable queue: `#lib/sync/uploads.ts` (`queueRecording(db, {entryId, blob, mime,
durationMs})`, `pendingForEntry(db, entryId)`, `releaseStuck(db, id)`, `extensionFor(mime)`), a
`pendingUploads` Dexie store, and the engine drains it each sync cycle. This phase adds the
**recorder**: a big "Record your answer" control in the entry editor, and a list of recordings
still on this device. Playback of uploaded recordings and transcripts is phase 6. It also adds the **Steward's switch
screen** (`/admin/voice`) and makes the recorder honour it — the feature is optional, default on. Strategy:
`plans/voice-capture-transcription/strategy-voice-capture-transcription.md`.
Run after `voice-capture-transcription-phase-04.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes from
its checkpoint.

# Plan: Recorder UI

## Context
An elder who will not type a page will talk for ten minutes. Recording must be one obvious tap,
work offline, survive the app closing, and never ask "are you sure?" — it simply keeps
everything (UX-PRINCIPLES: autosave everywhere, no unsaved-changes modals, one primary action).

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Editor host | `frontend/src/lib/components/EntryEditor.svelte` (`ensureEntryId(value: EntryFields)`, `fields()`, `engine`) |
| Queue | `#lib/sync/uploads.ts` (phase 4); `#lib/sync/db.ts::db`, `PendingUpload` |
| Sync trigger | `#lib/sync/engine.ts::engine.syncNow()` |
| Copy | `frontend/src/lib/strings.ts` (`strings.editor` block at ~line 905) — all copy goes here |
| UX rules | `docs/UX-PRINCIPLES.md` (≥48px targets via `min-h-touch`, ≥18px type, kind errors, offline is a status not an error) |
| Component test setup | `frontend/src/lib/components/test-setup.ts`, e.g. `EntryEditor.svelte.test.ts` |
| E2E | `frontend/e2e/` (`journaler-write.spec.ts`, `offline.spec.ts`, `journaler.ts` helpers); `just check-e2e-smoke <specs>` |

## Approach
A framework-free `voice/recorder.ts` owns `MediaRecorder` (mime choice, timer, 20-minute cap,
track release) so it is unit-testable with a fake; `VoiceRecorder.svelte` is only states and
copy. On stop, the editor's existing lazy `ensureEntryId` creates the entry if this is the first
thing the person did, then `queueRecording` writes the blob to IndexedDB **before** any upload,
then `engine.syncNow()`. Rejected: uploading straight from the component (a closed tab loses it);
pause/resume (more buttons for an elder; deferred).

## Implementation Steps
**Model profile:** 1 opus · 5 sonnet · 1 haiku

### Step 1 — `voice/recorder.ts`
**Model:** sonnet — wrapper over a browser API with a fake-backed test
Create `frontend/src/lib/voice/recorder.ts`:
```ts
export const MAX_RECORDING_MS = 20 * 60 * 1000;
export const AUDIO_BITS_PER_SECOND = 64_000;
export const PREFERRED_MIME_TYPES = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/webm', 'audio/ogg;codecs=opus'] as const;

export type RecorderError = 'unsupported' | 'denied' | 'no-device' | 'failed';
export interface FinishedRecording { blob: Blob; mime: string; durationMs: number; hitLimit: boolean }
export interface RecorderDeps {
	getUserMedia?: (c: MediaStreamConstraints) => Promise<MediaStream>;
	MediaRecorderCtor?: typeof MediaRecorder;
	now?: () => number;
	setTimeout?: typeof setTimeout; clearTimeout?: typeof clearTimeout;
}

export function recordingSupported(deps?: RecorderDeps): boolean
export function pickMimeType(isTypeSupported: (t: string) => boolean): string | null
export function classifyError(error: unknown): RecorderError   // NotAllowedError/SecurityError→denied, NotFoundError/OverconstrainedError→no-device
export async function startRecording(deps?: RecorderDeps): Promise<ActiveRecording>
export interface ActiveRecording {
	readonly startedAt: number;
	elapsedMs(): number;
	stop(): Promise<FinishedRecording>;     // idempotent; resolves after the final dataavailable
	onAutoStop(cb: (r: FinishedRecording) => void): void;   // fired once when MAX_RECORDING_MS hits
	cancelOnUnmount(): Promise<FinishedRecording | null>;    // stops and RETURNS the audio, never discards
}
```
Details: `getUserMedia({audio: {echoCancellation: true, noiseSuppression: true}})`; construct with
`{mimeType: pickMimeType(MR.isTypeSupported) ?? undefined, audioBitsPerSecond}`; `start(1000)` so
chunks accrue every second (a crash mid-recording still has most of it in memory — the queue only
starts at stop, documented as a known limit); collect `dataavailable` chunks; on stop build
`new Blob(chunks, {type: recorder.mimeType || chosen})`; **always** `stream.getTracks().forEach(t => t.stop())`
so the iOS red mic indicator goes away. `durationMs = now() - startedAt` (display only; the
worker corrects it). `mime` stored = the recorder's `mimeType` with parameters stripped
(`split(';')[0]`), since the server sniffs anyway.

### Step 1b — Honour the Steward switch
**Model:** sonnet — small wiring over the phase-2 `features` store
`EntryEditor.svelte` renders `<VoiceRecorder>` only while `features.voiceRecording` is true
(`#lib/features/store.ts`); when it is false the recorder simply is not there — no disabled button,
no explanation (an elder never sees a feature that is not offered). `PendingRecordings` is **always**
rendered when rows exist, whatever the switch says, so a recording already on the phone stays visible
and keeps uploading. A recording in progress when the switch flips off is allowed to finish and queue
(the store update must not unmount the component mid-recording: gate on the value read when the
editor mounted plus the live value only while `idle`). Typing remains the whole of the experience for
a family that turned voice off.

### Step 2 — `VoiceRecorder.svelte`
**Model:** opus — state machine with no-loss guarantees across unmount, navigation and permission failures
Create `frontend/src/lib/components/VoiceRecorder.svelte`. Props:
`{ ensureEntry: () => Promise<string>; onqueued?: (row: PendingUpload) => void }`.
States: `idle` → `starting` → `recording` → `saving` → `idle`, plus `error: RecorderError | null`.
- `idle`: one large button (`min-h-touch`, full width on phones, icon + text
  `strings.voice.record`). Hidden entirely (not disabled) when `!recordingSupported()`, with
  `strings.voice.unsupported` shown once in muted text — never a dead button.
- `recording`: big **Stop** button (`strings.voice.stop`), elapsed `m:ss` updated each second in an
  `aria-hidden` element, plus an `sr-only` `role="status"` that announces only "Recording" on start
  and the saved message at the end (not every second). At 18 min show `strings.voice.nearLimit`.
- On stop / auto-stop: `saving` → `const entryId = await ensureEntry()` → `queueRecording(db, …)` →
  `onqueued?.(row)` → `void engine.syncNow()` → announce `strings.voice.savedOnDevice` → `idle`.
  If `ensureEntry` or `queueRecording` throws, **keep the `FinishedRecording` in component state**
  and show `strings.voice.saveFailed` with a "Try again" button and a "Save a copy to this
  device" button (`URL.createObjectURL` + `<a download>`); never drop it.
- Unmount while recording (`$effect` cleanup) and `beforeNavigate`: call `cancelOnUnmount()` and,
  if audio came back, still run the queue path (fire-and-forget `void`, errors logged with
  `console.error`). A recording is never discarded because the person tapped a tab.
- `error`: `denied` → `strings.voice.denied` (explains turning the microphone on in the phone's
  settings, plain words, no jargon); `no-device` → `strings.voice.noMic`; `failed` → `strings.voice.failed`.
- Recording works offline — no online check at all.

### Step 3 — `PendingRecordings.svelte` + editor wiring
**Model:** sonnet — list component + host wiring
Create `frontend/src/lib/components/PendingRecordings.svelte`, props `{ entryId: string | null; refreshKey: number }`.
Loads `pendingForEntry(db, entryId)` via Dexie `liveQuery` (house pattern — grep `liveQuery(` in
`src/lib`) so rows vanish on their own after upload. Each row: native `<audio controls preload="metadata">`
with `src` from `URL.createObjectURL(row.blob)` (revoke in the effect cleanup), duration `m:ss`,
and status line: `queued` → `strings.voice.waitingToSend`; `stuck` →
`strings.voice.stuck[row.last_status]`-style copy keyed by 413 (too long), 415 (format), 404/409
(memory removed), default; plus **"Save a copy to this device"** (download link) and, only after
that link has been clicked in this session, **"I've saved it — remove from this phone"** calling
`releaseStuck`. Nothing else deletes a pending recording.
`EntryEditor.svelte`: below the body `<label>` and above `MemoryDatePicker`, render
`<VoiceRecorder ensureEntry={() => ensureEntryId(fields())} onqueued={() => pendingKey++} />` and
`<PendingRecordings entryId={entryId} refreshKey={pendingKey} />`. `ensureEntryId` already
serialises the lazy create, so a recording made before any typing creates exactly one entry.
Also mark the editor `edited = true` on queue so the save announcer behaves as for typing.

### Step 4 — Strings
**Model:** haiku — copy only, verified by `npm run check`
Add `strings.voice` to `frontend/src/lib/strings.ts` (warm, plain, second person, no tech words):
`record: 'Record your answer'`, `stop: 'Stop recording'`, `recording: 'Recording'`,
`nearLimit: 'Two minutes left in this recording. You can start another one after.'`,
`savedOnDevice: 'Your recording is saved on this phone. We\'ll send it along as soon as we can.'`,
`waitingToSend: 'Saved on this phone — waiting to send.'`,
`saveFailed: 'We couldn\'t put that recording away. It\'s still here — please try again.'`,
`tryAgain: 'Try again'`, `saveCopy: 'Save a copy to this device'`,
`releaseCopy: 'I\'ve saved it — remove it from this phone'`,
`denied: 'We need your permission to use the microphone. You can turn it on in your phone\'s settings for this app.'`,
`noMic: 'We couldn\'t find a microphone on this device.'`,
`failed: 'The recording didn\'t start. Please try again.'`,
`unsupported: 'This device can\'t record here, but you can still write your answer.'`,
`stuck: { tooBig: 'This recording is too long for us to take. Please save a copy so it isn\'t lost.', format: 'We couldn\'t read this recording. Please save a copy so it isn\'t lost.', gone: 'This memory was removed, so the recording couldn\'t be added. Please save a copy.', other: 'This recording couldn\'t be sent. Please save a copy so it isn\'t lost.' }`.
Run them past `docs/UX-PRINCIPLES.md` §Trust & forgiveness wording rules.

### Step 4b — Steward screen: `/admin/voice`
**Model:** sonnet — small admin page following `routes/admin/email/+page.svelte`
New route `frontend/src/routes/admin/voice/+page.svelte` and a nav link beside the existing admin
links in `routes/admin/+layout.svelte` (`strings.admin.navVoice`: "Voice answers"). Loads
`fetchAdminFeatures()`; two labelled switches (native checkbox in a `min-h-touch` label, word
labels, saved on change via `patchAdminFeatures`, with the house inline "Saved" status — no Save
button, no modal):
- **"Let people record their answers"** (`voice_recording`) — help text: "Adds a Record button to
  the writing screen. Recordings people already made stay put either way."
- **"Write down what's said in recordings"** (`transcription_switch`) — help text: "Turns spoken
  answers into words you can read and search. Needs a helper program running at home."
  When `!transcription_host_ready`, the switch is still shown (and keeps its value) but a quiet
  line under it says "This computer isn't set up to write down recordings yet — the switch will take
  effect once it is. See docs/ops/TRANSCRIPTION.md." — never a dead, unexplained control. The line
  uses plain words; no "token", "worker", "Whisper".
Both default on (the server's default; the page just reflects it). Failure to save: kind copy, the
switch snaps back to the server value. After a successful save call `features.refresh()` so this
Steward's own device updates immediately. Copy goes in `strings.admin` / a new `strings.adminVoice`
block; check wording against `docs/UX-PRINCIPLES.md`. Add a Playwright case to
`frontend/e2e/voice-recording.spec.ts`: Steward switches recording off → Journaler's editor has no
Record button (after reload) → switch on → it returns.

### Step 5 — Tests
**Model:** sonnet — unit + component + one e2e spec
Per the Tests table. E2E: new `frontend/e2e/voice-recording.spec.ts`, Chromium only
(`test.skip(({ browserName }) => browserName !== 'chromium', 'fake mic is Chromium-only')`), using
launch args `--use-fake-ui-for-media-stream`, `--use-fake-device-for-media-stream` via
`test.use({ launchOptions: { args: [...] } })` and `context.grantPermissions(['microphone'])`.
Reuse the journaler sign-in helpers in `frontend/e2e/journaler.ts`.

## Tests
| Test | Setup | Expected |
|---|---|---|
| `pickMimeType prefers webm/opus, falls back to mp4` | fake `isTypeSupported` | `'audio/webm;codecs=opus'`; Safari-like → `'audio/mp4'`; none → null |
| `classifyError maps DOMException names` | NotAllowedError, NotFoundError, other | denied, no-device, failed |
| `stop releases every track and returns all chunks` | fake MediaRecorder emitting 3 chunks | blob size = sum; each fake track `.stop()` called |
| `auto-stops at MAX_RECORDING_MS with hitLimit` | fake timers | `onAutoStop` fired once, `hitLimit: true` |
| `cancelOnUnmount returns audio, never null after data` | stop via unmount path | FinishedRecording returned |
| `VoiceRecorder queues before syncing` (component) | mocked `queueRecording`, `engine.syncNow` | queue resolves before syncNow is called |
| `VoiceRecorder keeps audio when queueing fails` | `queueRecording` rejects | saveFailed copy + download link visible |
| `VoiceRecorder shows denied copy` | getUserMedia rejects NotAllowedError | `strings.voice.denied` |
| `VoiceRecorder hidden when unsupported` | no MediaRecorder | no record button; unsupported copy |
| `EntryEditor hides the recorder when voiceRecording is off` | features store `voiceRecording: false` | no record button, no unsupported copy; typing field unaffected |
| `EntryEditor still lists pending recordings when voiceRecording is off` | one queued row | `PendingRecordings` rendered |
| `switch flipping off mid-recording does not unmount the recorder` | start recording, set store false | still recording; Stop queues the audio |
| `admin voice page shows both switches on by default and saves on change` (component) | mocked `fetchAdminFeatures` all true | both checked; toggling calls `patchAdminFeatures` with only that key |
| `admin voice page explains a switch when the host cannot transcribe` | `transcription_host_ready: false` | explanatory line visible, switch still operable |
| `admin voice page reverts the switch when saving fails` | patch rejects | switch returns to server value, kind error shown |
| `recording before typing creates exactly one entry` (EntryEditor test) | record+stop with empty editor | `createEntry` called once |
| `PendingRecordings offers release only after a copy is saved` | stuck row | release button absent → click save → present |
| e2e `records an answer offline and it uploads on reconnect` | `context.setOffline(true)`, record 3s, stop, reload, go online | pending row shown while offline; after reconnect it disappears and `GET /api/entries/{id}` lists one audio attachment |

## Verification
- `just check-fast`
- `just check-e2e-smoke e2e/voice-recording.spec.ts e2e/journaler-write.spec.ts`
- Manual (no automated cover for WebKit's mic): on an iPhone, Home-Screen app, record 30s in
  airplane mode, force-close the app, reopen online — the recording uploads and the pending row
  disappears; the red microphone indicator is gone after Stop.
- **iOS format check (do once, early):** `backend/src/evertold/attachments/mime.py` admits MP4
  audio only for `ftyp` brands `M4A `, `mp42`, `isom`. Safari's `MediaRecorder` may write another
  major brand (e.g. `iso5`/`mp41`). If the first iPhone recording goes `stuck` with 415, read
  bytes 8-12 of the saved copy, add that brand to the allowlist as `audio/mp4`/`m4a` with a test
  in `backend/tests/test_attachment_mime.py`, and note it in this plan's checkpoint.
