"""The cadence tick job (`jobs/cadence.py`): the effect side that persists a due question.

Runs against a migrated `db_session` whose reservoir is empty (the boot loader only runs for
the app fixture), so each test that expects a draw builds its own reservoir row. The tick is
called directly here — the scheduler thread is disabled suite-wide (see conftest).

Since phase 11 the tick also has an email side effect: a newly offered question queues that
journal's nudge. The nudge tests take the `mailbox` fixture, because `enqueue()` is a no-op
without a transport and they would otherwise pass by asserting nothing happened.
"""

import threading
from pathlib import Path

import pytest
import sqlalchemy as sa
from factories import make_journal, make_person, make_prompt, make_reservoir_prompt
from sqlalchemy.orm import Session, sessionmaker

from evertold import db as db_module
from evertold.jobs import cadence as cadence_job
from evertold.jobs.cadence import run_cadence_tick
from evertold.models import Cadence, EmailJob, Person, Prompt, PromptState, utcnow
from evertold.prompts import service


def _daily_journal(session: Session, *, name: str = "Rosa", email: str | None = None):
    journaler = make_person(session, name=name)
    if email is not None:
        journaler.email = email
        session.commit()
    journal = make_journal(session, journaler)
    journal.cadence = Cadence.daily
    session.commit()
    return journal


def _nudges(session: Session) -> list[EmailJob]:
    session.expire_all()
    return list(
        session.execute(sa.select(EmailJob).where(EmailJob.kind == "nudge")).scalars()
    )


def test_tick_keeps_unanswered(db_session: Session) -> None:
    journal = _daily_journal(db_session)
    make_reservoir_prompt(db_session)
    # A live, unanswered offered question is already sitting in front of the elder.
    make_prompt(db_session, journal, state=PromptState.offered, offered_at=utcnow())

    assert run_cadence_tick(db_session) == 0
    # Still exactly one offered question — no second one piled on top.
    assert service.current_offered(db_session, journal.id) is not None


def test_tick_offers_when_due_and_empty(db_session: Session) -> None:
    journal = _daily_journal(db_session)
    make_reservoir_prompt(db_session)

    assert run_cadence_tick(db_session) == 1
    offered = service.current_offered(db_session, journal.id)
    assert offered is not None

    # Idempotent: a second immediate tick keeps that same question and offers nothing new.
    assert run_cadence_tick(db_session) == 0
    still = service.current_offered(db_session, journal.id)
    assert still is not None and still.id == offered.id


def test_nudge_is_enqueued_when_a_question_is_offered(
    mailbox: Path, db_session: Session
) -> None:
    journal = _daily_journal(db_session, email="rosa@example.com")
    make_reservoir_prompt(db_session)

    assert run_cadence_tick(db_session) == 1

    offered = service.current_offered(db_session, journal.id)
    assert offered is not None
    jobs = _nudges(db_session)
    assert len(jobs) == 1
    assert jobs[0].dedupe_key == f"nudge:{offered.id}"
    assert jobs[0].person_id == journal.journaler_person_id
    assert jobs[0].payload == {"prompt_id": offered.id, "journal_id": journal.id}


def test_nudge_is_not_enqueued_twice_for_one_question(
    mailbox: Path, db_session: Session
) -> None:
    """The tick is idempotent and so is the nudge: a second sweep finds the same offered
    question at step 2 and never reaches the enqueue — and the per-prompt `dedupe_key` would
    make it a no-op if it did."""
    _daily_journal(db_session, email="rosa@example.com")
    make_reservoir_prompt(db_session)

    run_cadence_tick(db_session)
    run_cadence_tick(db_session)

    assert len(_nudges(db_session)) == 1


def test_nudge_is_skipped_without_an_address(mailbox: Path, db_session: Session) -> None:
    """A family with no addresses at all still gets its questions — email is optional, and
    the question is the point."""
    journal = _daily_journal(db_session)
    make_reservoir_prompt(db_session)

    assert run_cadence_tick(db_session) == 1

    assert service.current_offered(db_session, journal.id) is not None
    assert _nudges(db_session) == []


def test_nudge_is_skipped_when_the_toggle_is_off(mailbox: Path, db_session: Session) -> None:
    journal = _daily_journal(db_session, email="rosa@example.com")
    journaler = db_session.get(Person, journal.journaler_person_id)
    assert journaler is not None
    journaler.notify_nudges = False
    db_session.commit()
    make_reservoir_prompt(db_session)

    assert run_cadence_tick(db_session) == 1

    assert service.current_offered(db_session, journal.id) is not None
    assert _nudges(db_session) == []


