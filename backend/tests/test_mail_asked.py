"""The `asked` email: "Ruth has a question for you" — enqueue-time gating and send-time
suppression, mirroring `test_notifications_asked.py`'s in-app coverage on the email side.

Every producer test takes the `mailbox` fixture: `enqueue()` is a no-op without a transport,
so a test that forgot it would pass by asserting that nothing happened. `test_notifications_
asked.py` already covers `record_question` itself and the `_asked_views` read-time branch;
what's new here is `enqueue_asked` and `_asked_context`, the email-only halves of that path.
"""

import threading
from pathlib import Path

import sqlalchemy as sa
from factories import make_grant, make_journal, make_person, make_prompt
from sqlalchemy.orm import Session, sessionmaker

from evertold import db as db_module
from evertold.mail.context import _ASKED_WAITING_STATES, build_context
from evertold.mail.prefs import all_preferences, derive_unsubscribe_token
from evertold.mail.producers import enqueue_asked, enqueue_nudge
from evertold.models import EmailJob, GrantRole, Journal, Person, Prompt, PromptState, utcnow
from evertold.notifications import service as notifications_service
from evertold.prompts import service as prompts_service


def _jobs(session: Session) -> list[EmailJob]:
    session.expire_all()
    return list(session.execute(sa.select(EmailJob).order_by(EmailJob.dedupe_key)).scalars())


def _family(session: Session) -> tuple[Person, Person, Journal]:
    """Mary writes a journal; Ruth is a Viewer who may ask her questions."""
    mary = make_person(session, name="Mary")
    mary.email = "mary@example.com"
    session.commit()
    ruth = make_person(session, name="Ruth")
    journal = make_journal(session, mary, title="Mary's journal")
    make_grant(session, journal, ruth, role=GrantRole.viewer)
    return mary, ruth, journal


def _job(person: Person, payload: dict) -> EmailJob:
    """An unpersisted job row. `build_context` only reads `kind` and `payload`, so a test
    never has to go through the queue (and therefore never needs a transport)."""
    return EmailJob(person_id=person.id, kind="asked", payload=payload, due_at=utcnow())


def _asked_context(session: Session, person: Person, prompt: Prompt, journal: Journal):
    return build_context(
        session, _job(person, {"prompt_id": prompt.id, "journal_id": journal.id}), person
    )


# --- enqueue_asked ------------------------------------------------------------------------


def test_asking_queues_one_email(mailbox: Path, db_session: Session) -> None:
    mary, ruth, journal = _family(db_session)

    prompt = prompts_service.compose_question(
        db_session, ruth.id, journal.id, text="What was your first job?"
    )

    jobs = _jobs(db_session)
    assert len(jobs) == 1
    assert jobs[0].kind == "asked"
    assert jobs[0].person_id == mary.id
    assert jobs[0].dedupe_key == f"asked:{prompt.id}"


def test_asking_twice_queues_one_email(mailbox: Path, db_session: Session) -> None:
    """Two `record_question` calls on the same prompt (e.g. a retried request) must not
    double-send — the same dedupe rule `enqueue_nudge`'s tests already prove for nudges."""
    mary, ruth, journal = _family(db_session)
    prompt = make_prompt(db_session, journal, author_person_id=ruth.id)

    notifications_service.record_question(db_session, prompt)
    notifications_service.record_question(db_session, prompt)

    assert len(_jobs(db_session)) == 1


def test_asked_and_nudge_coexist_for_one_prompt(mailbox: Path, db_session: Session) -> None:
    """A family question that the cadence later offers produces two distinct jobs — prefixed
    `asked:`/`nudge:` rather than sharing one key, so neither suppresses the other."""
    mary, ruth, journal = _family(db_session)
    prompt = make_prompt(db_session, journal, author_person_id=ruth.id, state=PromptState.pile)
    notifications_service.record_question(db_session, prompt)

    prompt.state = PromptState.offered
    prompt.offered_at = utcnow()
    db_session.commit()
    enqueue_nudge(db_session, journal=journal, prompt=prompt)

    jobs = _jobs(db_session)
    assert {job.dedupe_key for job in jobs} == {f"asked:{prompt.id}", f"nudge:{prompt.id}"}


def test_enqueue_asked_when_the_journaler_person_row_is_gone(
    mailbox: Path, db_session: Session
) -> None:
    """`enqueue_asked` does `session.get(Person, journal.journaler_person_id)` and guards a
    `None` result. A `Person` cannot normally vanish out from under a `Journal` (real FK, no
    hard deletes), so bypass the constraint for one delete to reach that branch -- the same
    pattern `test_admin_email_api.py` uses for a dangling `Grant.journal_id`."""
    mary, ruth, journal = _family(db_session)
    prompt = make_prompt(db_session, journal, author_person_id=ruth.id)

    db_session.execute(sa.text("PRAGMA foreign_keys=OFF"))
    db_session.query(Person).filter(Person.id == mary.id).delete()
    db_session.commit()
    db_session.execute(sa.text("PRAGMA foreign_keys=ON"))
    db_session.commit()

    assert enqueue_asked(db_session, prompt=prompt, journal=journal) is None
    assert _jobs(db_session) == []


def test_concurrent_enqueue_asked_collapses_to_one_job(mailbox: Path, db_session: Session) -> None:
    """Two threads racing to enqueue the same prompt's `asked` mail (e.g. a doubled-up
    request handler, or a retried sync push landing on `record_question` twice) must not each
    insert a row -- mirrors `test_mail_producers.py::
    test_concurrent_enqueue_nudge_collapses_to_one_job` for this producer."""
    mary, ruth, journal = _family(db_session)
    prompt = make_prompt(db_session, journal, author_person_id=ruth.id)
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
            results.append(enqueue_asked(session, prompt=prompt_row, journal=journal_row))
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


