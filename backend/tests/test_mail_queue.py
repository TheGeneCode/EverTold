"""`mail/queue.py`: enqueue/claim state transitions, backoff, and dead-lettering."""

import threading
from datetime import timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from factories import make_person
from sqlalchemy.orm import Session

from evertold import db as db_module
from evertold.config import get_settings
from evertold.mail import queue
from evertold.models import EmailJob, EmailJobStatus, utcnow


@pytest.fixture
def mailbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Turns on the dev file mailbox so `enqueue()`/`claim()` see a real transport.

    Request it *before* `db_session` in a test's parameter list so EVERTOLD_DATA_DIR is
    already set by the time this fixture's env vars need to combine with it.
    """
    monkeypatch.setenv("EVERTOLD_MAIL_ENABLED", "true")
    monkeypatch.setenv("EVERTOLD_DEV_MAILBOX", "true")
    get_settings.cache_clear()
    yield tmp_path / "data" / "dev-mail"
    get_settings.cache_clear()


def _count_jobs(session: Session) -> int:
    return session.execute(sa.select(sa.func.count()).select_from(EmailJob)).scalar_one()


def test_enqueue_is_a_no_op_without_a_transport(db_session: Session) -> None:
    person = make_person(db_session)

    result = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload={})

    assert result is None
    assert _count_jobs(db_session) == 0


def test_enqueue_writes_a_pending_job(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)

    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload={})

    assert job is not None
    assert job.status == EmailJobStatus.pending
    assert job.attempts == 0
    assert job.due_at <= utcnow()


def test_enqueue_is_idempotent_per_dedupe_key(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)

    first = queue.enqueue(
        db_session, person_id=person.id, kind="nudge", payload={}, dedupe_key="nudge:p1:1"
    )
    second = queue.enqueue(
        db_session, person_id=person.id, kind="nudge", payload={}, dedupe_key="nudge:p1:1"
    )

    assert first is not None and second is not None
    assert first.id == second.id
    assert _count_jobs(db_session) == 1


def test_enqueue_allows_many_null_dedupe_keys(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)

    for _ in range(3):
        queue.enqueue(db_session, person_id=person.id, kind="nudge", payload={})

    assert _count_jobs(db_session) == 3


def test_claim_increments_attempts_and_is_exclusive(mailbox: Path, db_session: Session) -> None:
    """The second claim fails once the job has actually left `pending` — `claim()` bumps
    `attempts` but, by design, never changes `status` itself (there is no `sending` state),
    so a settle call (`mark_sent`/`mark_failed`) is what makes a repeat claim miss."""
    person = make_person(db_session)
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload={})
    assert job is not None

    first = queue.claim(db_session, job.id)
    assert first is not None
    assert first.attempts == 1
    queue.mark_sent(db_session, first, now=utcnow())

    second = queue.claim(db_session, job.id)

    assert second is None


def test_claim_refuses_a_sent_job(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload={})
    assert job is not None
    queue.mark_sent(db_session, job, now=utcnow())

    result = queue.claim(db_session, job.id)

    assert result is None
    db_session.refresh(job)
    assert job.attempts == 0


def test_due_job_ids_skips_future_jobs(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)
    now = utcnow()
    due = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload={}, due_at=now)
    queue.enqueue(
        db_session,
        person_id=person.id,
        kind="nudge",
        payload={},
        due_at=now + timedelta(hours=1),
    )
    assert due is not None

    ids = queue.due_job_ids(db_session, now=now, limit=10)

    assert ids == [due.id]


def test_mark_failed_backs_off_exponentially(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload={})
    assert job is not None
    now = utcnow()

    for expected_minutes in (5, 10, 20):
        claimed = queue.claim(db_session, job.id, now=now)
        assert claimed is not None
        queue.mark_failed(db_session, claimed, error="boom", now=now)
        db_session.refresh(job)
        assert job.due_at - now == timedelta(minutes=expected_minutes)
        assert job.status == EmailJobStatus.pending


def test_mark_failed_caps_backoff_at_24h(
    mailbox: Path, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_EMAIL_BACKOFF_BASE_MINUTES", "1440")
    get_settings.cache_clear()
    person = make_person(db_session)
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload={})
    assert job is not None
    now = utcnow()

    for _ in range(4):
        claimed = queue.claim(db_session, job.id, now=now)
        assert claimed is not None
        queue.mark_failed(db_session, claimed, error="boom", now=now)

    db_session.refresh(job)
    assert job.due_at - now == timedelta(hours=24)


def test_mark_failed_dead_letters_at_max_attempts(
    mailbox: Path, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_EMAIL_MAX_ATTEMPTS", "2")
    get_settings.cache_clear()
    person = make_person(db_session)
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload={})
    assert job is not None
    now = utcnow()

    for _ in range(2):
        claimed = queue.claim(db_session, job.id, now=now)
        assert claimed is not None
        queue.mark_failed(db_session, claimed, error="boom", now=now)

    db_session.refresh(job)
    assert job.status == EmailJobStatus.dead
    assert job.error == "boom"
    dead = queue.dead_letters(db_session)
    assert [row.id for row in dead] == [job.id]


def test_error_is_truncated(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload={})
    assert job is not None
    now = utcnow()
    claimed = queue.claim(db_session, job.id, now=now)
    assert claimed is not None

    queue.mark_failed(db_session, claimed, error="x" * 5000, now=now)

    db_session.refresh(job)
    assert job.error is not None
    assert len(job.error) == 500


def test_revive_resets_a_dead_job(
    mailbox: Path, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_EMAIL_MAX_ATTEMPTS", "1")
    get_settings.cache_clear()
    person = make_person(db_session)
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload={})
    assert job is not None
    now = utcnow()
    claimed = queue.claim(db_session, job.id, now=now)
    assert claimed is not None
    queue.mark_failed(db_session, claimed, error="boom", now=now)
    db_session.refresh(job)
    assert job.status == EmailJobStatus.dead

    revive_now = utcnow()
    revived = queue.revive(db_session, job.id, now=revive_now)

    assert revived is not None
    assert revived.status == EmailJobStatus.pending
    assert revived.attempts == 0
    assert revived.error is None
    assert revived.due_at == revive_now


def test_revive_ignores_a_pending_job(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload={})
    assert job is not None

    result = queue.revive(db_session, job.id)

    assert result is None
    db_session.refresh(job)
    assert job.status == EmailJobStatus.pending


def test_revive_returns_none_for_an_unknown_job_id(mailbox: Path, db_session: Session) -> None:
    result = queue.revive(db_session, "not-a-real-id")

    assert result is None


def test_claim_returns_none_for_an_unknown_job_id(mailbox: Path, db_session: Session) -> None:
    result = queue.claim(db_session, "not-a-real-id")

    assert result is None


def test_mark_failed_dead_letters_on_the_first_attempt_when_max_attempts_is_one(
    mailbox: Path, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Off-by-one boundary on `job.attempts >= settings.email_max_attempts`: with the
    minimum legal `email_max_attempts=1`, a single failed attempt must dead-letter
    immediately rather than scheduling a backoff retry that would never come due to a
    limit already spent."""
    monkeypatch.setenv("EVERTOLD_EMAIL_MAX_ATTEMPTS", "1")
    get_settings.cache_clear()
    person = make_person(db_session)
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload={})
    assert job is not None
    now = utcnow()

    claimed = queue.claim(db_session, job.id, now=now)
    assert claimed is not None
    assert claimed.attempts == 1
    queue.mark_failed(db_session, claimed, error="boom", now=now)

    db_session.refresh(job)
    assert job.status == EmailJobStatus.dead


