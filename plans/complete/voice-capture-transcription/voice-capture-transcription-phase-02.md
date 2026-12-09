## Notes for future plans (from phase 1)
- Sessions use `expire_on_commit=False`: `claim_next` refreshes rows it updates and `leased_attachment` re-reads from the DB; do the same for any new raw-SQL write on `attachment`.
- `attachments.service.MAX_DURATION_MS` is the single duration ceiling; `InvalidAttachmentIdError` maps to a 4xx at the route.
- `justfile` test recipes take no args: scope with `uv run --project backend pytest <files>`.

## Phase Context
Phase 2 of 7. Phase 1 added the transcript lifecycle (`backend/src/evertold/attachments/transcripts.py`:
`claim_next`, `leased_attachment`, `complete`, `fail`, `set_transcript`, `retry`, errors
`TranscriptionOffError`, `LeaseLostError`, `NotARecordingError`; `add_attachment(...,
attachment_id=, duration_ms=)` with `InvalidAttachmentIdError`; settings `transcriber_token`,
`transcription_available`; `evertold.features` with `get_features`/`set_features` and the two
default-on Steward switches). This phase puts it on HTTP: the **worker API** (Bearer token), the
Journaler's transcript and retry routes, the **feature-switch routes** (what any signed-in person
may read, what the Steward may change), transcript fields on the wire, the microphone permission,
and the matching frontend types plus a cached feature store. Strategy:
`plans/voice-capture-transcription/strategy-voice-capture-transcription.md`.
Run after `voice-capture-transcription-phase-01.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes from
its checkpoint.

# Plan: HTTP surface for transcription

## Context
The worker (phase 3) and the UI (phases 4-6) both need a stable wire contract. The worker API is
a machine surface reachable through the public tunnel (the desktop worker comes in that way), so
its auth, rate limit and 404-when-off behaviour are the security boundary of this feature.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Attachment routes + blob serving pattern | `backend/src/evertold/api/attachments.py` (`get_attachment_blob`, `_enforce_upload_rate_limit`) |
| Wire schema | `backend/src/evertold/api/schemas/attachments.py` (`AttachmentOut`, `AttachmentCaptionIn`) |
| Router registration | `backend/src/evertold/api/__init__.py` (`api_router.include_router(...)`) |
| Error → status map | `backend/src/evertold/main.py::_ERROR_MAP` (list of `(exc, status, copy)`) |
| Token hashing | `evertold.auth.tokens.hash_token`; `hmac.compare_digest` as in `auth/links.py:168` |
| Rate limiting | `evertold.auth.ratelimit`: `RateLimit(max_attempts=, window=)`, `limiter.check(bucket, limit)`, `client_bucket(request, prefix)` |
| Blob path | `evertold.attachments.blobs.blob_path`, `evertold.attachments.service.attachment_root()` |
| Permissions-Policy | `backend/src/evertold/middleware/security_headers.py:55`; test `backend/tests/test_security_headers.py` |
| Multipart client | `frontend/src/lib/api/imports.ts::requestForm` (moves to `client.ts`) |
| Frontend type | `frontend/src/lib/api/attachments.ts::Attachment` |

## Approach
A new `api/transcriber.py` router under `/transcriber`, guarded by one dependency
`require_transcriber` that (a) returns 404 when transcription is off (Steward switch off *or* no host
token) — the surface does not exist — and (b) compares the Bearer token in constant time, counting failures in a per-IP bucket.
Session cookies are irrelevant here: the dependency never resolves a person. Journaler routes stay
in `api/attachments.py` next to `set_caption`, which they mirror. Rejected: putting the worker
behind the Steward session — the NAS sidecar has no browser and no person.

## Implementation Steps
**Model profile:** 1 opus · 5 sonnet · 0 haiku

### Step 1 — Wire schemas
**Model:** sonnet — field additions + small new models
`backend/src/evertold/api/schemas/attachments.py`:
- `AttachmentOut` gains `transcript: str | None`, `transcript_status: TranscriptStatus`,
  `transcript_source: TranscriptSource | None`. Docstring: the transcript travels in the mirror
  (it is small text) so the reading screen and local search work offline; the lease columns
  never leave the server.
- `AttachmentTranscriptIn(BaseModel)`: `transcript: str | None = Field(default=None, max_length=200_000)`.
- New `backend/src/evertold/api/schemas/transcriber.py`:
  - `TranscriberJobOut`: `attachment_id: str`, `lease_id: str`, `mime: str`, `size_bytes: int`, `lease_expires_at: datetime`.
  - `TranscriberResultIn`: `lease_id: str = Field(min_length=36, max_length=36)`, `transcript: str = Field(max_length=200_000)`, `duration_ms: int | None = Field(default=None, ge=1, le=21_600_000)`, `engine: str = Field(default="", max_length=120)` (logged, e.g. `faster-whisper/small/int8`; not stored).
  - `TranscriberFailIn`: `lease_id` as above, `reason: str = Field(default="", max_length=500)`.
  Export from the schemas package `__init__` if the package re-exports (check `api/schemas/__init__.py`).

### Step 2 — Worker API router
**Model:** opus — the feature's security boundary: auth, 404-when-off, lease fencing, blob exposure
Create `backend/src/evertold/api/transcriber.py`:
```python
router = APIRouter(prefix="/transcriber", tags=["transcriber"])

