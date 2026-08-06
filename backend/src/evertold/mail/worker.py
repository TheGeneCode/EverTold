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
from evertold.mail.transport import OutgoingMessage, get_transport
from evertold.models import EmailJob, Person
from evertold.models.base import utcnow

logger = logging.getLogger(__name__)


def build_message(session: Session, job: EmailJob) -> OutgoingMessage | None:
    """Build the outgoing message for a job, or `None` if it is no longer sendable.

    Stub for this phase: reads `subject`/`text`/`html` straight out of `job.payload` and the
    recipient's address off `Person`. Phase 2 replaces the body with
    `mail.render.render(job.kind, job.payload)`, and phase 3 adds the preference check — this
    seam is kept explicit so those phases have one place to edit.
    """
    person = session.get(Person, job.person_id)
    if person is None or not person.email:
        return None
    payload = job.payload
    return OutgoingMessage(
        to=person.email,
        subject=payload["subject"],
        text=payload["text"],
        html=payload["html"],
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
