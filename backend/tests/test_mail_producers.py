"""`mail/producers.py`: the three places a message enters the queue.

The nudge and answered producers are exercised through their real call sites
(`test_cadence_tick.py`, `test_notifications.py`) — what is tested here is what those call
sites cannot reach: link delivery, which has no caller until phase 6's admin route, and the
dedupe keys that make every producer safe to call twice.

Every test takes the `mailbox` fixture: `enqueue()` is a no-op without a transport, so a
producer test that forgot it would pass by asserting that nothing happened.
"""

import threading
from datetime import timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from factories import make_entry, make_journal, make_person, make_prompt, make_steward
from sqlalchemy.orm import Session, sessionmaker

from evertold import db as db_module
from evertold.auth.links import issue_link
from evertold.auth.tokens import hash_token
from evertold.mail.prefs import ensure_unsubscribe_token
from evertold.mail.producers import (
    enqueue_answered,
    enqueue_digest,
    enqueue_link_delivery,
    enqueue_nudge,
)
from evertold.mail.worker import run_email_tick
from evertold.models import (
    EmailJob,
    EmailJobStatus,
    Journal,
    LinkPurpose,
    Notification,
    Person,
    Prompt,
    PromptState,
    utcnow,
)


def _jobs(session: Session) -> list[EmailJob]:
    session.expire_all()
    return list(session.execute(sa.select(EmailJob).order_by(EmailJob.dedupe_key)).scalars())


def _invitee(session: Session, *, name: str = "Ruth") -> Person:
    person = make_person(session, name=name)
    person.email = f"{name.lower()}@example.com"
    session.commit()
    return person


def test_link_delivery_is_enqueued_with_the_link_id(mailbox: Path, db_session: Session) -> None:
    steward = make_steward(db_session)
    ruth = _invitee(db_session)
    issued = issue_link(
        db_session, person=ruth, purpose=LinkPurpose.invite, created_by=steward, emailable=True
    )

    job = enqueue_link_delivery(
        db_session, person=ruth, issued=issued, journaler_display_name="Mary"
    )

    assert job is not None
    assert job.kind == "link"
    assert job.person_id == ruth.id
    assert job.dedupe_key == f"link:{issued.token.id}"
    assert job.payload["link_token_id"] == issued.token.id
    assert "claim_url" not in job.payload
    assert issued.raw_token not in str(job.payload)
    assert job.payload["purpose"] == "invite"
    assert job.payload["journaler"] == "Mary"


def test_link_delivery_is_enqueued_once_per_link(mailbox: Path, db_session: Session) -> None:
    """A double-clicked "send the link" button must not send two emails."""
    steward = make_steward(db_session)
    ruth = _invitee(db_session)
    issued = issue_link(
        db_session, person=ruth, purpose=LinkPurpose.claim, created_by=steward, emailable=True
    )

    first = enqueue_link_delivery(
        db_session, person=ruth, issued=issued, journaler_display_name="Mary"
    )
    second = enqueue_link_delivery(
        db_session, person=ruth, issued=issued, journaler_display_name="Mary"
    )

    assert first is not None and second is not None
    assert first.id == second.id
    assert len(_jobs(db_session)) == 1


def test_link_delivery_re_send_is_a_new_job(mailbox: Path, db_session: Session) -> None:
    """Re-issuing mints a new `LinkToken` — which is exactly the "the link didn't arrive"
    recovery path — so it must produce a second mail rather than dedupe into silence."""
    steward = make_steward(db_session)
    ruth = _invitee(db_session)
    first_issue = issue_link(
        db_session, person=ruth, purpose=LinkPurpose.claim, created_by=steward, emailable=True
    )
    enqueue_link_delivery(
        db_session, person=ruth, issued=first_issue, journaler_display_name="Mary"
    )

    second_issue = issue_link(
        db_session, person=ruth, purpose=LinkPurpose.claim, created_by=steward, emailable=True
    )
    enqueue_link_delivery(
        db_session, person=ruth, issued=second_issue, journaler_display_name="Mary"
    )

    jobs = _jobs(db_session)
    assert len(jobs) == 2
    assert {job.dedupe_key for job in jobs} == {
        f"link:{first_issue.token.id}",
        f"link:{second_issue.token.id}",
    }


def test_link_delivery_ignores_every_toggle(mailbox: Path, db_session: Session) -> None:
    """Link mail is transactional: it is how a person gets in at all, so no opt-out applies."""
    steward = make_steward(db_session)
    ruth = _invitee(db_session)
    ruth.notify_nudges = False
    ruth.notify_digest = False
    ruth.notify_answers = False
    db_session.commit()
    issued = issue_link(
        db_session, person=ruth, purpose=LinkPurpose.invite, created_by=steward, emailable=True
    )

    job = enqueue_link_delivery(
        db_session, person=ruth, issued=issued, journaler_display_name="Mary"
    )
    assert job is not None

    sent, failed = run_email_tick(db_session)

    assert (sent, failed) == (1, 0)
    assert len(list(mailbox.glob("*.json"))) == 1
    db_session.refresh(job)
    assert job.status == EmailJobStatus.sent