_AUTH_FAILURES = RateLimit(max_attempts=20, window=timedelta(hours=1))
_CALLS = RateLimit(max_attempts=2_000, window=timedelta(hours=1))

def require_transcriber(request: Request, db: SessionDep) -> None:
    settings = get_settings()
    if not transcription_enabled(db):                  # evertold.features: Steward switch AND host token
        raise HTTPException(status_code=404)          # the surface does not exist
    bucket = client_bucket(request, "transcriber-auth")
    if limiter.blocked(bucket, _AUTH_FAILURES):        # check ratelimit.py for blocked/record semantics
        raise HTTPException(status_code=429, detail=_TOO_MANY_ATTEMPTS)
    header = request.headers.get("authorization", "")
    scheme, _, presented = header.partition(" ")
    ok = scheme.lower() == "bearer" and presented and hmac.compare_digest(
        hash_token(presented), hash_token(settings.transcriber_token))
    if not ok:
        limiter.record(bucket, _AUTH_FAILURES)
        logger.warning("Refused a transcriber call with a bad token")
        raise HTTPException(status_code=401, headers={"WWW-Authenticate": "Bearer"})
    if not limiter.check(client_bucket(request, "transcriber"), _CALLS):
        raise HTTPException(status_code=429, detail=_TOO_MANY_ATTEMPTS)

