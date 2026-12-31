"""When does "recordings wait" become "nobody is coming"? Contact memory, the rule, the log."""

import logging
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from factories import make_attachment, make_entry, make_journal, make_person
from sqlalchemy import event
from sqlalchemy.orm import Session

from evertold import app_settings, db
from evertold.attachments import transcriber_presence
from evertold.attachments.transcriber_presence import (
    CONTACT_WRITE_INTERVAL,
    MISSING_AFTER,
    SWITCH_ON_GRACE,
    get_presence,
    is_missing,
    record_contact,
    warn_if_missing,
)
from evertold.config import get_settings
from evertold.features import set_features
from evertold.models import Attachment, AttachmentKind, Entry, EntryStatus, TranscriptStatus

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
LOGGER = transcriber_presence.logger.name


class Clock:
    """Stands in for `utcnow` in the module under test."""

    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(transcriber_presence, "utcnow", clock)
    monkeypatch.setattr(app_settings, "utcnow", clock)
    return clock


@pytest.fixture(autouse=True)
def _worker_token(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("EVERTOLD_TRANSCRIBER_TOKEN", "p" * 40)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _pending(session: Session, *, leased_until: datetime | None = None) -> Attachment:
    journal = make_journal(session, make_person(session))
    entry = make_entry(session, journal, status=EntryStatus.published)
    row = make_attachment(session, entry, kind=AttachmentKind.audio, mime="audio/webm")
    row.transcript_status = TranscriptStatus.pending
    if leased_until is not None:
        row.transcript_lease_id = "l" * 36
        row.transcript_lease_expires_at = leased_until
    session.commit()
    return row


@pytest.mark.parametrize(
    ("waiting", "live_lease", "silence", "expected"),
    [
        pytest.param(1, False, None, True, id="never-contacted"),
        pytest.param(1, False, timedelta(0), False, id="recent"),
        pytest.param(1, False, MISSING_AFTER, False, id="exactly-at-the-limit"),
        pytest.param(1, False, MISSING_AFTER + timedelta(seconds=1), True, id="stale"),
        pytest.param(1, True, MISSING_AFTER * 2, False, id="stale-but-working"),
        pytest.param(1, True, None, False, id="never-contacted-but-working"),
        pytest.param(0, False, MISSING_AFTER * 2, False, id="stale-nothing-waiting"),
        pytest.param(0, False, None, False, id="never-contacted-nothing-waiting"),
        pytest.param(1, False, timedelta(hours=-1), False, id="clock-set-back"),
    ],
)
def test_is_missing(
    waiting: int, live_lease: bool, silence: timedelta | None, expected: bool
) -> None:
    last = None if silence is None else NOW - silence
    assert (
        is_missing(
            waiting=waiting, live_lease=live_lease, last_contact_at=last, switched_at=None, now=NOW
        )
        is expected
    )


@pytest.mark.parametrize(
    ("since_switch", "expected"),
    [
        pytest.param(timedelta(0), False, id="just-switched-on"),
        pytest.param(SWITCH_ON_GRACE - timedelta(seconds=1), False, id="last-second-of-grace"),
        pytest.param(SWITCH_ON_GRACE, True, id="grace-over"),
        pytest.param(timedelta(hours=-1), True, id="clock-set-back"),
    ],
)
def test_is_missing_gives_a_worker_time_after_the_switch(
    since_switch: timedelta, expected: bool
) -> None:
    missing = is_missing(
        waiting=1,
        live_lease=False,
        last_contact_at=NOW - MISSING_AFTER * 2,
        switched_at=NOW - since_switch,
        now=NOW,
    )
    assert missing is expected


def test_switching_back_on_does_not_report_a_healthy_worker_missing(
    db_session: Session, clock: Clock
) -> None:
    record_contact(db_session)
    _pending(db_session)
    set_features(db_session, transcription=False)
    clock.now = NOW + MISSING_AFTER * 2
    set_features(db_session, transcription=True)
    assert not get_presence(db_session).missing
    clock.now += SWITCH_ON_GRACE
    assert get_presence(db_session).missing


def test_presence_counts_only_recordings_nobody_holds(db_session: Session, clock: Clock) -> None:
    _pending(db_session)
    _pending(db_session, leased_until=NOW - timedelta(minutes=1))
    trashed = _pending(db_session)
    trashed.deleted_at = NOW
    in_trashed_entry = _pending(db_session)
    entry = db_session.get(Entry, in_trashed_entry.entry_id)
    assert entry is not None
    entry.deleted_at = NOW
    db_session.commit()

    presence = get_presence(db_session)
    assert presence.waiting == 2
    assert presence.last_contact_at is None
    assert presence.missing

    _pending(db_session, leased_until=NOW + timedelta(minutes=1))
    presence = get_presence(db_session)
    assert presence.waiting == 2
    assert not presence.missing


def test_presence_is_never_missing_while_transcription_is_off(
    db_session: Session, clock: Clock
) -> None:
    _pending(db_session)
    set_features(db_session, transcription=False)
    presence = get_presence(db_session)
    assert presence.waiting == 1
    assert not presence.missing


def test_contact_survives_an_app_restart(db_session: Session, clock: Clock) -> None:
    record_contact(db_session)
    db_session.close()
    db.reset_engine()
    with db.session_scope() as session:
        assert get_presence(session).last_contact_at == NOW


def test_contact_write_is_throttled(db_session: Session, clock: Clock) -> None:
    record_contact(db_session)
    clock.now = NOW + CONTACT_WRITE_INTERVAL - timedelta(seconds=1)
    record_contact(db_session)
    assert get_presence(db_session).last_contact_at == NOW

    clock.now = NOW + CONTACT_WRITE_INTERVAL
    record_contact(db_session)
    assert get_presence(db_session).last_contact_at == clock.now


def test_contact_from_the_future_is_replaced(db_session: Session, clock: Clock) -> None:
    clock.now = NOW + timedelta(days=30)
    record_contact(db_session)
    clock.now = NOW
    record_contact(db_session)
    assert get_presence(db_session).last_contact_at == NOW


def test_two_workers_making_the_first_call_at_once_both_succeed(db_session: Session) -> None:
    """Both have read "never contacted" before either writes."""
    both_writing = threading.Barrier(2, timeout=10)
    errors: list[Exception] = []

    def hold_insert(_conn: object, _cursor: object, statement: str, *_args: object) -> None:
        if statement.startswith("INSERT INTO app_setting"):
            both_writing.wait()

    def call() -> None:
        try:
            with db.session_scope() as session:
                record_contact(session)
        except Exception as exc:
            errors.append(exc)

    engine = db.get_engine()
    event.listen(engine, "before_cursor_execute", hold_insert)
    try:
        workers = [threading.Thread(target=call) for _ in range(2)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=20)
    finally:
        event.remove(engine, "before_cursor_execute", hold_insert)

    assert errors == []
    assert not both_writing.broken
    assert get_presence(db_session).last_contact_at is not None


def test_warns_once_per_absence(
    db_session: Session, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=LOGGER)

    def levels() -> list[int]:
        found = [r.levelno for r in caplog.records if r.name == LOGGER]
        caplog.clear()
        return found

    warn_if_missing(db_session)
    assert levels() == []

    _pending(db_session)
    warn_if_missing(db_session)
    warn_if_missing(db_session)
    assert levels() == [logging.WARNING]

    record_contact(db_session)
    warn_if_missing(db_session)
    warn_if_missing(db_session)
    assert levels() == [logging.INFO]

    clock.now = NOW + MISSING_AFTER + timedelta(minutes=1)
    warn_if_missing(db_session)
    assert levels() == [logging.WARNING]
