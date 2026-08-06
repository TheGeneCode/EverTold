"""One sweep of the outbox: claim due jobs, build a message, hand it to the transport.

The scheduler calls `run_email_tick` on an interval; tests call it directly with an injected
`now`, exactly like `jobs/cadence.py::run_cadence_tick`. One bad recipient must not starve the
batch, so a per-job failure is caught, logged, and the loop continues.
"""

import logging
from datetime import datetime

from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.mail import queue
from evertold.mail.context import build_context
from evertold.mail.prefs import may_send
from evertold.mail.render import render
from evertold.mail.transport import OutgoingMessage, get_transport
from evertold.models import EmailJob, Person
from evertold.models.base import utcnow

logger = logging.getLogger(__name__)


def build_message(session: Session, job: EmailJob) -> OutgoingMessage | None:
    """Turn a queued job into a message — or into `None`, which means "don't send this".

    `None` is a *correct outcome*, not a failure: the address may have been cleared, the person
    may have gone, the toggle may be off, or the thing the job is about may no longer be
    something this person may be told. The worker marks such a job sent and moves on rather
    than dead-lettering it. This is the same rule that holds `notifications/service.py`
    together — the row records that something happened; whether it may still be delivered is
    re-decided here, now.

    The words come from `mail/context.py`, which re-reads every row the job points at. The
    payload carries ids, never prose, so an entry made private between enqueue and send is
    suppressed by the same `visible_entry_filter` every other read path uses.
    """
    person = session.get(Person, job.person_id)
    if person is None or not person.email:
        return None
    if not may_send(person, job.kind):
        # The *authoritative* toggle check. Producers call `may_send` too, but only to avoid
        # writing rows that will be suppressed anyway — a toggle can flip between enqueue and
        # send, so neither check makes the other redundant.
        logger.info(
            "Suppressing %s job %s: not permitted for person %s", job.kind, job.id, person.id
        )
        return None
    context = build_context(session, job, person)
    if context is None:
        # The thing this job was about is no longer something this person may be told. Not a
        # failure — `run_email_tick` marks it sent and moves on.
        logger.info("Suppressing %s job %s: no longer deliverable", job.kind, job.id)
        return None
    rendered = render(job.kind, context)
    headers: dict[str, str] = {}
    unsubscribe = context.get("unsubscribe_url")
    if unsubscribe:
        # Advertised to the client's own "unsubscribe" affordance. The RFC 8058 one-click
        # POST variant is deliberately not offered (strategy index, Deferred).
        headers["List-Unsubscribe"] = f"<{unsubscribe}>"
    return OutgoingMessage(
        to=person.email,
        subject=rendered.subject,
        text=rendered.text,
        html=rendered.html,
        headers=headers,
    )


def run_email_tick(session: Session, *, now: datetime | None = None) -> tuple[int, int]:
    """One sweep of the outbox. Returns (sent, failed)."""
    now = now or utcnow()
    settings = get_settings()
    transport = get_transport(settings)
    if transport is None:
        return (0, 0)

    sent = 0
    failed = 0
    for job_id in queue.due_job_ids(session, now=now, limit=settings.email_batch_size):
        job = queue.claim(session, job_id, now=now)
        if job is None:
            continue
        try:
            message = build_message(session, job)
            if message is None:
                # Suppression is a correct outcome (address cleared, entry no longer
                # visible), not a failure — the job must not dead-letter for it.
                queue.mark_sent(session, job, now=now)
                logger.info("Suppressed email job %s (%s): not sendable", job.id, job.kind)
            else:
                transport.send(message)
                queue.mark_sent(session, job, now=now)
            sent += 1
        except Exception as exc:
            session.rollback()
            job = session.get(EmailJob, job_id)
            queue.mark_failed(session, job, error=f"{type(exc).__name__}: {exc}", now=now)
            logger.exception("Email job %s failed", job_id)
            failed += 1
    return (sent, failed)
