"""Is a Transcriber around? The one definition of "recordings wait and nobody is coming".

"Transcription is on" only means the Steward's switch is on and the host has a token. The worker
is a separate opt-in, so a recording can sit `pending` with nothing to pick it up. This module
remembers when a worker last called and says when that has become a problem.

It only *reports*. A waiting recording stays `pending`, never `failed`: a desktop `--once` run
days later is a supported setup and must still find it.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.app_settings import read_setting, write_setting
from evertold.features import transcription_enabled, transcription_switched_at
from evertold.models import Attachment, Entry, TranscriptStatus
from evertold.models.base import utcnow

logger = logging.getLogger(__name__)

_LAST_CONTACT_KEY = "transcriber_last_contact_at"
_WARNED_KEY = "transcriber_missing_warned"

#: How long without a call before the Transcriber counts as missing. Long on purpose: the worker
#: may run on a home PC that is off at night and used at a different hour each day, and that is
#: a healthy setup. A day and a half covers it.
MISSING_AFTER = timedelta(hours=36)

#: How long a worker gets to call after the Steward turns transcription on. Its calls are refused
#: uncounted while the switch is off, so the last contact is old by then, and it polls only every
#: five minutes (`loop.py::_OFF_IDLE_MULTIPLIER`).
SWITCH_ON_GRACE = timedelta(minutes=15)

#: An idle worker polls every 30 s; storing each call would be a database write (and a
#: Litestream frame) twice a minute, forever, for a value that is judged in hours.
CONTACT_WRITE_INTERVAL = timedelta(minutes=5)


@dataclass(frozen=True)
class TranscriberPresence:
    last_contact_at: datetime | None  # None: no worker has ever called
    waiting: int  # recordings nobody is working on right now
    missing: bool


def is_missing(
    *,
    waiting: int,
    live_lease: bool,
    last_contact_at: datetime | None,
    switched_at: datetime | None,
    now: datetime,
) -> bool:
    """True when recordings wait and no worker has called recently, or ever.

    A live lease counts as contact: a worker makes no calls while it transcribes. Nothing
    waiting is never a problem, however long the silence.
    """
    if waiting == 0 or live_lease:
        return False
    if switched_at is not None and timedelta(0) <= now - switched_at < SWITCH_ON_GRACE:
        return False
    return last_contact_at is None or now - last_contact_at > MISSING_AFTER


def _last_contact(session: Session) -> datetime | None:
    value = read_setting(session, _LAST_CONTACT_KEY)
    return None if value is None else datetime.fromisoformat(value)


def record_contact(session: Session) -> None:
    """Remember that an authenticated worker called just now. Commits when it writes."""
    now = utcnow()
    last = _last_contact(session)
    # The lower bound matters: a time in the future (the clock was set back) must be replaced,
    # not trusted until the clock catches up with it.
    if last is not None and timedelta(0) <= now - last < CONTACT_WRITE_INTERVAL:
        return
    write_setting(session, _LAST_CONTACT_KEY, now.isoformat())
    session.commit()


def get_presence(session: Session) -> TranscriberPresence:
    """The current state. `missing` is always False while transcription is off: the recordings
    are then parked by choice, and a worker's calls are refused before they are counted."""
    now = utcnow()
    # `expires_at > now` is NULL for a row that was never leased; `coalesce` makes that false.
    leased = sa.func.coalesce(Attachment.transcript_lease_expires_at > now, sa.false())
    waiting, live_leases = session.execute(
        sa.select(
            sa.func.count().filter(sa.not_(leased)),
            sa.func.count().filter(leased),
        )
        .select_from(Attachment)
        .join(Entry, Entry.id == Attachment.entry_id)
        .where(
            Attachment.transcript_status == TranscriptStatus.pending,
            Attachment.deleted_at.is_(None),
            Entry.deleted_at.is_(None),
        )
    ).one()
    last_contact_at = _last_contact(session)
    return TranscriberPresence(
        last_contact_at=last_contact_at,
        waiting=waiting,
        missing=transcription_enabled(session)
        and is_missing(
            waiting=waiting,
            live_lease=live_leases > 0,
            last_contact_at=last_contact_at,
            switched_at=transcription_switched_at(session),
            now=now,
        ),
    )


def warn_if_missing(session: Session) -> None:
    """Log one warning when the Transcriber goes missing, and one line when that ends.

    Whether it was already said is stored, not held in memory, so an app that restarts every
    night does not repeat it every night.
    """
    presence = get_presence(session)
    warned = read_setting(session, _WARNED_KEY) == "1"
    if presence.missing == warned:
        return
    write_setting(session, _WARNED_KEY, "1" if presence.missing else "0")
    session.commit()
    if presence.missing:
        logger.warning(
            "%d recording(s) are waiting to be written down but no transcription worker is "
            "running (last contact: %s). They are safe and will wait. "
            "See docs/ops/TRANSCRIPTION.md.",
            presence.waiting,
            presence.last_contact_at.isoformat() if presence.last_contact_at else "never",
        )
    else:
        logger.info("Recordings are no longer waiting for a missing transcription worker")
