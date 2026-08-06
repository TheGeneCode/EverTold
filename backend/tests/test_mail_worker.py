"""`mail/worker.py::run_email_tick`: one sweep of the outbox."""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from factories import make_person
from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.mail import queue, worker
from evertold.mail.transport import TransportError
from evertold.mail.worker import run_email_tick
from evertold.models import EmailJob, EmailJobStatus, utcnow

_PAYLOAD = {
    "display_name": "Mary",
    "weekday": "Tuesday",
    "question": "What was your first job?",
    "prompt_id": "p-1",
    "steward": "Sam",
}


@pytest.fixture
def mailbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Turns on the dev file mailbox so the worker has a real transport to send through.

    Request it *before* `db_session` in a test's parameter list so EVERTOLD_DATA_DIR is
    already set by the time this fixture's env vars need to combine with it.
    """
    monkeypatch.setenv("EVERTOLD_MAIL_ENABLED", "true")
    monkeypatch.setenv("EVERTOLD_DEV_MAILBOX", "true")
    get_settings.cache_clear()
    yield tmp_path / "data" / "dev-mail"
    get_settings.cache_clear()


def test_worker_sends_and_marks_sent(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)
    person.email = "person@example.com"
    db_session.commit()
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload=_PAYLOAD)
    assert job is not None

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (1, 0)
    files = list(mailbox.glob("*.json"))
    assert len(files) == 1
    written = json.loads(files[0].read_text(encoding="utf-8"))
    assert written["to"] == "person@example.com"
    db_session.refresh(job)
    assert job.status == EmailJobStatus.sent
    assert job.sent_at is not None


def test_worker_sends_each_job_once(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)
    person.email = "person@example.com"
    db_session.commit()
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload=_PAYLOAD)
    assert job is not None

    for _ in range(3):
        run_email_tick(db_session)

    assert len(list(mailbox.glob("*.json"))) == 1
    db_session.refresh(job)
    assert job.attempts == 1


def test_worker_suppresses_a_job_with_no_address(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload=_PAYLOAD)
    assert job is not None

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (1, 0)
    assert list(mailbox.glob("*.json")) == []
    db_session.refresh(job)
    assert job.status == EmailJobStatus.sent


def test_worker_retries_a_transport_error(
    mailbox: Path, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    person = make_person(db_session)
    person.email = "person@example.com"
    db_session.commit()
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload=_PAYLOAD)
    assert job is not None

    class FailingTransport:
        def send(self, message: object) -> None:
            raise TransportError("relay refused the connection")

    monkeypatch.setattr(worker, "get_transport", lambda settings=None: FailingTransport())
    now = utcnow()

    sent, failed = run_email_tick(db_session, now=now)

    assert (sent, failed) == (0, 1)
    assert list(mailbox.glob("*.json")) == []
    db_session.refresh(job)
    assert job.status == EmailJobStatus.pending
    assert job.attempts == 1
    assert job.due_at > now


def test_worker_survives_one_bad_job(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)
    person.email = "person@example.com"
    db_session.commit()
    now = utcnow()
    # Missing the required render context keys makes `render()` raise UndefinedError for
    # this one job.
    bad = queue.enqueue(
        db_session,
        person_id=person.id,
        kind="nudge",
        payload={"display_name": "Mary"},
        due_at=now - timedelta(minutes=2),
    )
    good = queue.enqueue(
        db_session,
        person_id=person.id,
        kind="nudge",
        payload=_PAYLOAD,
        due_at=now - timedelta(minutes=1),
    )
    assert bad is not None and good is not None

    sent, failed = run_email_tick(db_session, now=now)

    assert (sent, failed) == (1, 1)
    db_session.refresh(bad)
    db_session.refresh(good)
    assert bad.status == EmailJobStatus.pending
    assert good.status == EmailJobStatus.sent


def test_worker_honours_the_batch_size(
    mailbox: Path, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_EMAIL_BATCH_SIZE", "2")
    get_settings.cache_clear()
    person = make_person(db_session)
    person.email = "person@example.com"
    db_session.commit()
    for i in range(5):
        queue.enqueue(
            db_session, person_id=person.id, kind="nudge", payload=_PAYLOAD, dedupe_key=f"k{i}"
        )

    run_email_tick(db_session)

    assert len(list(mailbox.glob("*.json"))) == 2


def test_worker_isolates_an_unexpected_exception_shape(
    mailbox: Path, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`test_worker_retries_a_transport_error` only covers `TransportError` specifically,
    and `test_worker_survives_one_bad_job` only covers `KeyError` from a malformed payload
    (flagged in the handoff as "not every exception shape a real `Transport.send` could
    raise"). A generic, un-anticipated exception (e.g. a bug in a real transport, not a
    `TransportError`) must still be caught by the per-job isolation and back the job off —
    not propagate and kill the whole tick, and not crash the batch."""
    person = make_person(db_session)
    person.email = "person@example.com"
    db_session.commit()
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload=_PAYLOAD)
    assert job is not None

    class ExplodingTransport:
        def send(self, message: object) -> None:
            raise RuntimeError("unexpected bug, not a TransportError")

    monkeypatch.setattr(worker, "get_transport", lambda settings=None: ExplodingTransport())
    now = utcnow()

    sent, failed = run_email_tick(db_session, now=now)

    assert (sent, failed) == (0, 1)
    db_session.refresh(job)
    assert job.status == EmailJobStatus.pending
    assert job.attempts == 1
    assert job.error is not None
    assert "RuntimeError" in job.error
    assert job.due_at > now


