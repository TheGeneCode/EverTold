## Phase Context
Phase 1 of 7. The attachment substrate (`plans/complete/23 - attachment-substrate/`) stores audio
and reserved `attachment.transcript` / `attachment.duration_ms`. This phase adds the **transcript
lifecycle** on the attachment row — status, lease, attempts, source — the domain functions a
worker and a Journaler drive it with, and makes `add_attachment` idempotent on a client-minted id.
No HTTP, no UI. It also adds the **Steward feature switches** (voice recording and
transcription, both default on) and the persistence behind them: the feature is optional, and not
every host can run Whisper. Strategy: `plans/voice-capture-transcription/strategy-voice-capture-transcription.md`.
Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it
resumes from its checkpoint.

# Plan: Transcript lifecycle (domain)

## Context
Phase 2's worker API and phase 6's Journaler controls both need one place that decides who may
write a transcript and when. The hard rule: a machine result never overwrites words the Journaler
typed, and a worker that dies mid-job loses nothing — its lease simply expires.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Attachment model | `backend/src/evertold/models/attachment.py` (`Attachment`, `AttachmentKind`) |
| Enum column helper | `evertold.models.base.enum_type`, `utcnow`, `new_id`, `UTCDateTime` |
| Write guard | `evertold.attachments.service._writable_attachment(session, person_id, attachment_id) -> (Attachment, Entry)` |
| Sync stamp | `evertold.sync.revision.touch(entry)` — call on every row change, or clients never see it |
| Domain errors | `evertold.journals.service.NotFoundError`, `ConflictStateError` |
| Migration head | `backend/alembic/versions/4e1e82354994_*.py` (revision `4e1e82354994`) |
| Settings pattern | `backend/src/evertold/config.py` — `dev_session_token` + `_blank_dev_session_token_is_unset` (line ~276) |
| Tests | `backend/tests/test_attachment_service.py`, fixtures `db_session`, `blob_root` from `backend/tests/conftest.py`; factories in `backend/tests/factories.py` |

