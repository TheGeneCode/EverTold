"""Transcript lifecycle: lease, fencing, switches, and the Journaler-wins rule. Domain only."""

from collections.abc import Iterator
from datetime import timedelta

import pytest
from factories import make_attachment, make_entry, make_journal, make_person
from sqlalchemy.orm import Session

from evertold.attachments.service import NotFoundError
from evertold.attachments.transcripts import (
    LeaseLostError,
    NotARecordingError,
    TranscriptionOffError,
    claim_next,
    complete,
    fail,
    initial_status,
    retry,
    set_transcript,
)
from evertold.config import get_settings
from evertold.features import get_features, set_features
from evertold.journals.service import ConflictStateError, ForbiddenError
from evertold.models import (
    Attachment,
    AttachmentKind,
    Entry,
    EntryStatus,
    TranscriptSource,
    TranscriptStatus,
)
from evertold.models.base import utcnow

TOKEN = "t" * 40


@pytest.fixture
def worker_token(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """This host runs a worker: the token is set."""
    monkeypatch.setenv("EVERTOLD_TRANSCRIBER_TOKEN", TOKEN)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _setup(db: Session, *, count: int = 1) -> tuple[str, list[Attachment]]:
    journaler = make_person(db)
    journal = make_journal(db, journaler)
    entry = make_entry(db, journal, status=EntryStatus.published)
    rows = [
        make_attachment(
            db,
            entry,
            kind=AttachmentKind.audio,
            mime="audio/webm",
            sha256=f"{i:064x}",
            position=i,
        )
        for i in range(count)
    ]
    for row in rows:
        row.transcript_status = TranscriptStatus.pending
    db.commit()
    return journaler.id, rows


def test_initial_status_pending_for_audio_when_enabled(
    db_session: Session, worker_token: None
) -> None:
    assert initial_status(db_session, AttachmentKind.audio) == TranscriptStatus.pending
    assert initial_status(db_session, AttachmentKind.photo) == TranscriptStatus.none


def test_initial_status_none_when_token_unset(db_session: Session) -> None:
    assert initial_status(db_session, AttachmentKind.audio) == TranscriptStatus.none


def test_initial_status_none_when_switch_off(db_session: Session, worker_token: None) -> None:
    set_features(db_session, transcription=False)
    assert initial_status(db_session, AttachmentKind.audio) == TranscriptStatus.none


def test_features_default_on_and_independent(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    feats = get_features(db_session)
    assert feats.voice_recording and feats.transcription_switch
    # Switch on, host token unset: effective transcription is off and the UI can say why.
    assert not feats.transcription
    assert not feats.transcription_host_ready

    after = set_features(db_session, voice_recording=False)
    assert not after.voice_recording
    assert after.transcription_switch

    monkeypatch.setenv("EVERTOLD_TRANSCRIBER_TOKEN", TOKEN)
    get_settings.cache_clear()
    try:
        assert get_features(db_session).transcription
    finally:
        get_settings.cache_clear()


def test_switch_off_leaves_pending_rows_and_resumes(
    db_session: Session, worker_token: None
) -> None:
    _, (row,) = _setup(db_session)
    set_features(db_session, transcription=False)
    with pytest.raises(TranscriptionOffError):
        claim_next(db_session)
    db_session.refresh(row)
    assert row.transcript_status == TranscriptStatus.pending

    set_features(db_session, transcription=True)
    job = claim_next(db_session)
    assert job is not None
    assert job.attachment_id == row.id


def test_claim_next_returns_oldest_pending_and_sets_lease(
    db_session: Session, worker_token: None
) -> None:
    _, (older, newer) = _setup(db_session, count=2)
    older.created_at = utcnow() - timedelta(hours=1)
    db_session.commit()

    job = claim_next(db_session)

    assert job is not None
    assert job.attachment_id == older.id
    db_session.refresh(older)
    db_session.refresh(newer)
    assert older.transcript_attempts == 1
    assert older.transcript_lease_id == job.lease_id
    assert newer.transcript_attempts == 0
    assert newer.transcript_lease_id is None


def test_claim_next_skips_live_lease_and_reclaims_expired(
    db_session: Session, worker_token: None
) -> None:
    _, (row,) = _setup(db_session)
    first = claim_next(db_session)
    assert first is not None
    assert claim_next(db_session) is None

    row.transcript_lease_expires_at = utcnow() - timedelta(minutes=1)
    db_session.commit()
    second = claim_next(db_session)
    assert second is not None
    assert second.attachment_id == row.id
    assert second.lease_id != first.lease_id


def test_claim_next_skips_trashed_attachment_and_trashed_entry(
    db_session: Session, worker_token: None
) -> None:
    _, (a, b) = _setup(db_session, count=2)
    a.deleted_at = utcnow()
    entry = db_session.get(Entry, b.entry_id)
    assert entry is not None
    entry.deleted_at = utcnow()
    db_session.commit()

    assert claim_next(db_session) is None


def test_claim_next_fails_exhausted_expired_lease(db_session: Session, worker_token: None) -> None:
    _, (row,) = _setup(db_session)
    row.transcript_attempts = get_settings().transcription_max_attempts
    row.transcript_lease_id = "x" * 36
    row.transcript_lease_expires_at = utcnow() - timedelta(minutes=1)
    db_session.commit()
    entry = db_session.get(Entry, row.entry_id)
    assert entry is not None
    rev_before = entry.rev

    assert claim_next(db_session) is None

    db_session.refresh(row)
    db_session.refresh(entry)
    assert row.transcript_status == TranscriptStatus.failed
    assert row.transcript_lease_id is None
    assert entry.rev > rev_before


def test_claim_next_raises_when_off(db_session: Session) -> None:
    with pytest.raises(TranscriptionOffError):
        claim_next(db_session)


def test_complete_writes_transcript_and_bumps_rev(db_session: Session, worker_token: None) -> None:
    _, (row,) = _setup(db_session)
    job = claim_next(db_session)
    assert job is not None
    entry = db_session.get(Entry, row.entry_id)
    assert entry is not None
    rev_before = entry.rev

    done = complete(db_session, row.id, job.lease_id, transcript="  hello  ", duration_ms=5000)

    db_session.refresh(entry)
    assert done.transcript == "hello"
    assert done.transcript_status == TranscriptStatus.done
    assert done.transcript_source == TranscriptSource.machine
    assert done.duration_ms == 5000
    assert done.transcript_lease_id is None
    assert entry.rev > rev_before


def test_complete_with_stale_lease_raises(db_session: Session, worker_token: None) -> None:
    _, (row,) = _setup(db_session)
    old = claim_next(db_session)
    assert old is not None
    row.transcript_lease_expires_at = utcnow() - timedelta(minutes=1)
    db_session.commit()
    assert claim_next(db_session) is not None

    with pytest.raises(LeaseLostError):
        complete(db_session, row.id, old.lease_id, transcript="late", duration_ms=None)
    db_session.refresh(row)
    assert row.transcript is None


def test_complete_after_journaler_edit_raises_and_keeps_words(
    db_session: Session, worker_token: None
) -> None:
    person_id, (row,) = _setup(db_session)
    job = claim_next(db_session)
    assert job is not None
    set_transcript(db_session, person_id, row.id, "my own words")

    with pytest.raises(LeaseLostError):
        complete(db_session, row.id, job.lease_id, transcript="machine", duration_ms=None)
    db_session.refresh(row)
    assert row.transcript == "my own words"
    assert row.transcript_source == TranscriptSource.journaler


def test_complete_accepts_empty_transcript_for_silence(
    db_session: Session, worker_token: None
) -> None:
    _, (row,) = _setup(db_session)
    job = claim_next(db_session)
    assert job is not None
    done = complete(db_session, row.id, job.lease_id, transcript="   ", duration_ms=None)
    assert done.transcript == ""
    assert done.transcript_status == TranscriptStatus.done


def test_fail_requeues_then_fails_at_max_attempts(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_TRANSCRIBER_TOKEN", TOKEN)
    monkeypatch.setenv("EVERTOLD_TRANSCRIPTION_MAX_ATTEMPTS", "2")
    get_settings.cache_clear()
    try:
        _, (row,) = _setup(db_session)
        job = claim_next(db_session)
        assert job is not None
        assert fail(db_session, row.id, job.lease_id, reason="boom").transcript_status == (
            TranscriptStatus.pending
        )

        job = claim_next(db_session)
        assert job is not None
        assert fail(db_session, row.id, job.lease_id, reason="boom").transcript_status == (
            TranscriptStatus.failed
        )
    finally:
        get_settings.cache_clear()


def test_set_transcript_refuses_photo_and_non_journaler(db_session: Session) -> None:
    journaler = make_person(db_session)
    viewer = make_person(db_session, name="V")
    entry = make_entry(
        db_session, make_journal(db_session, journaler), status=EntryStatus.published
    )
    photo = make_attachment(db_session, entry)
    audio = make_attachment(
        db_session, entry, kind=AttachmentKind.audio, mime="audio/webm", sha256="b" * 64
    )
    db_session.commit()

    with pytest.raises(NotARecordingError):
        set_transcript(db_session, journaler.id, photo.id, "x")
    with pytest.raises((ForbiddenError, NotFoundError)):
        set_transcript(db_session, viewer.id, audio.id, "x")


def test_retry_refuses_hand_written_words(db_session: Session, worker_token: None) -> None:
    person_id, (row,) = _setup(db_session)
    set_transcript(db_session, person_id, row.id, "mine")
    with pytest.raises(ConflictStateError):
        retry(db_session, person_id, row.id)


def test_set_features_partial_update_leaves_other_switch_and_is_idempotent(
    db_session: Session,
) -> None:
    set_features(db_session, voice_recording=False)
    again = set_features(db_session, voice_recording=False)
    assert not again.voice_recording
    assert again.transcription_switch

    untouched = set_features(db_session)
    assert not untouched.voice_recording

    flipped = set_features(db_session, transcription=False)
    assert not flipped.voice_recording
    assert not flipped.transcription_switch


def test_complete_oversized_transcript_raises_and_leaves_lease_usable(
    db_session: Session, worker_token: None
) -> None:
    _, (row,) = _setup(db_session)
    job = claim_next(db_session)
    assert job is not None

    with pytest.raises(ValueError, match="longer than"):
        complete(db_session, row.id, job.lease_id, transcript="x" * 200_001, duration_ms=None)

    db_session.rollback()
    db_session.refresh(row)
    assert row.transcript is None
    assert row.transcript_status == TranscriptStatus.pending
    assert row.transcript_lease_id == job.lease_id


@pytest.mark.parametrize("duration_ms", [0, -5, 24 * 60 * 60 * 1000 * 10])
def test_complete_ignores_out_of_range_duration(
    db_session: Session, worker_token: None, duration_ms: int
) -> None:
    _, (row,) = _setup(db_session)
    before = row.duration_ms
    job = claim_next(db_session)
    assert job is not None
    done = complete(db_session, row.id, job.lease_id, transcript="hi", duration_ms=duration_ms)
    assert done.duration_ms == before


def test_fail_below_max_clears_lease_so_job_is_reclaimable(
    db_session: Session, worker_token: None
) -> None:
    _, (row,) = _setup(db_session)
    job = claim_next(db_session)
    assert job is not None
    failed = fail(db_session, row.id, job.lease_id, reason="boom")
    assert failed.transcript_lease_id is None
    again = claim_next(db_session)
    assert again is not None
    assert again.attachment_id == row.id


def test_claim_next_retires_exhausted_row_with_null_lease(
    db_session: Session, worker_token: None
) -> None:
    _, (row,) = _setup(db_session)
    row.transcript_attempts = get_settings().transcription_max_attempts
    db_session.commit()

    assert claim_next(db_session) is None
    db_session.refresh(row)
    assert row.transcript_status == TranscriptStatus.failed


def test_set_transcript_blank_and_none_store_null_but_mark_journaler_done(
    db_session: Session, worker_token: None
) -> None:
    person_id, (row,) = _setup(db_session)
    job = claim_next(db_session)
    assert job is not None

    result = set_transcript(db_session, person_id, row.id, "   ")
    assert result.transcript is None
    assert result.transcript_status == TranscriptStatus.done
    assert result.transcript_source == TranscriptSource.journaler
    assert result.transcript_lease_id is None
    with pytest.raises(LeaseLostError):
        complete(db_session, row.id, job.lease_id, transcript="machine", duration_ms=None)

    assert set_transcript(db_session, person_id, row.id, None).transcript is None


def test_retry_requeues_machine_transcript_and_blank_journaler_row(
    db_session: Session, worker_token: None
) -> None:
    person_id, (row,) = _setup(db_session)
    row.transcript_status = TranscriptStatus.failed
    row.transcript_attempts = 3
    row.transcript = "machine text"
    row.transcript_source = TranscriptSource.machine
    db_session.commit()

    result = retry(db_session, person_id, row.id)
    assert result.transcript_status == TranscriptStatus.pending
    assert result.transcript_attempts == 0
    assert result.transcript is None
    assert result.transcript_source is None

    # Journaler cleared their words: nothing hand-written to protect, so retry is allowed.
    set_transcript(db_session, person_id, row.id, None)
    assert retry(db_session, person_id, row.id).transcript_status == TranscriptStatus.pending