def test_nudge_failure_does_not_abort_the_sweep(
    mailbox: Path, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A queue failure is one journal's failure: it is caught, logged, and the sweep carries
    on, so a broken mailer never costs a different family its question.

    `offer_next` has already committed by the time the nudge is queued, so the failure costs
    the *nudge* and not the question — the elder whose mail blew up still has something to
    answer on their screen, which is the tradeoff worth having.
    """
    first = _daily_journal(db_session, name="Rosa", email="rosa@example.com")
    second = _daily_journal(db_session, name="Mara", email="mara@example.com")
    make_reservoir_prompt(db_session, id="res-a", text="A?")
    make_reservoir_prompt(db_session, id="res-b", text="B?")

    calls: list[str] = []
    real_enqueue_nudge = cadence_job.enqueue_nudge

    def _explode_for_the_first(session: Session, *, journal, prompt):
        calls.append(journal.id)
        if journal.id == first.id:
            raise RuntimeError("the outbox is on fire")
        return real_enqueue_nudge(session, journal=journal, prompt=prompt)

    monkeypatch.setattr(cadence_job, "enqueue_nudge", _explode_for_the_first)

    offered_count = run_cadence_tick(db_session)

    assert calls == [first.id, second.id]
    # The tick returned rather than raising, and both journals kept the question that was
    # committed before the mailer was ever asked.
    assert offered_count == 2
    assert service.current_offered(db_session, first.id) is not None
    assert service.current_offered(db_session, second.id) is not None
    # Only the second journal's nudge survived; the first is simply lost, not retried.
    assert [job.person_id for job in _nudges(db_session)] == [second.journaler_person_id]


def test_cadence_tick_works_with_mail_disabled(db_session: Session) -> None:
    """No `mailbox` fixture: mail is disabled suite-wide, so `enqueue` refuses to queue and
    the tick must go on regardless."""
    journal = _daily_journal(db_session, email="rosa@example.com")
    make_reservoir_prompt(db_session)

    assert run_cadence_tick(db_session) == 1

    assert service.current_offered(db_session, journal.id) is not None
    assert _nudges(db_session) == []


def test_tick_skips_off_cadence(db_session: Session) -> None:
    # A journal left at the default `off` cadence is never swept, even with a reservoir ready.
    journaler = make_person(db_session, name="Mara")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(db_session)

    assert run_cadence_tick(db_session) == 0
    assert service.current_offered(db_session, journal.id) is None


def test_tick_isolates_bad_timezone_journal(db_session: Session) -> None:
    """A journal with an invalid timezone must not abort the sweep for the rest.

    `Journal.timezone` is a plain string column with no DB-level CHECK (only
    `CadenceUpdate` validates it at write time), so a corrupted or pre-validation row is
    reachable. `last_offered_at` must be set: `offer_due` short-circuits "never offered"
    before it ever calls `ZoneInfo`, so a never-offered journal cannot exercise this path.
    """
    broken = _daily_journal(db_session, name="Broken")
    broken.timezone = "Not/AZone"
    db_session.commit()
    make_prompt(db_session, broken, state=PromptState.answered, offered_at=utcnow())

    good = _daily_journal(db_session, name="Good")
    make_reservoir_prompt(db_session)

    assert run_cadence_tick(db_session) == 1
    assert service.current_offered(db_session, good.id) is not None
    assert service.current_offered(db_session, broken.id) is None


def test_concurrent_ticks_do_not_double_offer(db_session: Session) -> None:
    """Two ticks racing on the same journal must not both offer a question.

    `run_cadence_tick` reads `current_offered`, then writes -- a bare check-then-act would let
    two ticks (or a tick racing a manual on-demand draw, which shares the same pattern via
    `service.ensure_offered`) running on separate threads/sessions each pass the "nothing
    offered yet" check before either commits, landing two live offered prompts on one journal.
    `service._journal_offer_lock` serializes that gap per journal, so this asserts the outcome
    rather than pinning the interleaving: whichever thread's tick runs first should see the
    only live question, and the other should find it already there and offer nothing.
    """
    journal = _daily_journal(db_session)
    make_reservoir_prompt(db_session)

    session_factory = sessionmaker(bind=db_module.get_engine(), expire_on_commit=False)
    start_barrier = threading.Barrier(2, timeout=5)

    results: list[int] = []
    errors: list[BaseException] = []

    def _run() -> None:
        session = session_factory()
        try:
            start_barrier.wait()
            results.append(run_cadence_tick(session))
        except BaseException as exc:  # noqa: BLE001 -- surfaced via `errors`, not swallowed
            errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=_run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not errors
    # Exactly one of the two ticks did the offering; the lock made the other's
    # current_offered check see it and skip.
    assert sorted(results) == [0, 1]

    db_session.expire_all()
    offered = list(
        db_session.execute(
            sa.select(Prompt).where(
                Prompt.journal_id == journal.id, Prompt.state == PromptState.offered
            )
        ).scalars()
    )
    assert len(offered) == 1
    assert offered[0].reservoir_prompt_id == "res-test-0001"
    assert offered[0].reservoir_prompt_id == "res-test-0001"
