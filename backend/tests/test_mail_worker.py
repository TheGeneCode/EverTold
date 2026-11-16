"""`mail/worker.py::run_email_tick`: one sweep of the outbox.

Phase 4 moved composition out of the job payload and into `mail/context.py`, so these tests
build **real rows** (a journal with an offered question, a viewer with a readable answer) and
queue them through `mail/producers.py` rather than hand-writing a rendered payload. A payload
that carries prose can no longer be sent at all, which is the point: the words are decided when
the message goes out, not when it was queued.
"""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from factories import (
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_link_payload,
    make_person,
    make_prompt,
)
from sqlalchemy.orm import Session

from evertold.auth.links import issue_link
from evertold.config import get_settings
from evertold.mail import queue, worker
from evertold.mail.prefs import derive_unsubscribe_token
from evertold.mail.producers import (
    enqueue_answered,
    enqueue_digest,
    enqueue_link_delivery,
    enqueue_nudge,
)
from evertold.mail.transport import TransportError
from evertold.mail.worker import run_email_tick
from evertold.models import (
    EmailJob,
    EmailJobStatus,
    Entry,
    LinkPurpose,
    Person,
    Prompt,
    PromptState,
    utcnow,
)
from evertold.notifications import service as notifications_service

# A Tuesday, so the nudge subject has a weekday worth asserting on.
_OFFERED_AT = datetime.fromisoformat("2026-08-04T09:00:00+00:00")
_QUESTION = "What was your first job?"


def _nudge(
    session: Session,
    *,
    name: str = "Mary",
    email: str | None = "mary@example.com",
    timezone: str = "UTC",
    offered_at: datetime = _OFFERED_AT,
) -> tuple[Person, Prompt, EmailJob]:
    """A journaler with a live offered question, and that question's nudge already queued."""
    journaler = make_person(session, name=name)
    journaler.email = email
    session.commit()
    journal = make_journal(session, journaler)
    journal.timezone = timezone
    session.commit()
    prompt = make_prompt(
        session,
        journal,
        state=PromptState.offered,
        offered_at=offered_at,
        template_text=_QUESTION,
    )
    job = enqueue_nudge(session, journal=journal, prompt=prompt)
    assert job is not None
    return journaler, prompt, job


def _digest(session: Session) -> tuple[Person, list[Entry], EmailJob]:
    """Ruth holds a grant on Mary's journal; two published entries are ready for her digest."""
    mary = make_person(session, name="Mary")
    ruth = make_person(session, name="Ruth")
    ruth.email = "ruth@example.com"
    session.commit()
    journal = make_journal(session, mary, title="Mary's journal")
    make_audience(session, journal, [ruth], name="family", default=True)
    make_grant(session, journal, ruth)
    entries = [
        make_entry(session, journal, title="First story"),
        make_entry(session, journal, title="Second story"),
    ]
    since = utcnow() - timedelta(days=7)
    until = utcnow() + timedelta(days=1)
    job = enqueue_digest(session, person=ruth, since=since, until=until, week="2026-W32")
    assert job is not None
    return ruth, entries, job


def _answered(session: Session) -> tuple[Person, Entry, EmailJob]:
    """Ruth asked Mary a question; Mary's published answer is in Ruth's standing audience."""
    mary = make_person(session, name="Mary")
    ruth = make_person(session, name="Ruth")
    ruth.email = "ruth@example.com"
    session.commit()
    journal = make_journal(session, mary, title="Mary's journal")
    make_audience(session, journal, [ruth], name="family", default=True)
    make_grant(session, journal, ruth)
    prompt = make_prompt(session, journal, author_person_id=ruth.id, template_text=_QUESTION)
    entry = make_entry(session, journal, title="My first job")
    entry.answered_prompt_id = prompt.id
    session.commit()

    notification = notifications_service.record_answer(session, entry)
    assert notification is not None
    # `record_answer` already queued this; the producer dedupes, so this hands back that row.
    job = enqueue_answered(session, entry=entry, notification=notification)
    assert job is not None
    return ruth, entry, job


def _written(mailbox: Path) -> dict:
    return json.loads(next(mailbox.glob("*.json")).read_text(encoding="utf-8"))


def test_worker_sends_and_marks_sent(mailbox: Path, db_session: Session) -> None:
    _, _, job = _nudge(db_session)

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (1, 0)
    files = list(mailbox.glob("*.json"))
    assert len(files) == 1
    written = json.loads(files[0].read_text(encoding="utf-8"))
    assert written["to"] == "mary@example.com"
    db_session.refresh(job)
    assert job.status == EmailJobStatus.sent
    assert job.sent_at is not None