def test_nudge_dedupe_key_is_the_prompt_alone(mailbox: Path, db_session: Session) -> None:
    """A prompt belongs to exactly one journal and therefore to exactly one Journaler, so the
    person id would be redundant in the key — and the UNIQUE index is what makes "one nudge
    per question, ever" a database fact rather than a caller's good intention."""
    journaler = make_person(db_session, name="Mary")
    journaler.email = "mary@example.com"
    db_session.commit()
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, state=PromptState.offered, offered_at=utcnow())

    first = enqueue_nudge(db_session, journal=journal, prompt=prompt)
    second = enqueue_nudge(db_session, journal=journal, prompt=prompt)

    assert first is not None and second is not None
    assert first.dedupe_key == f"nudge:{prompt.id}"
    assert first.id == second.id
    assert len(_jobs(db_session)) == 1


def test_nudge_is_not_enqueued_without_a_journaler_address(
    mailbox: Path, db_session: Session
) -> None:
    """The enqueue-time `may_send` check is an optimisation — it keeps the queue free of rows
    that could only ever be suppressed. (`worker.build_message` still re-checks; see
    `test_mail_worker.py::test_worker_suppresses_when_the_toggle_is_off`.)"""
    journaler = make_person(db_session, name="Mary")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, state=PromptState.offered, offered_at=utcnow())

    assert enqueue_nudge(db_session, journal=journal, prompt=prompt) is None
    assert _jobs(db_session) == []


# --- enqueue_digest ---------------------------------------------------------------------------
#
# `jobs/digest.py::run_digest_tick` pre-filters candidates on `notify_digest` and `email
# is not None` before ever calling this producer, so the sweep never actually exercises
# `enqueue_digest`'s own `may_send` gate or its dedupe path in a state where either does
# anything — both are only reachable by calling the producer directly, the way the other
# three producers already are above and in `test_link_delivery_*`.


def test_digest_dedupe_key_is_person_and_week(mailbox: Path, db_session: Session) -> None:
    ruth = _invitee(db_session)
    since, until = utcnow() - timedelta(days=7), utcnow()

    job = enqueue_digest(db_session, person=ruth, since=since, until=until, week="2026-W32")

    assert job is not None
    assert job.kind == "digest"
    assert job.person_id == ruth.id
    assert job.dedupe_key == f"digest:{ruth.id}:2026-W32"
    assert job.payload == {
        "since": since.isoformat(),
        "until": until.isoformat(),
        "week": "2026-W32",
    }


def test_digest_is_enqueued_once_per_person_per_week(mailbox: Path, db_session: Session) -> None:
    """Two sweeps landing in the same ISO week (e.g. the on-time tick and a late catch-up
    tick) must collapse to one job, the same guarantee `test_nudge_dedupe_key_is_the_prompt_alone`
    proves for nudges."""
    ruth = _invitee(db_session)
    since, until = utcnow() - timedelta(days=7), utcnow()

    first = enqueue_digest(db_session, person=ruth, since=since, until=until, week="2026-W32")
    second = enqueue_digest(db_session, person=ruth, since=since, until=until, week="2026-W32")

    assert first is not None and second is not None
    assert first.id == second.id
    assert len(_jobs(db_session)) == 1


def test_digest_is_a_new_job_for_a_different_week(mailbox: Path, db_session: Session) -> None:
    ruth = _invitee(db_session)
    since, until = utcnow() - timedelta(days=7), utcnow()

    first = enqueue_digest(db_session, person=ruth, since=since, until=until, week="2026-W32")
    second = enqueue_digest(db_session, person=ruth, since=since, until=until, week="2026-W33")

    assert first is not None and second is not None
    assert first.id != second.id
    assert len(_jobs(db_session)) == 2


def test_digest_is_not_enqueued_with_the_toggle_off(mailbox: Path, db_session: Session) -> None:
    """`run_digest_tick`'s own candidate query already filters on `notify_digest`, so this is
    the producer's own gate, exercised directly rather than through a sweep that would never
    reach it in this state."""
    ruth = _invitee(db_session)
    ruth.notify_digest = False
    db_session.commit()

    job = enqueue_digest(
        db_session, person=ruth, since=utcnow() - timedelta(days=7), until=utcnow(), week="2026-W32"
    )

    assert job is None
    assert _jobs(db_session) == []


def test_digest_is_not_enqueued_without_an_address(mailbox: Path, db_session: Session) -> None:
    ruth = make_person(db_session, name="Ruth")  # no email set

    job = enqueue_digest(
        db_session, person=ruth, since=utcnow() - timedelta(days=7), until=utcnow(), week="2026-W32"
    )

    assert job is None
    assert _jobs(db_session) == []