def test_worker_renders_from_the_job_kind(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)
    person.email = "person@example.com"
    db_session.commit()
    payload = {
        "display_name": "Mary",
        "weekday": "Tuesday",
        "question": "What was your first job?",
        "prompt_id": "p-1",
        "steward": "Sam",
    }
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload=payload)
    assert job is not None

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (1, 0)
    written = json.loads(next(mailbox.glob("*.json")).read_text(encoding="utf-8"))
    assert written["subject"] == "Mary, your Tuesday question is ready"
    assert written["html"] and written["text"]
    assert written["html"] != written["text"]


def test_worker_sets_list_unsubscribe_when_present(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)
    person.email = "person@example.com"
    db_session.commit()
    payload = {
        "display_name": "Mary",
        "weekday": "Tuesday",
        "question": "What was your first job?",
        "prompt_id": "p-1",
        "steward": "Sam",
        "unsubscribe_url": "https://evertold.example.com/unsubscribe?kind=nudge#tok-1",
    }
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload=payload)
    assert job is not None

    run_email_tick(db_session)

    written = json.loads(next(mailbox.glob("*.json")).read_text(encoding="utf-8"))
    assert (
        written["headers"]["List-Unsubscribe"]
        == "<https://evertold.example.com/unsubscribe?kind=nudge#tok-1>"
    )


def test_worker_omits_list_unsubscribe_for_link_mail(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)
    person.email = "person@example.com"
    db_session.commit()
    payload = {
        "purpose": "claim",
        "journaler": "Mary",
        "claim_url": "https://evertold.example.com/join#tok-1",
        "steward": "Sam",
    }
    job = queue.enqueue(db_session, person_id=person.id, kind="link", payload=payload)
    assert job is not None

    run_email_tick(db_session)

    written = json.loads(next(mailbox.glob("*.json")).read_text(encoding="utf-8"))
    assert "List-Unsubscribe" not in written["headers"]


