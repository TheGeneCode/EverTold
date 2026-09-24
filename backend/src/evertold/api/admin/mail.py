"""Steward view of outbound email: the recent-jobs list, dead-letter retry, queue status."""

import logging
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from evertold.api.schemas import EmailJobOut, EmailStatusOut
from evertold.auth.deps import StewardDep
from evertold.config import get_settings
from evertold.db import get_session
from evertold.mail import queue as mail_queue
from evertold.mail.transport import get_transport
from evertold.models import EmailJob, EmailJobStatus, Person
from evertold.models.base import utcnow

logger = logging.getLogger(__name__)

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]


def _email_job_out(db: Session, job: EmailJob) -> EmailJobOut:
    person = db.get(Person, job.person_id)
    return EmailJobOut(
        id=job.id,
        person_id=job.person_id,
        person_display_name=person.display_name if person is not None else "Someone",
        to=person.email if person is not None else None,
        kind=job.kind,
        status=job.status.value,
        attempts=job.attempts,
        due_at=job.due_at,
        sent_at=job.sent_at,
        error=job.error,
    )


# --- email --------------------------------------------------------------------------


@router.get("/email/jobs")
def list_email_jobs(
    db: DbDep, status_filter: str | None = None, limit: int = 100
) -> list[EmailJobOut]:
    """Recent outbound mail, newest first. `status_filter=dead` is the dead-letter view."""
    if status_filter == "dead":
        jobs = mail_queue.dead_letters(db, limit=limit)
    else:
        jobs = mail_queue.recent(db, limit=limit)
    return [_email_job_out(db, job) for job in jobs]


@router.post("/email/jobs/{job_id}/retry")
def retry_email_job(job_id: str, current: StewardDep, db: DbDep) -> EmailJobOut:
    """Put a dead letter back in the queue with a clean slate. 404 if it is not dead —
    reviving a pending job would only reset its backoff."""
    job = mail_queue.revive(db, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="That job isn't a dead letter.")
    logger.info("Steward %s revived dead email job %s", current.person.id, job_id)
    return _email_job_out(db, job)


@router.get("/email/status")
def email_status(db: DbDep) -> EmailStatusOut:
    """Is email configured at all, and how is the queue doing?"""
    settings = get_settings()
    since = utcnow() - timedelta(days=7)
    pending = db.query(EmailJob).filter(EmailJob.status == EmailJobStatus.pending).count()
    dead = db.query(EmailJob).filter(EmailJob.status == EmailJobStatus.dead).count()
    sent_last_7_days = (
        db.query(EmailJob)
        .filter(EmailJob.status == EmailJobStatus.sent, EmailJob.sent_at >= since)
        .count()
    )
    return EmailStatusOut(
        configured=get_transport(settings) is not None,
        dev_mailbox=settings.dev_mailbox,
        pending=pending,
        dead=dead,
        sent_last_7_days=sent_last_7_days,
    )