## Approach
Five columns on `attachment` rather than a separate job table: the lifecycle is 1:1 with the
recording, already rides the entry's `rev`, and is exported/imported with the row. Claiming is a
single `UPDATE … WHERE id = (SELECT … LIMIT 1) RETURNING id` so two workers can never claim the same
recording (SQLite's single writer makes this atomic). A lease id (UUID) rather than "claimed_at"
alone, so a result from a worker whose lease expired and was re-issued is rejected even if it
arrives before the new holder's. Rejected: a status enum with `claimed` — "claimed" is derivable
from `lease_id IS NOT NULL AND lease_expires_at > now`, and a stored `claimed` state goes stale
when a worker dies.

## Implementation Steps
**Model profile:** 2 opus · 4 sonnet · 1 haiku

### Step 1 — Model columns + enums
**Model:** sonnet — additive fields on a named model
`backend/src/evertold/models/attachment.py`:
- Add `class TranscriptStatus(StrEnum)`: `none = "none"` (not a recording, or transcription off
  at upload), `pending = "pending"`, `done = "done"`, `failed = "failed"`.
- Add `class TranscriptSource(StrEnum)`: `machine = "machine"`, `journaler = "journaler"`.
- New mapped columns on `Attachment` (after `transcript`):
  - `transcript_status: Mapped[TranscriptStatus] = mapped_column(enum_type(TranscriptStatus), nullable=False, default=TranscriptStatus.none, server_default="none")`
  - `transcript_source: Mapped[TranscriptSource | None] = mapped_column(enum_type(TranscriptSource))`
  - `transcript_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")`
  - `transcript_lease_id: Mapped[str | None] = mapped_column(String(36))`
  - `transcript_lease_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime())`
- Add to `__table_args__`: `sa.Index("ix_attachment_transcript_status", "transcript_status", "created_at")`.
- Replace the "Reserved for FUTURE-IDEAS item 1" comment on `transcript` with: written by the
  worker (`attachments/transcripts.py::complete`) or the Journaler (`set_transcript`); never
  written into `Entry.body` by the server — see strategy "Where the transcript lands".
- Export both enums from `backend/src/evertold/models/__init__.py` alongside `AttachmentKind`.
- Check `enum_type`'s signature in `models/base.py` and match how `AttachmentKind` uses it
  exactly (it may emit a CHECK constraint whose name the migration must repeat).

### Step 2 — Alembic migration
**Model:** opus — SQLite ADD COLUMN NOT NULL needs a server default; `test_migrations.py::test_migration_matches_metadata` compares index names and enum CHECKs
Create `backend/alembic/versions/<new_rev>_add_attachment_transcript_lifecycle.py` (it also creates
the `app_setting` table from Step 3b) with
`down_revision = "4e1e82354994"` (confirm with `cd backend; uv run alembic heads` first — if the
head has moved, chain onto the real head). Docstring states: adds the five transcript lifecycle
columns + `ix_attachment_transcript_status`; backfills `transcript_status = 'done'`,
`transcript_source = 'machine'` for any row whose `transcript IS NOT NULL` (imported archives);
also `op.create_table("app_setting", key String(64) PK, value String(200) not null, updated_at
UTCDateTime not null)` (no seed rows — an absent key means the code default, so a fresh install and
an upgraded one behave the same); reversible — downgrade drops `app_setting`, then the index, then
the columns under `op.batch_alter_table("attachment")`.
Upgrade inside `with op.batch_alter_table("attachment") as batch:`:
- `batch.add_column(sa.Column("transcript_status", sa.String(<len enum_type uses>), nullable=False, server_default="none"))` — mirror the exact column type/CHECK `enum_type` generates for `AttachmentKind` in the substrate migration (`grep -l "add_attachment" backend/alembic/versions/`), including any named CHECK constraint.
- `transcript_source` (nullable, same enum treatment), `transcript_attempts` (`sa.Integer`, `nullable=False`, `server_default="0"`), `transcript_lease_id` (`sa.String(36)`), `transcript_lease_expires_at` (same type the substrate migration used for `deleted_at`).
- After the batch: `op.create_index("ix_attachment_transcript_status", "attachment", ["transcript_status", "created_at"])`, then the backfill `op.execute("UPDATE attachment SET transcript_status='done', transcript_source='machine' WHERE transcript IS NOT NULL")`.
Run `cd backend; uv run pytest tests/test_migrations.py -q` before moving on.

### Step 3 — Settings
**Model:** sonnet — follows the `dev_session_token` pattern
`backend/src/evertold/config.py`, in `Settings`:
- `transcriber_token: str | None = Field(default=None, min_length=32)` with a `mode="before"`
  validator `_blank_transcriber_token_is_unset` identical in shape to
  `_blank_dev_session_token_is_unset` (blank ⇒ None). Comment: one machine credential for the
  pull worker; unset means this host runs no transcription (recording still works).
- `transcription_lease_minutes: int = Field(default=60, ge=5, le=1440)` — a 20-minute recording on
  NAS CPU with `small` int8 can take ~20-40 min; the lease must outlive one honest job.
- `transcription_max_attempts: int = Field(default=3, ge=1, le=10)`.
- `@property transcription_available -> bool: return self.transcriber_token is not None` — the
  **host** can accept a worker. Whether the family *wants* it is the Steward switch (Step 3b);
  the effective answer is `features.transcription_enabled(session)`, never this property alone.
Add three keys to `.env.example`, comment on the line **above** each key (no inline comments):
`EVERTOLD_TRANSCRIBER_TOKEN=` (blank; "generate with `python -c "import secrets; print(secrets.token_urlsafe(32))"`; blank = this host does not transcribe"),
`EVERTOLD_TRANSCRIPTION_LEASE_MINUTES=60`, `EVERTOLD_TRANSCRIPTION_MAX_ATTEMPTS=3`.
`backend/tests/test_env_example.py` likely asserts env/settings parity — run it.

### Step 3b — Steward feature switches (`app_setting` + `features.py`)
**Model:** sonnet — small key/value store with a typed read path
- `backend/src/evertold/models/misc.py`: `class AppSetting(Base)`: `__tablename__ = "app_setting"`,
  `key: Mapped[str]` (String(64), PK), `value: Mapped[str]` (String(200)), `updated_at` (`UTCDateTime`,
  `default=utcnow`, `onupdate=utcnow`). Export from `models/__init__.py`. Not `SyncMixin`: these are
  instance settings, not memories, and never travel in sync pull.
- New `backend/src/evertold/features.py`:
  ```python
  @dataclass(frozen=True)
  class Features:
      voice_recording: bool            # Steward switch, default True: show the recorder
      transcription_switch: bool       # the Steward's raw choice (default True), what the admin toggle shows
      transcription: bool              # EFFECTIVE: transcription_switch AND host token present
      transcription_host_ready: bool   # token present -- lets the admin UI explain a greyed switch

  def get_features(session: Session) -> Features
  def voice_recording_enabled(session: Session) -> bool
  def transcription_enabled(session: Session) -> bool
  def set_features(session: Session, *, voice_recording: bool | None = None, transcription: bool | None = None) -> Features
  ```
  Keys `voice_recording_enabled` / `transcription_enabled`, values `"1"`/`"0"`; a missing row means
  **on** (one `DEFAULTS` dict — the single place to change the default). `set_features` upserts only
  the sent keys and commits. The two switches are independent: a family can keep recording with
  transcription off (hosts that cannot run Whisper), or the reverse. Log key + new value at INFO.
- **What "off" does and does not do** (comment this in `features.py`; it is the contract for phases
  2-6): off hides the recorder and stops *new* transcription jobs and worker claims. It never
  hides, blocks or deletes anything that already exists — recordings stay playable, transcripts stay
  readable and searchable, and a recording already on a phone still uploads (memories are sacred; a
  switch flipped after a person pressed Record must not lose their voice). Pending jobs wait and
  resume if the switch comes back on.

### Step 4 — `attachments/transcripts.py` (lifecycle)
**Model:** opus — atomic claim, lease fencing, and the "Journaler wins" invariant are silent-failure surfaces
Create `backend/src/evertold/attachments/transcripts.py`. Imports: `uuid`, `datetime.timedelta`,
`sqlalchemy as sa`, `Session`, `evertold.features.transcription_enabled`,
`evertold.models import Attachment, AttachmentKind, Entry, TranscriptStatus, TranscriptSource`,
`evertold.models.base import utcnow`, `evertold.sync.revision import touch`,
`evertold.attachments.service import _writable_attachment, NotFoundError, ConflictStateError`
(if the import would be circular, move `_writable_attachment` use behind a local import and say why).

```python
MAX_TRANSCRIPT_CHARS = 200_000   # ~20 min of speech is ~3k words; generous, bounded.

class TranscriptionOffError(Exception): ...      # Steward switch off, or this host has no token
class LeaseLostError(Exception): ...             # result/fail for a lease that is no longer current
class NotARecordingError(Exception): ...         # transcript op on a photo

@dataclass(frozen=True)
class Job:
    attachment_id: str
    lease_id: str
    mime: str
    sha256: str
    size_bytes: int
    lease_expires_at: datetime

def initial_status(session: Session, kind: AttachmentKind) -> TranscriptStatus
    # audio and features.transcription_enabled(session) -> pending; else none. Used by add_attachment.

def claim_next(session: Session) -> Job | None
def complete(session: Session, attachment_id: str, lease_id: str, *, transcript: str, duration_ms: int | None) -> Attachment
def fail(session: Session, attachment_id: str, lease_id: str, *, reason: str) -> Attachment
def set_transcript(session: Session, person_id: str, attachment_id: str, transcript: str | None) -> Attachment
def retry(session: Session, person_id: str, attachment_id: str) -> Attachment
def leased_attachment(session: Session, attachment_id: str, lease_id: str) -> Attachment
```
Rules, each worth a comment:
- **claim_next**: raise `TranscriptionOffError` when `not transcription_enabled(session)` (switch off or no host
  token); pending rows are left untouched so they resume when it is turned back on. One
  statement: `UPDATE attachment SET transcript_lease_id=:lease, transcript_lease_expires_at=:exp,
  transcript_attempts = transcript_attempts + 1 WHERE id = (SELECT a.id FROM attachment a JOIN
  entry e ON e.id = a.entry_id WHERE a.transcript_status='pending' AND a.deleted_at IS NULL AND
  e.deleted_at IS NULL AND (a.transcript_lease_expires_at IS NULL OR a.transcript_lease_expires_at
  < :now) ORDER BY a.created_at LIMIT 1) RETURNING id, mime, sha256, size_bytes`. Lease id =
  `str(uuid.uuid4())`. Bind `:now`/`:exp` as the same aware-UTC representation the column stores
  (check `UTCDateTime`'s `process_bind_param` and bind via that type, e.g.
  `sa.bindparam("now", type_=UTCDateTime())`, so the string comparison is like-for-like).
  Before the update, in the same transaction, flip any pending row whose lease expired **and**
  `transcript_attempts >= max_attempts` to `failed` (clear lease) and `touch` its entry — that is
  how a recording that kills the worker every time (OOM) stops being re-claimed forever. No
  `touch` on a plain claim: nothing a client shows changes. Commit. Return `Job` or None.
- **leased_attachment**: row by id where `transcript_status == pending` and
  `transcript_lease_id == lease_id` and lease not expired; else `LeaseLostError`. Used by the
  worker blob route and by complete/fail.
- **complete**: `leased_attachment` (so a Journaler edit — status now `done` — makes this a
  `LeaseLostError`). Strip; reject len > `MAX_TRANSCRIPT_CHARS` with `ValueError`. Empty after
  strip is allowed (silence) and stored as `""`. Set transcript, `status=done`, `source=machine`,
  `duration_ms` if not None and `0 < duration_ms <= 6*3600*1000`, clear lease; `touch(entry)`; commit.
- **fail**: `leased_attachment`; clear lease; if `transcript_attempts >= max_attempts` → `failed`
  and `touch(entry)`, else stays `pending` (next claim retries). Log `reason[:500]` at WARNING
  with the attachment id only — never transcript text. Commit.
- **set_transcript**: `_writable_attachment` (Journaler of a non-trashed entry);
  `NotARecordingError` if `kind != audio`; `None` or blank ⇒ transcript `None`, else stripped and
  length-checked. Always `status=done`, `source=journaler`, clear lease. `touch(entry)`; commit.
- **retry**: `_writable_attachment`; audio only; `TranscriptionOffError` if `not transcription_enabled(session)`;
  `ConflictStateError("Those words were written by hand, so we'll leave them be.")` if
  `source == journaler` and transcript is not None. Else `status=pending`, attempts 0, clear lease,
  transcript None, source None. `touch(entry)`; commit.
- Log lines name ids and statuses only; transcripts are memories and stay out of logs
  (`docs/` log hygiene, `plans/complete/22 - backend-hardening-log-hygiene/`).
Re-export the public names from `backend/src/evertold/attachments/__init__.py`.

### Step 5 — Idempotent, transcript-aware `add_attachment`
**Model:** sonnet — scoped edit with an explicit spec
`backend/src/evertold/attachments/service.py::add_attachment` gains keyword args
`attachment_id: str | None = None` and `duration_ms: int | None = None`:
- Before sniffing (after `_require_writable_entry`, **before** the per-entry cap so a retry of the
  25th file is not refused as "too many"): if `attachment_id` is given, validate with
  `uuid.UUID(attachment_id)` (`ValueError` → raise `InvalidAttachmentIdError`, a new exception in
  this module). `existing = session.get(Attachment, attachment_id)`: if it exists and
  `existing.entry_id == entry.id` → return it **without reading the stream** (log "duplicate
  upload"); if it exists on another entry → `ConflictStateError("That recording belongs to another memory.")`.
- Row: `id=attachment_id or new_id()`, `duration_ms` kept only if `0 < duration_ms <= 6*3600*1000`,
  `transcript_status=transcripts.initial_status(session, media.kind)` (import inside the function if the
  module import would be circular).
- Return type unchanged. Update the docstring's numbered order to include the idempotency check.

### Step 6 — Tests + importer status
**Model:** haiku — transcribe the Tests table below; small importer edit fully specified
- `backend/src/evertold/importer/apply.py` near line 479 (the `"transcript": record["transcript"]`
  mapping): add `"transcript_status": TranscriptStatus.done if record["transcript"] is not None else TranscriptStatus.none`
  and `"transcript_source": TranscriptSource.machine if record["transcript"] is not None else None`.
  Imported recordings without words are **not** auto-queued — that is a Steward choice (Deferred: backfill).
- New `backend/tests/test_attachment_transcripts.py` (pure domain, `db_session` only, no `client`)
  and additions to `backend/tests/test_attachment_service.py`, per the table. Use a
  `monkeypatch`/settings-override fixture for the token and `features.set_features` for the switches,
  the way existing tests toggle settings (grep
  `get_settings.cache_clear` in `backend/tests/conftest.py` for the house pattern).

## Tests
| Test | Setup | Expected |
|---|---|---|
| `test_initial_status_pending_for_audio_when_enabled` | token set, switch at default (on) | audio → `pending`, photo → `none` |
| `test_initial_status_none_when_token_unset` | token unset | audio → `none` |
| `test_initial_status_none_when_switch_off` | token set, `set_features(transcription=False)` | audio → `none` |
| `test_features_default_on_and_independent` | fresh db; flip one switch | both on; flipping one leaves the other; `transcription` False with switch on but token unset, `transcription_host_ready` False |
| `test_switch_off_leaves_pending_rows_and_resumes` | pending row; switch off → `claim_next`; switch on → `claim_next` | `TranscriptionOffError`, row still `pending`; then claimed |
| `test_claim_next_returns_oldest_pending_and_sets_lease` | two pending audio rows | older returned, attempts=1, lease set |
| `test_claim_next_skips_live_lease_and_reclaims_expired` | row with lease expiring in future / past | None / same row with new lease id |
| `test_claim_next_skips_trashed_attachment_and_trashed_entry` | soft-deleted rows | None |
| `test_claim_next_fails_exhausted_expired_lease` | attempts=max, lease expired | status `failed`, entry rev bumped, returns None |
| `test_claim_next_raises_when_off` | token unset | `TranscriptionOffError` |
| `test_complete_writes_transcript_and_bumps_rev` | claimed row | status done, source machine, duration set, entry rev > before |
| `test_complete_with_stale_lease_raises` | re-claimed row, old lease id | `LeaseLostError`, transcript unchanged |
| `test_complete_after_journaler_edit_raises_and_keeps_words` | claim, then `set_transcript` | `LeaseLostError`; transcript = Journaler's |
| `test_complete_accepts_empty_transcript_for_silence` | claimed row, `"   "` | transcript `""`, done |
| `test_fail_requeues_then_fails_at_max_attempts` | max=2 | 1st fail → pending; 2nd claim+fail → failed |
| `test_set_transcript_refuses_photo_and_non_journaler` | photo row; viewer person | `NotARecordingError`; `ForbiddenError`/`NotFoundError` per guard |
| `test_retry_refuses_hand_written_words` | journaler-sourced transcript | `ConflictStateError` |
| `test_add_attachment_same_id_twice_returns_existing_without_reading` | same id, second stream raises if iterated | one row, same id |
| `test_add_attachment_same_id_other_entry_conflicts` | id used on entry A, upload to B | `ConflictStateError` |
| `test_add_attachment_rejects_malformed_id` | `"not-a-uuid"` | `InvalidAttachmentIdError` |
| `test_add_attachment_duration_out_of_range_dropped` | `duration_ms=-5` | `duration_ms is None` |
| `test_migration_backfills_imported_transcripts` (in `test_migrations.py` style if a data-migration test precedent exists; else skip and note) | row with transcript before upgrade | `done`/`machine` after |

## Verification
- `cd backend; uv run alembic upgrade head` then `uv run alembic downgrade -1` then `upgrade head` on a scratch DB (`EVERTOLD_DATA_DIR` pointed at a temp dir) — both directions succeed.
- `just check-fast`