# --- Concurrency and malformed rows --------------------------------------------------------


def test_concurrent_enqueue_nudge_collapses_to_one_job(mailbox: Path, db_session: Session) -> None:
    """Two threads racing to enqueue the same journal's nudge (e.g. a doubled-up scheduler
    tick, or `run_cadence_tick` and an on-demand draw both landing on the same prompt) must
    not each insert a row: `queue.enqueue` catches the UNIQUE-index `IntegrityError` and
    re-selects, so both calls should return the *same* job with no exception surfaced."""
    journaler = make_person(db_session, name="Mary")
    journaler.email = "mary@example.com"
    db_session.commit()
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, state=PromptState.offered, offered_at=utcnow())
    journal_id, prompt_id = journal.id, prompt.id

    session_factory = sessionmaker(bind=db_module.get_engine(), expire_on_commit=False)
    start_barrier = threading.Barrier(2, timeout=5)
    results: list[EmailJob | None] = []
    errors: list[BaseException] = []

    def _run() -> None:
        session = session_factory()
        try:
            journal_row = session.get(Journal, journal_id)
            prompt_row = session.get(Prompt, prompt_id)
            start_barrier.wait()
            results.append(enqueue_nudge(session, journal=journal_row, prompt=prompt_row))
        except BaseException as exc:  # noqa: BLE001 -- surfaced across a thread boundary
            errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=_run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not errors
    assert len(results) == 2
    assert results[0] is not None and results[1] is not None
    assert results[0].id == results[1].id
    assert len(_jobs(db_session)) == 1


def test_enqueue_answered_raises_on_a_notification_missing_prompt_id(
    mailbox: Path, db_session: Session
) -> None:
    """`enqueue_answered` reads `notification.payload["prompt_id"]` unguarded. Every writer in
    this codebase is `record_answer`, which always includes it — but if a future writer, or a
    corrupted row, ever produces a `notification` row without it, this raises `KeyError`
    rather than silently mis-enqueueing. Documents the current fragility (flag, not fix, per
    this codebase's convention for this class of gap)."""
    mary = make_person(db_session, name="Mary")
    ruth = _invitee(db_session)
    journal = make_journal(db_session, mary)
    entry = make_entry(db_session, journal)
    notification = Notification(person_id=ruth.id, kind="answered", payload={"entry_id": entry.id})
    db_session.add(notification)
    db_session.commit()

    with pytest.raises(KeyError):
        enqueue_answered(db_session, entry=entry, notification=notification)


def test_concurrent_ensure_unsubscribe_token_mints_exactly_one(
    mailbox: Path, db_session: Session
) -> None:
    """Two builders in the same tick (e.g. a nudge and a digest job for the same person) can
    both reach `ensure_unsubscribe_token` before either commits. The token is derived
    (`HMAC-SHA256(secret, person.id)`), not minted, so both callers compute identical bytes
    regardless of ordering — prove both callers end up agreeing on the same token, and that
    the one hash actually persisted is the hash of that token."""
    person = make_person(db_session, name="Mary")
    person.email = "mary@example.com"
    db_session.commit()
    person_id = person.id

    session_factory = sessionmaker(bind=db_module.get_engine(), expire_on_commit=False)
    start_barrier = threading.Barrier(2, timeout=5)
    results: list[str] = []
    errors: list[BaseException] = []

    def _run() -> None:
        session = session_factory()
        try:
            person_row = session.get(Person, person_id)
            start_barrier.wait()
            results.append(ensure_unsubscribe_token(session, person_row))
        except BaseException as exc:  # noqa: BLE001 -- surfaced across a thread boundary
            errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=_run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not errors
    assert len(results) == 2
    assert results[0] == results[1]
    db_session.expire_all()
    winner = db_session.get(Person, person_id)
    assert winner is not None
    assert winner.unsubscribe_token_hash == hash_token(results[0])


def test_enqueue_link_delivery_refuses_non_emailable(mailbox: Path, db_session: Session) -> None:
    steward = make_steward(db_session)
    ruth = _invitee(db_session)
    issued = issue_link(db_session, person=ruth, purpose=LinkPurpose.invite, created_by=steward)

    with pytest.raises(ValueError):
        enqueue_link_delivery(db_session, person=ruth, issued=issued, journaler_display_name="Mary")


def test_link_job_payload_has_no_url(mailbox: Path, db_session: Session) -> None:
    steward = make_steward(db_session)
    ruth = _invitee(db_session)
    issued = issue_link(
        db_session, person=ruth, purpose=LinkPurpose.invite, created_by=steward, emailable=True
    )

    job = enqueue_link_delivery(
        db_session, person=ruth, issued=issued, journaler_display_name="Mary"
    )

    assert job is not None
    assert set(job.payload) == {"purpose", "link_token_id", "journaler"}
