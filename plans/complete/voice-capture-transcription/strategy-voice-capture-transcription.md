# Strategy: Voice capture + transcription

## Overview

`docs/FUTURE-IDEAS.md` item 1: a Journaler **records** an answer instead of typing it. The
recording is kept forever (the voice is the heirloom), a private on-prem Whisper model writes the
words down, and the Journaler can drop those words into the memory's body with one tap. Viewers
hear the recording and read the words under it. Transcripts are searchable like typed text.

The attachment substrate (`plans/complete/23 - attachment-substrate/`) already stores, serves,
syncs, exports and backs up audio, and reserved `attachment.duration_ms` / `attachment.transcript`.
This feature adds: a transcript lifecycle on the row, an engine-agnostic **pull worker** protocol
plus a faster-whisper worker that runs as an opt-in NAS sidecar *or* on the RTX 3070 desktop, a
**durable upload queue** so no recording is lost to a bad connection or a closed tab, the recorder
and player UI, and search over transcripts.

Phased because it crosses backend domain → HTTP → a new deployable unit → frontend sync →
frontend UI → search, with two migrations. Each phase fits one `/implement-plan` session.

## Decisions taken at planning time (2026-12-09, with the user)

| Concern | Choice | Why |
|---|---|---|
| Where transcription runs | **Pull worker over HTTP**, token-authenticated. One worker program, two deployments: compose-profile sidecar on the NAS (CPU, int8) and an ad-hoc run on the desktop (CUDA). | The app container is capped at 1 GB on a 4 GB NAS (`docker-compose.prod.yml`); faster-whisper must not live in it. A pull protocol makes engine location a deploy choice, and a worker that dies loses nothing — its lease expires. |
| Other engines (free online LLMs / transcription APIs, e.g. via the user's personal-agents project) | **Not built in v1.** The worker protocol is documented as a stable contract (`docs/ops/TRANSCRIPTION.md`), so any program holding the token can be a worker without an app change. | CLAUDE.md: "No external cloud dependencies except the Cloudflare Tunnel and an SMTP relay." Free tiers commonly retain or train on uploaded audio; this audio is an elder's raw voice. Choosing a cloud engine is a family privacy decision, recorded in Deferred, not slipped in. |
| Where the transcript lands | **On the attachment** (`attachment.transcript`), editable by the Journaler, shown to Viewers under the player. An **"Add these words to my memory"** button inserts it into the body through the editor's normal autosave path. | The server must never write `Entry.body`: a server-side body write racing an unsynced client edit becomes a conflict copy, against "nothing in sync may overwrite an entry body destructively". The client inserting via autosave is an ordinary edit. |
| A worker result vs. a Journaler's edit | **The Journaler wins, always.** A result is accepted only while `transcript_status = pending` *and* the lease id matches. Editing sets `transcript_source = journaler` and `status = done`, which turns any in-flight result into a 409 the worker drops. | A machine must never overwrite words a person typed. |
| Offline / flaky recordings | **Durable `pendingUploads` Dexie store** holding the recorded `Blob` until the server confirms it. Idempotent by a client-minted attachment id. | "A local unsynced draft must never be silently lost." The substrate's "blobs never in Dexie" rule is about the *mirror cache*; a pending upload is the outbox's sibling, and is deleted the moment the server has it. |
| Upload idempotency | Client mints the attachment id (UUIDv7, `#lib/sync/ids.ts::uuidv7`), sends it as form field `attachment_id`; the server returns the existing row for a repeat. | A 201 lost on the wire then retried must not create a second recording. Mirrors how sync ops carry client-minted `entity_id`. |
| Transcript in search | **Yes**, a separate external-content `attachment_fts` over `attachment.transcript`, candidates mapped to their entry and then filtered by `visible_entry_filter` like every other pass. | A memory told aloud must be findable like a typed one. A second FTS table rather than a column on `entry_fts`, because external-content FTS columns must exist on the content table. |
| **Optional by design** (added 2026-12-09) | Two **Steward switches**, both **default on**, stored in a new `app_setting` key/value table and edited at `/admin/voice`: *voice recording* (shows the recorder) and *transcription* (new jobs + worker claims). Transcription is effective only if the switch is on **and** the host has a token. Off never hides, blocks or deletes what exists: recordings stay playable, transcripts readable and searchable, a recording already on a phone still uploads, pending jobs wait and resume. | Not every family wants it and not every host can run Whisper. The switches are independent so a host that cannot transcribe still gets recording. A DB switch (not an env var) so the Steward can change it from the UI with no shell on the NAS. Existing memories are never touched by a toggle (safety invariants). |
| Worker auth | `EVERTOLD_TRANSCRIBER_TOKEN` (≥32 chars) in `.env`; compared as `hmac.compare_digest(hash_token(presented), hash_token(configured))`. Token unset **or** the transcription switch off ⇒ every `/api/transcriber/*` route answers 404. | One machine credential, revoked by rotating the env var and restarting. Deliberate deviation from "tokens stored hashed in the DB, revocable by the Steward in the UI": it is an operator secret like `CLOUDFLARE_TUNNEL_TOKEN`, not a family member's credential. Recorded in `docs/ops/SECURITY.md` in phase 3. |
| Recording format | Whatever `MediaRecorder` gives: `audio/webm;codecs=opus` (Chrome/Android/desktop) or `audio/mp4` (iOS Safari). No transcoding. `audioBitsPerSecond: 64000`, hard stop at 20 minutes (~10 MB). | The substrate stores bytes as given and the mime allowlist already admits both; PyAV inside faster-whisper decodes both. 20 min at 64 kbps stays far below `EVERTOLD_MAX_ATTACHMENT_BYTES` (32 MiB). |
| `duration_ms` | Client sends the recorder's own measurement at upload (display only); the worker overwrites it with the decoded duration. | No ffmpeg in the app image. |
| Browser live dictation (Web Speech API) | **Out.** | Chrome sends that audio to Google; it contradicts the private-by-default promise. |

## Architecture overview

```
backend/src/evertold/
  models/attachment.py            + TranscriptStatus, TranscriptSource, 5 transcript columns
  models/misc.py                  + AppSetting (key/value instance settings)
  features.py                     NEW  Steward switches: get_features / set_features, default on
  api/features.py                 NEW  GET /api/features (effective, any signed-in role)
  api/admin/features.py           NEW  GET/PATCH /api/admin/features (Steward)
  attachments/transcripts.py      NEW  lease/claim/complete/fail/edit/retry lifecycle
  attachments/service.py          add_attachment: attachment_id idempotency, duration_ms, enqueue
  api/transcriber.py              NEW  worker API (Bearer token): claim, blob, result, fail
  api/attachments.py              + PUT transcript, POST transcribe (retry); upload form fields
  api/schemas/attachments.py      + transcript fields on AttachmentOut; transcript/worker schemas
  middleware/security_headers.py  microphone=(self)
  search/service.py               + transcript pass
  search/maintenance.py           checks/rebuilds attachment_fts too
backend/alembic/versions/<rev>_add_attachment_transcript_lifecycle.py   (phase 1; also creates app_setting)
backend/alembic/versions/<rev>_add_attachment_fts.py                    (phase 7)

worker/transcriber/                NEW deployable (own uv project, own image)
  pyproject.toml                   faster-whisper in optional extra `engine`
  Dockerfile
  src/evertold_transcriber/{__init__,__main__,config,client,engine,loop}.py
  tests/{test_client,test_loop,test_config}.py

frontend/src/lib/
  api/client.ts                    requestForm moved here from api/imports.ts
  api/features.ts, features/store.ts   NEW  feature fetch + cached rune store (default on, offline-safe)
  routes/admin/voice/+page.svelte  NEW  Steward switches (phase 5)
  api/attachments.ts               + transcript fields, uploadAttachment, setTranscript, retryTranscription, trashAttachment
  sync/db.ts                       version(10): pendingUploads store
  sync/uploads.ts                  NEW  queueRecording / drainUploads / pendingForEntry / saveCopy
  sync/engine.ts                   run(): drainOutbox → drainUploads → drainPull
  voice/recorder.ts                NEW  MediaRecorder wrapper (mime pick, 20-min cap, track release)
  voice/transcript.ts              NEW  pure helpers: alreadyInBody, appendToBody, statusLine
  components/VoiceRecorder.svelte  NEW  record/stop control inside EntryEditor
  components/PendingRecordings.svelte  NEW  on-device recordings not yet sent
  components/AudioAttachment.svelte    NEW  player + transcript (+ Journaler actions)
  components/EntryArticle.svelte   renders audio attachments for both roles
  components/EntryEditor.svelte    hosts recorder, pending list, attachments with insert
  search/local.ts                  searches mirrored transcripts

docker-compose.yml                 + `transcriber` service, profile `transcribe`, no ports
docker-compose.prod.yml            + transcriber memory cap / cpu_shares
docs/ops/TRANSCRIPTION.md          NEW  run on NAS / desktop; the worker protocol contract
```

## Infrastructure to reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/attachments/service.py` | `_writable_attachment`, `readable_attachment`, `add_attachment`, `attachment_root()`; `touch(entry)` after every row change |
| `backend/src/evertold/attachments/blobs.py` | `blob_path(root, sha256)` for the worker blob route |
| `backend/src/evertold/api/attachments.py::get_attachment_blob` | `FileResponse` + headers pattern for the worker blob route |
| `backend/src/evertold/auth/tokens.py::hash_token` | constant-time token compare |
| `backend/src/evertold/auth/ratelimit.py` | `RateLimit`, `client_bucket`, `session_bucket` |
| `backend/src/evertold/main.py` `_ERROR_MAP`-style tuples (lines ~60-75) | mapping new domain errors to status + kind copy |
| `backend/alembic/versions/4e1e82354994_*.py` | current head; batch-mode column adds |
| `backend/alembic/versions/1312f37a0f4b_v1_schema.py` | `entry_fts` DDL + trigger pattern for `attachment_fts` |
| `frontend/src/lib/sync/outbox.ts` + `engine.ts` | person-scoping, single-flight cycle, `ApiError.status === 0` = offline |
| `frontend/src/lib/api/imports.ts::requestForm` | multipart POST (moved to `client.ts`) |
| `frontend/src/lib/pwa/storage.ts` | `navigator.storage.persist()` already requested |

## Phase breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `voice-capture-transcription-phase-01.md` | Transcript lifecycle (domain) | Migration + model columns, `attachments/transcripts.py`, idempotent `add_attachment`, settings, `app_setting` + `features.py` switches | — |
| 2 | `voice-capture-transcription-phase-02.md` | HTTP surface | `/api/transcriber/*`, transcript/retry routes, `/api/features` + admin feature routes, wire schema, mic permission, frontend types + feature store + `requestForm` move | 1 |
| 3 | `voice-capture-transcription-phase-03.md` | Transcriber worker + deploy | `worker/transcriber/` package, Dockerfile, compose profile, `just test-worker`, ops docs | 2 |
| 4 | `voice-capture-transcription-phase-04.md` | Durable upload queue | Dexie v10 `pendingUploads`, `sync/uploads.ts`, engine drain | 2 |
| 5 | `voice-capture-transcription-phase-05.md` | Recorder UI | `voice/recorder.ts`, `VoiceRecorder.svelte`, `PendingRecordings.svelte`, editor wiring, recorder honours the switch, `/admin/voice` Steward screen | 4 |
| 6 | `voice-capture-transcription-phase-06.md` | Playback + transcript UI | `AudioAttachment.svelte`, insert-into-body, edit/retry/remove, Viewer display | 5 |
| 7 | `voice-capture-transcription-phase-07.md` | Transcript search + close-out | `attachment_fts` migration, server + local search, FUTURE-IDEAS/ARCHITECTURE/GLOSSARY | 6 |

Phase 3 depends only on phase 2 and may run in parallel with 4–6.

## Deferred / out of scope for v1

- **Cloud / third-party engines** (free online LLMs, hosted STT, the personal-agents project as an
  engine). The protocol allows them with zero app changes; adopting one needs an explicit family
  decision about where the voices go, and a line in `docs/ops/TRANSCRIPTION.md` naming it.
- **AI tidy-up of the transcript** (FUTURE-IDEAS item 11) — opt-in, separate switch.
- **Name hints**: passing life-fact names as Whisper's `initial_prompt` so "Ruth Ellen" is spelled
  right. A real accuracy win; needs a decision about exposing names to the worker. Follow-up.
- **Backfill** of recordings uploaded while transcription was off — the per-recording "Try again"
  (phase 6) covers single cases; a Steward bulk action is a follow-up.
- **Transcript edits offline.** Edit/retry/remove are direct REST calls (the caption precedent),
  disabled offline with a kind explanation. Insert-into-body *is* offline-safe.
- **Waveforms, trimming, pause/resume during recording, word-level timestamps.**
- **Photos UI** (FUTURE-IDEAS item 2) — independent `/plan-feature`.

## End-to-end verification

```powershell
just check-fast
just test-api-ops
just check-e2e-smoke e2e/voice-recording.spec.ts e2e/search.spec.ts
```

Optional-by-design pass: as the Steward open **Voice answers**, switch recording off — the Journaler's
editor loses the Record button, existing recordings still play and their words still search; switch
it on — the button returns. With `EVERTOLD_TRANSCRIBER_TOKEN` unset the transcription switch shows
the "this computer isn't set up" line and new recordings land with no words.

Manual pass (no test covers it): on an iPhone Home-Screen install, record a 30-second answer in
airplane mode, close the app, reopen online — the recording uploads. With
`docker compose --profile transcribe up -d` on the NAS, the words appear within a few minutes.
Tap "Add these words to my memory", sign in as a Viewer, play the recording, search for a word
said only aloud.
