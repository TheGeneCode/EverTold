"""The outbox: enqueue, claim, and settle `email_job` rows.

The queue is deliberately boring — `due_at` doubles as the next-attempt time, so backoff is
just "push `due_at` out" and the worker's due-query never changes shape. Claiming is a
conditional `UPDATE` that bumps `attempts` *before* the send is attempted, the same shape as
`auth/links.py::redeem_link`, so a crash mid-send burns an attempt rather than looping forever
and a second worker sees `rowcount == 0` and backs off.
"""

import logging
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.mail.transport import get_transport
from evertold.models import EmailJob, EmailJobStatus
from evertold.models.base import utcnow

logger = logging.getLogger(__name__)

_MAX_ERROR_LENGTH = 500
_MAX_BACKOFF_MINUTES = 24 * 60


def enqueue(
    session: Session,
    *,
    person_id: str,
    kind: str,
    payload: dict[str, Any],
    dedupe_key: str | None = None,
    due_at: datetime | None = None,
) -> EmailJob | None:
    """Queue a message, or do nothing if there is no transport to eventually send it.

    A family running with no SMTP configured and the dev mailbox off must never accumulate a
    backlog of email it will never send, so a missing transport is a no-op, not an error.
    """
    if get_transport() is None:
        logger.debug("No mail transport configured; enqueue(%s) is a no-op", kind)
        return None

    job = EmailJob(
        person_id=person_id,
        kind=kind,
        payload=payload,
        due_at=due_at or utcnow(),
        dedupe_key=dedupe_key,
        status=EmailJobStatus.pending,
        updated_at=utcnow(),
    )
    session.add(job)
    try:
        session.commit()
    except IntegrityError:
        # Do not inspect the exception message to decide whether it was the dedupe index —
        # re-selecting and returning what is actually there is both simpler and correct
        # under any constraint.
        session.rollback()
        return session.execute(
            sa.select(EmailJob).where(EmailJob.dedupe_key == dedupe_key)
        ).scalar_one()
    return job


def claim(session: Session, job_id: str, *, now: datetime | None = None) -> EmailJob | None:
    """Take exclusive ownership of a pending job, spending an attempt in the process.

    The attempt is spent *before* the send, so a crash mid-send costs one attempt rather than
    looping forever; `rowcount == 0` (somebody else already claimed it, or it is no longer
    pending) is the whole concurrency story — no second check is needed.
    """
    now = now or utcnow()
    result = session.execute(
        sa.update(EmailJob)
        .where(
            EmailJob.id == job_id,
            EmailJob.status == EmailJobStatus.pending,
            EmailJob.sent_at.is_(None),
        )
        .values(attempts=EmailJob.attempts + 1, updated_at=now)
    )
    if result.rowcount != 1:
        session.rollback()
        return None
    session.commit()
    return session.execute(sa.select(EmailJob).where(EmailJob.id == job_id)).scalar_one()


def due_job_ids(session: Session, *, now: datetime, limit: int) -> list[str]:
    """Ids of pending, due jobs, oldest first. Ids, not rows: the row is re-read under
    `claim`, so a stale copy can never be sent."""
    return list(
        session.execute(
            sa.select(EmailJob.id)
            .where(EmailJob.status == EmailJobStatus.pending, EmailJob.due_at <= now)
            .order_by(EmailJob.due_at, EmailJob.id)
            .limit(limit)
        ).scalars()
    )


def mark_sent(session: Session, job: EmailJob, *, now: datetime) -> None:
    job.status = EmailJobStatus.sent
    job.sent_at = now
    job.error = None
    job.updated_at = now
    session.commit()


def mark_failed(session: Session, job: EmailJob, *, error: str, now: datetime) -> None:
    """Back off, or dead-letter once `email_max_attempts` is spent.

    `attempts` is already incremented by `claim`, so the first failure (attempts == 1) waits
    `base * 2**0` = one base interval.
    """
    settings = get_settings()
    job.error = error[:_MAX_ERROR_LENGTH]
    if job.attempts >= settings.email_max_attempts:
        job.status = EmailJobStatus.dead
        logger.warning(
            "Email job %s (%s) for person %s dead-lettered after %d attempts",
            job.id,
            job.kind,
            job.person_id,
            job.attempts,
        )
    else:
        backoff_minutes = min(
            settings.email_backoff_base_minutes * 2 ** (job.attempts - 1), _MAX_BACKOFF_MINUTES
        )
        job.due_at = now + timedelta(minutes=backoff_minutes)
    job.updated_at = now
    session.commit()


def dead_letters(session: Session, *, limit: int = 100) -> Sequence[EmailJob]:
    return (
        session.execute(
            sa.select(EmailJob)
            .where(EmailJob.status == EmailJobStatus.dead)
            .order_by(EmailJob.updated_at.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )


def recent(session: Session, *, limit: int = 100) -> Sequence[EmailJob]:
    return (
        session.execute(sa.select(EmailJob).order_by(EmailJob.updated_at.desc()).limit(limit))
        .scalars()
        .all()
    )


def revive(session: Session, job_id: str, *, now: datetime | None = None) -> EmailJob | None:
    """Flip a dead job back to pending, or return `None` if it is not dead."""
    now = now or utcnow()
    job = session.execute(sa.select(EmailJob).where(EmailJob.id == job_id)).scalar_one_or_none()
    if job is None or job.status != EmailJobStatus.dead:
        return None
    job.status = EmailJobStatus.pending
    job.attempts = 0
    job.due_at = now
    job.error = None
    job.updated_at = now
    session.commit()
    return job