TranscriberDep = Annotated[None, Depends(require_transcriber)]
```
Routes (sync `def`, like every route here; `db: SessionDep`):
- `POST /transcriber/claim` → `TranscriberJobOut` (200) or `Response(status_code=204)` when
  `claim_next` returns None.
- `GET /transcriber/jobs/{attachment_id}/blob?lease_id=…` → `leased_attachment(...)` then
  `FileResponse(blob_path(attachment_root(), a.sha256), media_type=a.mime)` with
  `Cache-Control: no-store` and `Content-Disposition: attachment; filename="<id>.<ext>"` built from
  `mime.media_for_mime(a.mime).extension` (never `original_filename`). Missing file on disk →
  404 + log (integrity gap; the worker reports `fail`).
- `POST /transcriber/jobs/{attachment_id}/result` (`TranscriberResultIn`) → 204. Log id, chars,
  duration, `engine` — never text.
- `POST /transcriber/jobs/{attachment_id}/fail` (`TranscriberFailIn`) → 204.
- `LeaseLostError` → 409 for result/fail/blob (the worker drops the job silently).
Confirm `require_transcriber` runs **before** body parsing is irrelevant here (bodies are tiny)
but **does** run before `get_current_person` would — these routes must not declare
`CurrentPersonDep`. Check `middleware/` for any CSRF/origin check on unsafe methods that would
reject a cookieless POST; if one exists, exempt `/api/transcriber/` there with a comment.
Register in `backend/src/evertold/api/__init__.py` (`from evertold.api.transcriber import router as transcriber_router`; `api_router.include_router(transcriber_router)`).

### Step 3 — Journaler routes + upload form fields + error map
**Model:** sonnet — mirrors `set_caption` and the existing upload route
`backend/src/evertold/api/attachments.py`:
- `upload_attachment` gains `attachment_id: Annotated[str | None, Form(max_length=36)] = None`
  and `duration_ms: Annotated[int | None, Form(ge=1, le=21_600_000)] = None`, passed through.
  Status stays 201 for both new and duplicate (the client treats both as success).
- `PUT /attachments/{attachment_id}/transcript` (`AttachmentTranscriptIn`) → `AttachmentOut` via `transcripts.set_transcript`.
- `POST /attachments/{attachment_id}/transcribe` → `AttachmentOut` via `transcripts.retry`.
`backend/src/evertold/main.py::_ERROR_MAP` additions (kind, plain copy):
- `(TranscriptionOffError, 409, "Writing down recordings isn't turned on here.")` — 409 not 404 for the Journaler route; the worker router raises its own 404 before reaching the domain.
- `(LeaseLostError, 409, "Someone else already finished that one.")`
- `(NotARecordingError, 422, "Only voice recordings have words to write down.")`
- `(InvalidAttachmentIdError, 422, "We couldn't read that file.")`
Place them before `ConflictStateError` / generic entries if MRO ordering matters (see the existing comment about `BlobTooLargeError`).

**Uploads are never gated on the switches.** `upload_attachment` accepts audio whatever
`voice_recording` says: a recording made (and queued on a phone) before the Steward flipped the
switch must still arrive. The switch hides the recorder and stops transcription; it does not make
the server refuse a memory. With transcription off the row simply lands as `transcript_status = none`.

### Step 3b — Feature routes
**Model:** sonnet — two thin routes over `evertold.features`
- `backend/src/evertold/api/schemas/features.py`: `FeaturesOut(voice_recording: bool, transcription: bool)`
  (the *effective* values — all a Journaler/Viewer device needs); `AdminFeaturesOut(voice_recording: bool,
  transcription_switch: bool, transcription_host_ready: bool)` (the Steward's raw choices, plus whether
  the host has a token so the UI can say "this computer isn't set up to write down recordings");
  `AdminFeaturesPatch(voice_recording: bool | None = None, transcription_switch: bool | None = None)`
  applied by `model_fields_set` like `NotificationPrefsPatch`.
- `GET /api/features` in a new `backend/src/evertold/api/features.py` (`CurrentPersonDep`, any role,
  no admin gate) → `FeaturesOut`. Register in `api/__init__.py`.
- `GET /api/admin/features` and `PATCH /api/admin/features` in a new `backend/src/evertold/api/admin/features.py`
  (Steward gate is inherited from the admin router); add the module to the tuple in
  `api/admin/__init__.py` and to its import list. PATCH → `features.set_features(...)` → `AdminFeaturesOut`.

### Step 4 — Microphone permission
**Model:** sonnet — one header value + its test
`backend/src/evertold/middleware/security_headers.py:53-55`: `microphone=()` → `microphone=(self)`;
rewrite the comment above it: recording a voice answer needs the mic on this origin only;
camera and geolocation stay denied. Update the matching assertion in
`backend/tests/test_security_headers.py`. Check `frontend/vite.config.ts` and
`frontend/src/hooks*`/`static/_headers` for a duplicated Permissions-Policy (dev server) and align it.

### Step 5 — Frontend wire types + multipart helper move
**Model:** sonnet — mechanical with a type-check backstop
- Move `requestForm` from `frontend/src/lib/api/imports.ts` to `frontend/src/lib/api/client.ts`
  (exported, same signature, plus an optional `method` defaulting to `'POST'` is **not** needed —
  keep it identical). `imports.ts` imports it from `#lib/api/client.ts`. Zero duplication.
- `frontend/src/lib/api/attachments.ts`: `Attachment` gains `transcript: string | null`,
  `transcript_status: 'none' | 'pending' | 'done' | 'failed'`,
  `transcript_source: 'machine' | 'journaler' | null`. Export `type TranscriptStatus`.
  Add:
  ```ts
  export function uploadAttachment(entryId: string, input: { attachmentId: string; blob: Blob; filename: string; durationMs: number }, fetchFn?: typeof fetch): Promise<Attachment>
  export function setTranscript(attachmentId: string, transcript: string | null): Promise<Attachment>   // PUT via request()
  export function retryTranscription(attachmentId: string): Promise<Attachment>                         // POST via request()
  export function trashAttachment(attachmentId: string): Promise<Attachment>                            // POST via request()
  ```
  `uploadAttachment` builds `FormData` with `file` (blob + filename), `attachment_id`,
  `duration_ms` (rounded int ≥1) and calls `requestForm('/entries/{id}/attachments', form, fetchFn)`.
