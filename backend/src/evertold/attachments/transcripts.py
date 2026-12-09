"""Transcript lifecycle on a voice recording: who may write the words, and when.

Two writers, one rule. The pull worker writes a *machine* transcript under a lease; the
Journaler writes their own words with `set_transcript`. **A machine result never overwrites
words the Journaler typed**: `set_transcript` flips the row to `done`, which is exactly what makes
the worker's later `complete` a `LeaseLostError` (`leased_attachment` only matches `pending`).

The lease is a fencing token, not a timestamp: a worker that dies mid-job loses nothing — its
lease simply expires and the next `claim_next` re-issues the job under a *new* lease id, so a
late result from the dead worker is rejected even if it arrives before the new holder's.

"Claimed" is not a stored status: it is `transcript_lease_id IS NOT NULL AND
transcript_lease_expires_at > now`, so it can never go stale when a worker vanishes.

Log hygiene: transcripts are memories. Log lines here name ids, statuses and counts only — never
transcript text.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.orm import Session, aliased

from evertold.attachments.service import MAX_DURATION_MS, _writable_attachment
from evertold.config import get_settings
from evertold.features import transcription_enabled
from evertold.journals.service import ConflictStateError
from evertold.models import Attachment, AttachmentKind, Entry, TranscriptSource, TranscriptStatus
from evertold.models.base import utcnow
from evertold.sync.revision import touch

logger = logging.getLogger(__name__)

#: ~20 minutes of speech is ~3k words; generous, but bounded so a runaway client or worker
#: cannot make one attachment's payload unbounded.
MAX_TRANSCRIPT_CHARS = 200_000


class TranscriptionOffError(Exception):
    """The Steward's switch is off, or this host has no transcriber token."""


class LeaseLostError(Exception):
    """A result/failure for a lease that is no longer current (expired, re-issued, or the
    Journaler has since written their own words)."""


class NotARecordingError(Exception):
    """A transcript operation on an attachment that is not a voice recording."""


@dataclass(frozen=True)
class Job:
    """What a worker needs to fetch and transcribe one recording."""

    attachment_id: str
    lease_id: str
    mime: str
    sha256: str
    size_bytes: int
    lease_expires_at: datetime


def _clear_lease(attachment: Attachment) -> None:
    attachment.transcript_lease_id = None
    attachment.transcript_lease_expires_at = None


def _entry_of(session: Session, attachment: Attachment) -> Entry:
    entry = session.get(Entry, attachment.entry_id)
    # FK-guaranteed; a missing parent means the database is broken, which must fail loudly.
    if entry is None:
        raise RuntimeError(f"attachment {attachment.id} has no entry")
    return entry


def _clean_transcript(transcript: str) -> str:
    """Strip and bound-check. Raises `ValueError` (message carries no transcript text)."""
    text = transcript.strip()
    if len(text) > MAX_TRANSCRIPT_CHARS:
        raise ValueError(f"Transcript is longer than {MAX_TRANSCRIPT_CHARS} characters.")
    return text


def initial_status(session: Session, kind: AttachmentKind) -> TranscriptStatus:
    """The status a new attachment starts in: `pending` for a recording when transcription is
    effectively on (Steward switch AND host token), else `none`. Used by `add_attachment`.

    A recording uploaded while transcription is off stays `none` for good — turning the switch
    back on does not retro-queue it; that is the Journaler's (or Steward's) explicit `retry`.
    """
    if kind == AttachmentKind.audio and transcription_enabled(session):
        return TranscriptStatus.pending
    return TranscriptStatus.none


def _fail_exhausted(session: Session, now: datetime, max_attempts: int) -> None:
    """Flip pending rows that have spent every attempt and hold no live lease to `failed`.

    This is how a recording that kills the worker every time (OOM on a long file) stops being
    re-claimed forever: the worker never reports `fail`, its lease just expires, and the next
    claim retires the job here. A row still under a live lease is left alone — its holder may
    yet succeed. `lease IS NULL` is included so lowering `transcription_max_attempts` retires
    rows already past the new ceiling instead of claiming them once more.
    """
    exhausted = session.execute(
        sa.select(Attachment)
        .where(
            Attachment.transcript_status == TranscriptStatus.pending,
            Attachment.transcript_attempts >= max_attempts,
            sa.or_(
                Attachment.transcript_lease_expires_at.is_(None),
                Attachment.transcript_lease_expires_at < now,
            ),
        )
        # Fresh values, not identity-map copies: see `leased_attachment`.
        .execution_options(populate_existing=True)
    ).scalars()
    for attachment in exhausted:
        attachment.transcript_status = TranscriptStatus.failed
        _clear_lease(attachment)
        # `failed` is client-visible (the Journaler sees "we couldn't make out the words").
        touch(_entry_of(session, attachment))
        logger.warning(
            "Transcription gave up on attachment %s after %d attempts",
            attachment.id,
            attachment.transcript_attempts,
        )


