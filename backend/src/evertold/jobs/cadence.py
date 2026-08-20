"""The cadence tick: one idempotent sweep that surfaces a due question per journal.

The effect side of the phase-3 split. `prompts/cadence.py` is the pure *decision* — is a fresh
question due? — with no clock or database; this is the *effect* — draw one and persist it. The
APScheduler job in the lifespan calls `run_cadence_tick` on every interval, and tests call it
directly with an injected `now`, which is why the whole thing takes a `Session` and a clock
rather than reaching for either itself.
"""

import logging
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.mail.producers import enqueue_nudge
from evertold.models import Cadence, Journal, Prompt, utcnow
from evertold.prompts import service
from evertold.prompts.cadence import offer_due

logger = logging.getLogger(__name__)


def _last_offered_at(session: Session, journal_id: str) -> datetime | None:
    """The most recent `offered_at` across the journal's prompts, or None if never offered.

    This is the cadence clock's reference time. Because an on-demand draw stamps `offered_at`
    too, pulling a question by hand correctly pushes the next automatic offer a full cadence
    period out rather than double-offering the same day.
    """
    return session.execute(
        sa.select(sa.func.max(Prompt.offered_at)).where(Prompt.journal_id == journal_id)
    ).scalar_one_or_none()


def run_cadence_tick(session: Session, *, now: datetime | None = None) -> int:
    """One sweep across every journal. Returns the number newly offered a question.

    For each journal whose cadence is not `off`:

    1. wake any snoozes whose time has come, so a woken question can be offered this tick;
    2. **keep** an existing unanswered offered question rather than piling a second on top —
       this is the rule that makes a 15-minute tick safe to run repeatedly;
    3. otherwise, if the journal's local calendar says a fresh question is due, offer one.

    A newly offered question also queues that journal's nudge email (phase 11). It is an
    enqueue, never a send: the email worker's own tick delivers it.

    Each journal is independent and its service calls commit on their own: a failure on one is
    rolled back, logged, and the sweep carries on, so a single bad journal cannot starve the
    rest. Idempotent — a second tick the same local day finds the question it just offered at
    step 2 and does nothing, and the nudge stays idempotent too because its `dedupe_key` is per
    prompt: a repeated tick never reaches the enqueue, and would be a no-op if it did.

    Step 2's check and step 3's offer happen under `service._journal_offer_lock`: a bare
    check-then-act would leave a gap where a concurrent tick, or a request thread handling an
    on-demand draw for the same journal, could both see "nothing offered yet" and both offer —
    the lock closes that race in-process (the only kind possible; Evertold is a single app
    container).
    """
    now = now or utcnow()
    offered_count = 0
    journals = list(
        session.execute(
            sa.select(Journal).where(
                Journal.cadence != Cadence.off,
                # `remove_person` already forces `cadence = off` when it retires a journal, so
                # this is belt-and-braces — but a tick that offered a question at a journal
                # whose writer was removed would queue a prompt nobody can answer and, with an
                # address still on file, mail about it.
                Journal.retired_at.is_(None),
            )
        ).scalars()
    )
    for journal in journals:
        try:
            service.wake_due_snoozes(session, journal_id=journal.id)
            with service._journal_offer_lock(journal.id):
                if service.current_offered(session, journal.id) is not None:
                    continue
                if offer_due(
                    journal.cadence,
                    journal.cadence_n,
                    journal.timezone,
                    _last_offered_at(session, journal.id),
                    now,
                ):
                    offered = service.offer_next(session, journal.id)
                    if offered is not None:
                        offered_count += 1
                        logger.info(
                            "Cadence offered prompt %s for journal %s", offered.id, journal.id
                        )
                        # Enqueue only — the send happens on the email worker's own tick. It
                        # sits INSIDE this journal's try/except deliberately, so a queue
                        # failure is caught, logged, and the sweep carries on for everyone
                        # else, exactly as an offer failure is.
                        #
                        # `offer_next` has already committed by this point, so a failure here
                        # loses the *nudge*, never the question: the elder still has something
                        # to answer on their screen, and the missing email is the lesser loss.
                        # Retrying is deliberately not attempted — the next tick finds the
                        # question already offered and never reaches this line again.
                        enqueue_nudge(session, journal=journal, prompt=offered)
        except Exception:
            # One journal's failure must not abort the sweep — roll its partial work back and
            # move on. Broad on purpose: whatever went wrong, the other journals still deserve
            # their question.
            session.rollback()
            logger.exception("Cadence tick failed for journal %s; continuing", journal.id)
    logger.info("Cadence tick complete: %d journal(s) newly offered", offered_count)
    return offered_count
