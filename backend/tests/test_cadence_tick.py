"""The cadence tick job (`jobs/cadence.py`): the effect side that persists a due question.

Runs against a migrated `db_session` whose reservoir is empty (the boot loader only runs for
the app fixture), so each test that expects a draw builds its own reservoir row. The tick is
called directly here — the scheduler thread is disabled suite-wide (see conftest).
"""

import threading

import sqlalchemy as sa
from factories import make_journal, make_person, make_prompt, make_reservoir_prompt
from sqlalchemy.orm import Session, sessionmaker

from evertold import db as db_module
from evertold.jobs.cadence import run_cadence_tick
from evertold.models import Cadence, Prompt, PromptState, utcnow
from evertold.prompts import service


def _daily_journal(session: Session, *, name: str = "Rosa"):
    journaler = make_person(session, name=name)
    journal = make_journal(session, journaler)
    journal.cadence = Cadence.daily
    session.commit()
    return journal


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