def claim_next(session: Session) -> Job | None:
    """Lease the oldest pending recording to a worker, or return None when there is none.

    Raises `TranscriptionOffError` when transcription is off (switch or host token). Pending rows
    are left untouched in that case, so they resume when it comes back on.

    The claim is ONE `UPDATE ... WHERE id = (SELECT ... LIMIT 1) RETURNING`, so two workers can
    never hold the same recording: SQLite's single writer serialises the statements, and the
    second one's subquery no longer sees the first one's row as claimable. The subquery uses
    aliases on purpose — selecting from the bare `Attachment` would auto-correlate to the outer
    UPDATE's table and turn "the oldest one" into "every pending one".

    No `touch` on a plain claim: nothing a client shows changes.
    """
    if not transcription_enabled(session):
        raise TranscriptionOffError("Writing down recordings isn't turned on here.")

    settings = get_settings()
    now = utcnow()
    expires = now + timedelta(minutes=settings.transcription_lease_minutes)
    lease_id = str(uuid.uuid4())

    _fail_exhausted(session, now, settings.transcription_max_attempts)

    candidate_attachment = aliased(Attachment)
    candidate_entry = aliased(Entry)
    candidate = (
        sa.select(candidate_attachment.id)
        .join(candidate_entry, candidate_entry.id == candidate_attachment.entry_id)
        .where(
            candidate_attachment.transcript_status == TranscriptStatus.pending,
            candidate_attachment.transcript_attempts < settings.transcription_max_attempts,
            candidate_attachment.deleted_at.is_(None),
            candidate_entry.deleted_at.is_(None),
            # Comparisons go through the column's `UTCDateTime`, so `now` binds in exactly the
            # representation the column stores (naive UTC) — the comparison is like-for-like.
            sa.or_(
                candidate_attachment.transcript_lease_expires_at.is_(None),
                candidate_attachment.transcript_lease_expires_at < now,
            ),
        )
        .order_by(candidate_attachment.created_at, candidate_attachment.id)
        .limit(1)
        .scalar_subquery()
    )
    row = session.execute(
        sa.update(Attachment)
        .where(Attachment.id == candidate)
        .values(
            transcript_lease_id=lease_id,
            transcript_lease_expires_at=expires,
            # Spent before the work, like `mail/queue.py::claim`: a worker that dies mid-job
            # costs one attempt rather than looping forever.
            transcript_attempts=Attachment.transcript_attempts + 1,
        )
        .returning(Attachment.id, Attachment.mime, Attachment.sha256, Attachment.size_bytes)
        # "fetch", not False: the session factory runs `expire_on_commit=False`, so an
        # `Attachment` already in this session's identity map would otherwise keep its
        # pre-claim attempts/lease after the commit and mislead a later `fail` in the same
        # session.
        .execution_options(synchronize_session="fetch")
    ).one_or_none()
    # Commit even when nothing was claimed: `_fail_exhausted` may have retired rows.
    session.commit()
    if row is None:
        return None
    logger.info("Leased attachment %s for transcription", row.id)
    return Job(
        attachment_id=row.id,
        lease_id=lease_id,
        mime=row.mime,
        sha256=row.sha256,
        size_bytes=row.size_bytes,
        lease_expires_at=expires,
    )