- New `frontend/src/lib/api/features.ts`: `fetchFeatures(): Promise<Features>`,
  `fetchAdminFeatures()`, `patchAdminFeatures(patch)` (via `request()`), with the three wire types.
- New `frontend/src/lib/features/store.ts`: a small Svelte 5 rune store `features` exposing
  `{ voiceRecording: boolean; transcription: boolean }`. It **defaults to on** (matching the server
  default), refreshes from `fetchFeatures()` at app start and after each sync cycle, and persists the
  last answer to `localStorage` so an offline start uses the last known value instead of flashing the
  recorder on and off. A failed fetch (offline) leaves the cached value alone. Pure
  parse/serialise helpers are unit-tested without a DOM. Consumers: phases 5 and 6.
- Update every test helper that builds an `Attachment` literal (`grep -rn "duration_ms:" frontend/src --include=*.ts`) with the three new fields so `npm run check` stays clean.

## Tests
`backend/tests/test_api_transcriber.py` (new; one representative test per branch — boundary cells
already live on the phase-1 domain tests):
| Test | Setup | Expected |
|---|---|---|
| `test_transcriber_routes_404_when_off` | token unset | `POST /api/transcriber/claim` → 404 |
| `test_transcriber_routes_404_when_steward_switch_off` | token set + valid Bearer, `set_features(transcription=False)` | 404; back on → 204 |
| `test_transcriber_bad_token_401_and_rate_limited` | wrong token ×21 | 401 …, then 429 |
| `test_transcriber_claim_empty_204` | no pending | 204 |
| `test_transcriber_full_cycle` | upload audio as Journaler; claim; GET blob; POST result | blob bytes equal upload; entry pulled via `/api/sync/pull` carries transcript + `done` |
| `test_transcriber_result_with_stale_lease_409` | claim, expire lease (monkeypatch `utcnow`), reclaim; post old lease | 409 |
| `test_transcriber_routes_ignore_session_cookie` | Steward cookie, no Bearer | 401 |
`backend/tests/test_api_features.py` (new):
| Test | Setup | Expected |
|---|---|---|
| `test_features_default_on_for_any_role` | fresh app, token set; Journaler and Viewer | `GET /api/features` → both `true` |
| `test_features_effective_transcription_false_without_token` | token unset | `voice_recording true`, `transcription false` |
| `test_admin_features_steward_only` | Journaler `PATCH /api/admin/features` | 403 |
| `test_admin_patch_changes_only_sent_keys` | PATCH `{voice_recording: false}` | `transcription_switch` unchanged; `GET /api/features` reflects it |
| `test_audio_upload_accepted_when_voice_switch_off` | `voice_recording` off; upload audio | 201, `transcript_status == "none"` when transcription also off |
`backend/tests/test_api_attachments.py` additions:
| Test | Setup | Expected |
|---|---|---|
| `test_upload_with_attachment_id_is_idempotent` | same id posted twice | both 201, same body id, one row |
| `test_put_transcript_journaler_only` | Viewer PUT | 403/404 per guard; Journaler PUT → 200, `transcript_source == "journaler"` |
| `test_retry_when_off_409` | token unset | 409 with the copy above |
| `test_attachment_out_never_leaks_lease` | claimed row via entries API | no `transcript_lease_id` key |
Frontend: `frontend/src/lib/api/attachments.test.ts` — `uploadAttachment` sends multipart with
`attachment_id`/`duration_ms` and no hand-set content-type (fake `fetchFn`).
`frontend/src/lib/features/store.test.ts`: defaults on with an empty cache; restores the cached
value when the fetch fails; a corrupt cache string falls back to on.

## Verification
- `just check-fast`
- Smoke (dev stack, `EVERTOLD_TRANSCRIBER_TOKEN` set to a 32+ char value in `.env`): `just dev-api`,
  then `curl -s -X POST -H "Authorization: Bearer <token>" http://127.0.0.1:8000/api/transcriber/claim -o NUL -w "%{http_code}"` → `204`; with a wrong token → `401`; with the token unset → `404`; with the token set but the Steward switch off
  (`PATCH /api/admin/features {"transcription_switch": false}` as a Steward) → `404`.