def test_enqueue_concurrent_same_dedupe_key_yields_exactly_one_row(
    mailbox: Path, db_session: Session
) -> None:
    """The highest-risk gap flagged in the phase-1 handoff: `enqueue`'s dedupe-key
    IntegrityError re-select path was "only tested sequentially, not with real thread
    concurrency". Two real threads race `enqueue()` with the same `dedupe_key`, paused with
    a `threading.Barrier` so both attempt their insert as close to simultaneously as
    possible (pattern per this repo's `test_notifications.py` TOCTOU race test) — the
    UNIQUE index must let exactly one insert through, and the loser's `IntegrityError`
    handler must hand back the same row the winner created, not raise or return a phantom.
    """
    person = make_person(db_session)
    person_id = person.id  # captured as a plain string: db_session is not thread-safe

    barrier = threading.Barrier(2)
    outcomes: dict[str, object] = {}

    def run(label: str) -> None:
        try:
            with db_module.session_scope() as session:
                real_add = session.add

                def barrier_add(instance: object, *, _add: object = real_add) -> None:
                    if isinstance(instance, EmailJob):
                        barrier.wait(timeout=5)
                    _add(instance)

                session.add = barrier_add  # type: ignore[method-assign]
                outcomes[label] = queue.enqueue(
                    session,
                    person_id=person_id,
                    kind="nudge",
                    payload={},
                    dedupe_key="nudge:race:1",
                )
        except BaseException as error:  # noqa: BLE001 -- surfaced across a thread boundary
            outcomes[label] = error

    thread_a = threading.Thread(target=run, args=("a",))
    thread_b = threading.Thread(target=run, args=("b",))
    thread_a.start()
    thread_b.start()
    thread_a.join(timeout=10)
    thread_b.join(timeout=10)

    for label, outcome in outcomes.items():
        assert not isinstance(outcome, BaseException), f"thread {label} raised: {outcome!r}"
        assert isinstance(outcome, EmailJob)

    job_ids = {outcome.id for outcome in outcomes.values()}  # type: ignore[union-attr]
    assert len(job_ids) == 1, "both threads must agree on the single surviving row"
    db_session.expire_all()
    assert _count_jobs(db_session) == 1
