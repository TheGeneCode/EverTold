"""The digest sweep: one idempotent tick that queues each person's weekly digest.

The event-driven counterpart is `jobs/cadence.py`: same shape (own session, per-item `try`,
never lets an exception escape), different clock — cadence checks each journal's own calendar,
this checks one instance-wide moment.
"""

import logging
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.mail.digest import assemble, week_key, window_for
from evertold.mail.producers import enqueue_digest
from evertold.models import Grant, Person, utcnow

logger = logging.getLogger(__name__)


def run_digest_tick(session: Session, *, now: datetime | None = None) -> int:
    """One sweep. Returns how many digests were newly queued.

    Safe to run every hour, twice in a row, or six hours late after a restart: the ISO-week
    `dedupe_key` makes a repeat a lookup, and the clock check is "local time has passed this
    week's moment", not "local time is exactly that hour". A NAS asleep at 8am on Sunday still
    sends its digest at 11am rather than skipping the week — which is the failure an exact-hour
    match produces and nobody notices for a month.
    """
    now = now or utcnow()
    if now.tzinfo is None or now.tzinfo.utcoffset(now) is None:
        raise ValueError("run_digest_tick requires an aware now")

    settings = get_settings()
    now_local = now.astimezone(ZoneInfo(settings.instance_timezone))
    since_local, until_local = window_for(
        now_local, weekday=settings.digest_weekday, hour=settings.digest_hour
    )
    if now_local < until_local:
        # This week's moment has not arrived yet.
        return 0

    # Keyed off the deadline moment, not `now_local`: a Monday catch-up tick's own ISO week has
    # already rolled over (weeks start Monday), so keying off `now_local` would give a late
    # Sunday-week send a fresh key and double-send it. `until_local` is always this week's
    # Sunday, so every tick that catches the same week's moment agrees on one key.
    key = week_key(until_local)
    since_utc = since_local.astimezone(UTC)
    until_utc = until_local.astimezone(UTC)

    # Also skips a person with no `Grant` rows — they can read nobody's journal, so `assemble`
    # would return empty anyway and this query saves the work. And skips a removed person:
    # `mail/prefs.py::may_send` would refuse the send regardless, but removal keeps their grants
    # (that is what makes Restore an undo), so without this clause every weekly sweep would
    # assemble a digest for them and enqueue a job that only dies at the worker.
    candidates = list(
        session.execute(
            sa.select(Person)
            .where(
                Person.email.is_not(None),
                Person.notify_digest.is_(True),
                Person.removed_at.is_(None),
            )
            .where(sa.exists().where(Grant.person_id == Person.id))
        ).scalars()
    )

    queued = 0
    for person in candidates:
        try:
            items = assemble(session, person.id, since=since_utc, until=until_utc)
            if not items:
                # The never-empty rule.
                continue
            job = enqueue_digest(session, person=person, since=since_utc, until=until_utc, week=key)
            if job is not None:
                queued += 1
        except Exception:
            # One person's failure must not starve the sweep — exactly as `run_cadence_tick`
            # protects one journal from another.
            session.rollback()
            logger.exception("Digest tick failed for person %s; continuing", person.id)

    logger.info("Digest sweep queued %d digest(s) for %s", queued, key)
    return queued