def test_worker_dead_letters_an_unknown_kind(
    mailbox: Path, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_EMAIL_MAX_ATTEMPTS", "1")
    get_settings.cache_clear()
    person = make_person(db_session)
    person.email = "person@example.com"
    db_session.commit()
    job = queue.enqueue(db_session, person_id=person.id, kind="gibberish", payload={})
    assert job is not None

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (0, 1)
    db_session.refresh(job)
    assert job.status == EmailJobStatus.dead
    assert job.error is not None
    assert "gibberish" in job.error


def test_worker_dead_letters_an_unknown_kind_with_the_right_exception_type(
    mailbox: Path, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`test_worker_dead_letters_an_unknown_kind` only confirms the job dead-letters and that
    the kind name appears in the error string, which a coincidental KeyError could also
    satisfy. Pin down that the failure is specifically render.py's `UnknownEmailKindError`,
    the class worker.py is documented to treat as a normal per-job dead-letter rather than a
    batch-ending failure."""
    monkeypatch.setenv("EVERTOLD_EMAIL_MAX_ATTEMPTS", "1")
    get_settings.cache_clear()
    person = make_person(db_session)
    person.email = "person@example.com"
    db_session.commit()
    job = queue.enqueue(db_session, person_id=person.id, kind="gibberish", payload={})
    assert job is not None

    run_email_tick(db_session)

    db_session.refresh(job)
    assert job.status == EmailJobStatus.dead
    assert job.error is not None
    assert job.error.startswith("UnknownEmailKindError:")


def test_worker_almost_complete_payload_missing_one_required_key_fails_that_job_only(
    mailbox: Path, db_session: Session
) -> None:
    """`test_worker_survives_one_bad_job` only covers a payload missing every render key.
    A payload that is complete except for exactly one key (steward, used by the shared
    footer block) must fail the same way — dead-lettered/backed off, not silently sent with
    a broken footer — while a second, fully-correct job in the same tick still sends."""
    person = make_person(db_session)
    person.email = "person@example.com"
    db_session.commit()
    now = utcnow()
    almost_complete = dict(_PAYLOAD)
    del almost_complete["steward"]
    bad = queue.enqueue(
        db_session,
        person_id=person.id,
        kind="nudge",
        payload=almost_complete,
        due_at=now - timedelta(minutes=2),
    )
    good = queue.enqueue(
        db_session,
        person_id=person.id,
        kind="nudge",
        payload=_PAYLOAD,
        due_at=now - timedelta(minutes=1),
    )
    assert bad is not None and good is not None

    sent, failed = run_email_tick(db_session, now=now)

    assert (sent, failed) == (1, 1)
    db_session.refresh(bad)
    db_session.refresh(good)
    assert bad.status == EmailJobStatus.pending
    assert bad.error is not None
    assert good.status == EmailJobStatus.sent


def test_worker_sends_digest_end_to_end(mailbox: Path, db_session: Session) -> None:
    """The multi-item digest path has only ever been exercised at the render.py unit level
    (test_mail_render.py); this drives it through the real queue + worker + transport path,
    including the None-title item that must still come out as "Untitled"."""
    person = make_person(db_session)
    person.email = "person@example.com"
    db_session.commit()
    payload = {
        "display_name": "Ann",
        "items": [
            {
                "title": "My first car",
                "url": "https://evertold.example.com/read/e-1",
                "journaler": "Mary",
                "written_on": "August 2, 2026",
            },
            {
                "title": None,
                "url": "https://evertold.example.com/read/e-2",
                "journaler": "Sam",
                "written_on": "August 3, 2026",
            },
        ],
        "steward": "Sam",
    }
    job = queue.enqueue(db_session, person_id=person.id, kind="digest", payload=payload)
    assert job is not None

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (1, 0)
    written = json.loads(next(mailbox.glob("*.json")).read_text(encoding="utf-8"))
    assert written["subject"] == "2 new stories from your family"
    assert "Untitled" in written["html"]
    assert "My first car" in written["html"]
    db_session.refresh(job)
    assert job.status == EmailJobStatus.sent


def test_worker_sends_answered_end_to_end(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)
    person.email = "person@example.com"
    db_session.commit()
    payload = {
        "display_name": "Ann",
        "journaler": "Mary",
        "question": "What was your first job?",
        "entry_id": "e-9",
        "steward": "Sam",
    }
    job = queue.enqueue(db_session, person_id=person.id, kind="answered", payload=payload)
    assert job is not None

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (1, 0)
    written = json.loads(next(mailbox.glob("*.json")).read_text(encoding="utf-8"))
    assert written["subject"] == "Mary answered your question"
    assert "/read/e-9" in written["html"]
    db_session.refresh(job)
    assert job.status == EmailJobStatus.sent


def test_worker_omits_list_unsubscribe_when_url_is_empty_string(
    mailbox: Path, db_session: Session
) -> None:
    """Covers unsubscribe_url present-but-empty-string, distinct from both "absent" (already
    covered by test_worker_sends_and_marks_sent) and "present-and-truthy" (already covered by
    test_worker_sets_list_unsubscribe_when_present)."""
    person = make_person(db_session)
    person.email = "person@example.com"
    db_session.commit()
    payload = dict(_PAYLOAD, unsubscribe_url="")
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload=payload)
    assert job is not None

    run_email_tick(db_session)

    written = json.loads(next(mailbox.glob("*.json")).read_text(encoding="utf-8"))
    assert "List-Unsubscribe" not in written["headers"]


def test_worker_suppresses_when_the_toggle_is_off(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)
    person.email = "person@example.com"
    person.notify_nudges = False
    db_session.commit()
    job = queue.enqueue(db_session, person_id=person.id, kind="nudge", payload=_PAYLOAD)
    assert job is not None

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (1, 0)
    assert list(mailbox.glob("*.json")) == []
    db_session.refresh(job)
    assert job.status == EmailJobStatus.sent
    assert job.attempts == 1


def test_worker_still_sends_link_mail_with_every_toggle_off(
    mailbox: Path, db_session: Session
) -> None:
    person = make_person(db_session)
    person.email = "person@example.com"
    person.notify_nudges = False
    person.notify_digest = False
    person.notify_answers = False
    db_session.commit()
    payload = {
        "purpose": "claim",
        "journaler": "Mary",
        "claim_url": "https://evertold.example.com/join#tok-1",
        "steward": "Sam",
    }
    job = queue.enqueue(db_session, person_id=person.id, kind="link", payload=payload)
    assert job is not None

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (1, 0)
    assert len(list(mailbox.glob("*.json"))) == 1
    db_session.refresh(job)
    assert job.status == EmailJobStatus.sent


def test_worker_is_a_no_op_with_mail_disabled(db_session: Session) -> None:
    """No `mailbox` fixture here: mail stays disabled (the suite-wide autouse default), so
    `enqueue()` itself would refuse to queue anything — the job is seeded directly."""
    person = make_person(db_session)
    job = EmailJob(
        person_id=person.id,
        kind="nudge",
        payload=_PAYLOAD,
        due_at=utcnow(),
        status=EmailJobStatus.pending,
        updated_at=utcnow(),
    )
    db_session.add(job)
    db_session.commit()

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (0, 0)
    db_session.refresh(job)
    assert job.status == EmailJobStatus.pending
    assert job.attempts == 0