def test_no_email_without_an_address(mailbox: Path, db_session: Session) -> None:
    mary = make_person(db_session, name="Mary")  # no email set
    ruth = make_person(db_session, name="Ruth")
    journal = make_journal(db_session, mary, title="Mary's journal")
    make_grant(db_session, journal, ruth, role=GrantRole.viewer)
    prompt = make_prompt(db_session, journal, author_person_id=ruth.id)

    notification = notifications_service.record_question(db_session, prompt)

    assert notification is not None  # the in-app row is still written
    assert _jobs(db_session) == []


def test_no_email_when_the_toggle_is_off(mailbox: Path, db_session: Session) -> None:
    mary, ruth, journal = _family(db_session)
    mary.notify_asked = False
    db_session.commit()
    prompt = make_prompt(db_session, journal, author_person_id=ruth.id)

    notifications_service.record_question(db_session, prompt)

    assert _jobs(db_session) == []


def test_toggle_defaults_true(db_session: Session) -> None:
    person = make_person(db_session)

    assert person.notify_asked is True
    assert all_preferences(person) == {
        "nudge": True,
        "digest": True,
        "answered": True,
        "asked": True,
    }


# --- _asked_context -------------------------------------------------------------------------


def test_context_suppresses_an_answered_question(db_session: Session) -> None:
    mary, ruth, journal = _family(db_session)
    prompt = make_prompt(db_session, journal, author_person_id=ruth.id)
    prompt.state = PromptState.answered
    db_session.commit()

    assert _asked_context(db_session, mary, prompt, journal) is None


def test_context_suppresses_a_skipped_question(db_session: Session) -> None:
    mary, ruth, journal = _family(db_session)
    prompt = make_prompt(db_session, journal, author_person_id=ruth.id)
    prompt.state = PromptState.skipped
    db_session.commit()

    assert _asked_context(db_session, mary, prompt, journal) is None


def test_context_suppresses_a_retired_question(db_session: Session) -> None:
    mary, ruth, journal = _family(db_session)
    prompt = make_prompt(db_session, journal, author_person_id=ruth.id)
    prompt.deleted_at = utcnow()
    db_session.commit()

    assert _asked_context(db_session, mary, prompt, journal) is None


def test_context_suppresses_a_soft_deleted_question_even_while_still_offered(
    db_session: Session,
) -> None:
    """The guard order in `_asked_context` checks `deleted_at` before `state`: a prompt that
    is simultaneously soft-deleted AND sitting in a waiting state (here `offered`, explicitly
    -- not relying on the factory's `pile` default the way `test_context_suppresses_a_retired_
    question` incidentally does) must still be suppressed. If the checks were ever reordered
    or OR'd instead of both applied, `state in _ASKED_WAITING_STATES` alone would let this
    one through."""
    mary, ruth, journal = _family(db_session)
    prompt = make_prompt(db_session, journal, author_person_id=ruth.id, state=PromptState.offered)
    prompt.deleted_at = utcnow()
    db_session.commit()

    assert _asked_context(db_session, mary, prompt, journal) is None


def test_asked_waiting_states_match_between_context_and_notifications(db_session: Session) -> None:
    """`mail/context.py::_ASKED_WAITING_STATES` is a deliberate duplicate of
    `notifications/service.py::_WAITING_STATES` -- kept local rather than imported to avoid a
    circular import between the two packages (see the comment above `_ASKED_WAITING_STATES`).
    Nothing else enforces the two tuples stay in sync: if a future change adds a new waiting
    `PromptState` to one but not the other, an in-app notification and its matching email
    would silently disagree about whether a question is still live. This test is the only
    thing that would catch that drift; it does not, by itself, prevent it."""
    assert _ASKED_WAITING_STATES == notifications_service._WAITING_STATES


def test_context_survives_a_snooze(db_session: Session) -> None:
    """The elder pushed it back, they did not dismiss it — same rule `list_for`'s
    `_asked_views` branch applies at read time."""
    mary, ruth, journal = _family(db_session)
    prompt = make_prompt(db_session, journal, author_person_id=ruth.id)
    prompt.state = PromptState.snoozed
    db_session.commit()

    context = _asked_context(db_session, mary, prompt, journal)

    assert context is not None
    assert context["asker"] == "Ruth"
    assert context["question"] == prompt.rendered_text


def test_context_suppresses_for_a_non_journaler_recipient(db_session: Session) -> None:
    """This mail is only ever for the journal's own writer — a job addressed to the asker
    themselves (a crafted or buggy payload) must not be delivered."""
    mary, ruth, journal = _family(db_session)
    prompt = make_prompt(db_session, journal, author_person_id=ruth.id)

    assert _asked_context(db_session, ruth, prompt, journal) is None


def test_context_suppresses_an_unattributed_question(db_session: Session) -> None:
    """A prompt with no author is a reservoir draw; nothing to attribute and nobody waiting
    on an answer — `record_question` never enqueues one, but the builder guards it too."""
    mary, _, journal = _family(db_session)
    prompt = make_prompt(db_session, journal, author_person_id=None)

    assert _asked_context(db_session, mary, prompt, journal) is None


def test_context_carries_an_unsubscribe_url(db_session: Session) -> None:
    mary, ruth, journal = _family(db_session)
    prompt = make_prompt(db_session, journal, author_person_id=ruth.id)

    context = _asked_context(db_session, mary, prompt, journal)

    assert context is not None
    db_session.refresh(mary)
    assert context["unsubscribe_url"].endswith(f"#{derive_unsubscribe_token(mary.id)}")
    assert "kind=asked" in context["unsubscribe_url"]
