"""Session-cookie authentication: cookie -> device session -> person.

Lookup only. Session creation, sliding renewal, and `last_seen_at` touching belong to
MVP phase 3; adding them here would put write traffic on every authenticated request.
"""

import logging
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold.auth.tokens import hash_token
from evertold.config import get_settings
from evertold.db import get_session
from evertold.models import DeviceSession, Person

logger = logging.getLogger(__name__)

# One message for every failure mode. Distinguishing "no cookie" from "unknown token" from
# "revoked" would tell an attacker which of those they hit; the client cannot act on the
# difference anyway.
_NOT_SIGNED_IN = "Not signed in"


@dataclass(frozen=True)
class CurrentPerson:
    """The authenticated person plus the device session that identified them."""

    person: Person
    session: DeviceSession

    @property
    def is_steward(self) -> bool:
        return self.person.is_steward


def get_current_person(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
) -> CurrentPerson:
    """Resolve the session cookie to a person, or raise a uniform 401."""
    raw = request.cookies.get(get_settings().session_cookie_name)
    if not raw:
        logger.info("Rejected request with no session cookie")
        raise HTTPException(status_code=401, detail=_NOT_SIGNED_IN)

    device_session = db.execute(
        select(DeviceSession).where(
            DeviceSession.token_hash == hash_token(raw),
            DeviceSession.revoked_at.is_(None),
        )
    ).scalar_one_or_none()
    if device_session is None:
        logger.info("Rejected request with an unknown or revoked session cookie")
        raise HTTPException(status_code=401, detail=_NOT_SIGNED_IN)

    person = db.get(Person, device_session.person_id)
    if person is None:
        # The FK makes this unreachable short of manual surgery, but a dangling session
        # must not authenticate anyone.
        logger.error("Device session %s references a missing person", device_session.id)
        raise HTTPException(status_code=401, detail=_NOT_SIGNED_IN)

    return CurrentPerson(person=person, session=device_session)


CurrentPersonDep = Annotated[CurrentPerson, Depends(get_current_person)]