def test_worker_sends_each_job_once(mailbox: Path, db_session: Session) -> None:
    _, _, job = _nudge(db_session)

    for _ in range(3):
        run_email_tick(db_session)

    assert len(list(mailbox.glob("*.json"))) == 1
    db_session.refresh(job)
    assert job.attempts == 1


def test_worker_suppresses_a_job_with_no_address(mailbox: Path, db_session: Session) -> None:
    """The address is cleared *after* the job was queued — the classic reason a queued
    message must be dropped rather than dead-lettered."""
    person, _, job = _nudge(db_session)
    person.email = None
    db_session.commit()

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (1, 0)
    assert list(mailbox.glob("*.json")) == []
    db_session.refresh(job)
    assert job.status == EmailJobStatus.sent


def test_worker_retries_a_transport_error(
    mailbox: Path, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, job = _nudge(db_session)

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
    """A malformed payload (no `prompt_id` for the context builder to follow) must fail that
    job alone; a well-formed job in the same tick still sends."""
    person, _, good = _nudge(db_session)
    now = utcnow()
    bad = queue.enqueue(
        db_session,
        person_id=person.id,
        kind="nudge",
        payload={"journal_id": "j-1"},
        dedupe_key="nudge:malformed",
        due_at=now - timedelta(minutes=2),
    )
    good.due_at = now - timedelta(minutes=1)
    db_session.commit()
    assert bad is not None

    sent, failed = run_email_tick(db_session, now=now)

    assert (sent, failed) == (1, 1)
    db_session.refresh(bad)
    db_session.refresh(good)
    assert bad.status == EmailJobStatus.pending
    assert bad.error is not None
    assert good.status == EmailJobStatus.sent


def test_worker_survives_an_answered_job_with_no_entry_id(
    mailbox: Path, db_session: Session
) -> None:
    """The answered counterpart of `test_worker_survives_one_bad_job`: `_answered_context`
    reads `job.payload["entry_id"]` unguarded (unlike `prompt_id`, which uses `.get`), so a
    malformed payload missing it must fail that job alone — not crash the whole tick, and not
    be silently treated as a suppression (`sent`)."""
    person = make_person(db_session, name="Ruth")
    person.email = "ruth@example.com"
    db_session.commit()
    bad = queue.enqueue(
        db_session,
        person_id=person.id,
        kind="answered",
        payload={"prompt_id": "p-1"},
        dedupe_key="answered:malformed",
    )
    assert bad is not None

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (0, 1)
    db_session.refresh(bad)
    assert bad.status == EmailJobStatus.pending
    assert bad.error is not None
    assert "entry_id" in bad.error


def test_worker_suppresses_a_job_whose_prompt_is_gone(mailbox: Path, db_session: Session) -> None:
    """The other half of `test_worker_survives_one_bad_job`: a payload that is *well* formed
    but points at a row that has since vanished is a suppression, not a failure — the job is
    marked sent and nothing is written."""
    _, prompt, job = _nudge(db_session)
    db_session.delete(prompt)
    db_session.commit()

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (1, 0)
    assert list(mailbox.glob("*.json")) == []
    db_session.refresh(job)
    assert job.status == EmailJobStatus.sent
    assert job.error is None


def test_worker_honours_the_batch_size(
    mailbox: Path, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_EMAIL_BATCH_SIZE", "2")
    get_settings.cache_clear()
    journaler = make_person(db_session, name="Mary")
    journaler.email = "mary@example.com"
    db_session.commit()
    journal = make_journal(db_session, journaler)
    for _ in range(5):
        prompt = make_prompt(db_session, journal, state=PromptState.offered, offered_at=_OFFERED_AT)
        assert enqueue_nudge(db_session, journal=journal, prompt=prompt) is not None

    run_email_tick(db_session)

    assert len(list(mailbox.glob("*.json"))) == 2


def test_worker_isolates_an_unexpected_exception_shape(
    mailbox: Path, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`test_worker_retries_a_transport_error` only covers `TransportError` specifically,
    and `test_worker_survives_one_bad_job` only covers a malformed payload. A generic,
    un-anticipated exception (e.g. a bug in a real transport, not a `TransportError`) must
    still be caught by the per-job isolation and back the job off — not propagate and kill
    the whole tick."""
    _, _, job = _nudge(db_session)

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
    """The subject, the weekday and the question all come from the rows the job points at —
    nothing in the payload but ids."""
    _, prompt, job = _nudge(db_session)

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (1, 0)
    written = _written(mailbox)
    assert written["subject"] == "Mary, your Tuesday question is ready"
    assert _QUESTION in written["html"]
    assert f"/write?prompt={prompt.id}" in written["html"]
    assert written["html"] and written["text"]
    assert written["html"] != written["text"]


def test_worker_sets_list_unsubscribe_for_a_nudge(mailbox: Path, db_session: Session) -> None:
    person, _, _ = _nudge(db_session)

    run_email_tick(db_session)

    db_session.refresh(person)
    assert person.unsubscribe_token_hash is not None
    base = get_settings().public_base_url.rstrip("/")
    written = _written(mailbox)
    assert (
        written["headers"]["List-Unsubscribe"]
        == f"<{base}/unsubscribe?kind=nudge#{derive_unsubscribe_token(person.id)}>"
    )


def test_worker_omits_list_unsubscribe_for_link_mail(mailbox: Path, db_session: Session) -> None:
    person = make_person(db_session)
    person.email = "person@example.com"
    db_session.commit()
    job = queue.enqueue(
        db_session, person_id=person.id, kind="link", payload=make_link_payload(db_session, person)
    )
    assert job is not None

    run_email_tick(db_session)

    written = _written(mailbox)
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
    satisfy. Pin down that the failure is specifically `UnknownEmailKindError` — the class
    worker.py is documented to treat as a normal per-job dead-letter rather than a
    batch-ending failure. Since phase 4 it is raised by `build_context`'s dispatch, which
    runs before `render`."""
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


def test_digest_email_lists_each_entry_link(mailbox: Path, db_session: Session) -> None:
    ruth, entries, job = _digest(db_session)

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (1, 0)
    written = _written(mailbox)
    assert written["to"] == ruth.email
    assert written["subject"] == "2 new stories from your family"
    for entry in entries:
        assert f"/read/{entry.id}" in written["html"]
    db_session.refresh(job)
    assert job.status == EmailJobStatus.sent


def test_worker_sends_answered_end_to_end(mailbox: Path, db_session: Session) -> None:
    ruth, entry, job = _answered(db_session)

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (1, 0)
    written = _written(mailbox)
    assert written["to"] == ruth.email
    assert written["subject"] == "Mary answered your question"
    assert f"/read/{entry.id}" in written["html"]
    db_session.refresh(job)
    assert job.status == EmailJobStatus.sent


def test_worker_suppresses_when_the_toggle_is_off(mailbox: Path, db_session: Session) -> None:
    """The toggle is flipped *after* the job was queued, which is exactly why the enqueue-time
    `may_send` check in `producers.py` cannot be the only one."""
    person, _, job = _nudge(db_session)
    person.notify_nudges = False
    db_session.commit()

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
    job = queue.enqueue(
        db_session, person_id=person.id, kind="link", payload=make_link_payload(db_session, person)
    )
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
        payload={"prompt_id": "p-1"},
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


def test_worker_sends_working_link_and_suppresses_dead_one(
    mailbox: Path, db_session: Session
) -> None:
    """A link job carries only the link's id: a live link mails its re-derived URL, a link
    re-issued before the tick (so the old one is burned) is marked sent without any mail."""
    steward = make_person(db_session, name="Sam", steward=True)
    live = make_person(db_session, name="Ruth")
    live.email = "ruth@example.com"
    stale = make_person(db_session, name="Ned")
    stale.email = "ned@example.com"
    db_session.commit()
    live_issued = issue_link(
        db_session, person=live, purpose=LinkPurpose.claim, created_by=steward, emailable=True
    )
    stale_issued = issue_link(
        db_session, person=stale, purpose=LinkPurpose.claim, created_by=steward, emailable=True
    )
    live_job = enqueue_link_delivery(
        db_session, person=live, issued=live_issued, journaler_display_name="Mary"
    )
    stale_job = enqueue_link_delivery(
        db_session, person=stale, issued=stale_issued, journaler_display_name="Mary"
    )
    issue_link(db_session, person=stale, purpose=LinkPurpose.claim, created_by=steward)

    run_email_tick(db_session)

    messages = [json.loads(p.read_text(encoding="utf-8")) for p in mailbox.glob("*.json")]
    assert [m["to"] for m in messages] == ["ruth@example.com"]
    assert live_issued.url in messages[0]["text"]
    db_session.refresh(live_job)
    db_session.refresh(stale_job)
    assert live_job.status is EmailJobStatus.sent
    assert stale_job.status is EmailJobStatus.sent