def leased_attachment(session: Session, attachment_id: str, lease_id: str) -> Attachment:
    """The attachment this lease currently holds, or `LeaseLostError`.

    All three must hold: still `pending` (a Journaler edit or a retirement moved it on), this
    exact lease id (a re-issue fenced it), and not expired. Used by the worker's blob route and
    by `complete`/`fail`, so a stale worker can neither read nor write.
    """
    attachment = session.execute(
        sa.select(Attachment)
        .where(
            Attachment.id == attachment_id,
            Attachment.transcript_status == TranscriptStatus.pending,
            Attachment.transcript_lease_id == lease_id,
            Attachment.transcript_lease_expires_at > utcnow(),
        )
        # The fencing decision must use the database's values, never a stale identity-map
        # copy (`expire_on_commit=False` session factory; claims are bulk UPDATEs).
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if attachment is None:
        raise LeaseLostError("That transcription job is no longer yours.")
    return attachment


def complete(
    session: Session,
    attachment_id: str,
    lease_id: str,
    *,
    transcript: str,
    duration_ms: int | None,
) -> Attachment:
    """Store a worker's transcript. Fenced by `leased_attachment`, so it can never land over a
    Journaler's own words. An empty result (silence) is stored as `""`, not `None`: it means
    "transcribed, nothing said", which is different from "not transcribed".
    """
    attachment = leased_attachment(session, attachment_id, lease_id)
    text = _clean_transcript(transcript)
    attachment.transcript = text
    attachment.transcript_status = TranscriptStatus.done
    attachment.transcript_source = TranscriptSource.machine
    if duration_ms is not None and 0 < duration_ms <= MAX_DURATION_MS:
        attachment.duration_ms = duration_ms
    _clear_lease(attachment)
    touch(_entry_of(session, attachment))
    session.commit()
    logger.info("Transcribed attachment %s (%d chars)", attachment.id, len(text))
    return attachment


def fail(session: Session, attachment_id: str, lease_id: str, *, reason: str) -> Attachment:
    """A worker gave up on this job. Releases the lease; the job retries on the next claim until
    `transcription_max_attempts` is spent, then becomes `failed` (client-visible, so `touch`).
    """
    attachment = leased_attachment(session, attachment_id, lease_id)
    max_attempts = get_settings().transcription_max_attempts
    _clear_lease(attachment)
    if attachment.transcript_attempts >= max_attempts:
        attachment.transcript_status = TranscriptStatus.failed
        touch(_entry_of(session, attachment))
    session.commit()
    # Id, counts and the worker's own error only — never transcript text.
    logger.warning(
        "Transcription attempt %d/%d failed for attachment %s (now %s): %s",
        attachment.transcript_attempts,
        max_attempts,
        attachment.id,
        attachment.transcript_status,
        reason[:500],
    )
    return attachment


def set_transcript(
    session: Session, person_id: str, attachment_id: str, transcript: str | None
) -> Attachment:
    """The Journaler writes (or clears) the words themselves. Journaler-only, via
    `_writable_attachment`.

    Always `done`/`journaler` with the lease cleared, even when clearing: that status change is
    what fences any in-flight worker (`complete` then raises `LeaseLostError`), so a machine
    result can never arrive later and replace what the Journaler chose.
    """
    attachment, entry = _writable_attachment(session, person_id, attachment_id)
    if attachment.kind != AttachmentKind.audio:
        raise NotARecordingError("Only a voice recording has words to write down.")
    text = None if transcript is None else _clean_transcript(transcript)
    attachment.transcript = text or None
    attachment.transcript_status = TranscriptStatus.done
    attachment.transcript_source = TranscriptSource.journaler
    _clear_lease(attachment)
    touch(entry)
    session.commit()
    logger.info("Journaler set transcript on attachment %s", attachment.id)
    return attachment


def retry(session: Session, person_id: str, attachment_id: str) -> Attachment:
    """Queue a recording for (re-)transcription. Journaler-only, audio only.

    Refuses to discard words the Journaler wrote by hand — only a machine transcript (or none)
    may be thrown away for a fresh attempt.
    """
    attachment, entry = _writable_attachment(session, person_id, attachment_id)
    if attachment.kind != AttachmentKind.audio:
        raise NotARecordingError("Only a voice recording has words to write down.")
    if not transcription_enabled(session):
        raise TranscriptionOffError("Writing down recordings isn't turned on here.")
    if (
        attachment.transcript_source == TranscriptSource.journaler
        and attachment.transcript is not None
    ):
        raise ConflictStateError("Those words were written by hand, so we'll leave them be.")
    attachment.transcript_status = TranscriptStatus.pending
    attachment.transcript_attempts = 0
    attachment.transcript = None
    attachment.transcript_source = None
    _clear_lease(attachment)
    touch(entry)
    session.commit()
    logger.info("Queued attachment %s for transcription again", attachment.id)
    return attachment
