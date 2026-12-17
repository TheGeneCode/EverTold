"""Session-cookie authentication: cookie -> device session -> person.

Also owns sliding renewal. A session is live while `last_seen_at + window > now`, and
`last_seen_at` is rewritten only once it is older than the touch interval — so renewal
costs about one write per device per interval rather than one per authenticated request.
The refreshed `Set-Cookie` rides along with that same touch; the token itself never
changes for the life of the session.
"""

import logging
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from evertold.auth.sessions import is_expired, set_session_cookie, should_touch, touch_session
from evertold.auth.tokens import hash_token
from evertold.config import get_settings
from evertold.db import get_session
from evertold.models import DeviceSession, Person

logger = logging.getLogger(__name__)

# One message for every failure mode. Distinguishing "no cookie" from "unknown token" from
# "revoked" from "expired" would tell an attacker which of those they hit; the client
# cannot act on the difference anyway.
_NOT_SIGNED_IN = "Not signed in"

_NOT_THE_STEWARD = "Only the family's helper can do that."


@dataclass(frozen=True)
class CurrentPerson:
    """The authenticated person plus the device session that identified them."""

    person: Person
    session: DeviceSession

    @property
    def is_steward(self) -> bool:
        return self.person.is_steward


def is_recognised_browser(request: Request, db: Session) -> bool:
    """Whether this browser has ever held a session here, live or not.

    Gates what a stranger may learn from public routes. Revoked and expired rows count on
    purpose: `/needs-link` is reached by exactly those browsers, and it is where the help
    number matters most. Two cookies are checked because logout clears only the session
    cookie; the device cookie survives it (BACKLOG item 8).
    """
    settings = get_settings()
    session_raw = request.cookies.get(settings.session_cookie_name)
    device_raw = request.cookies.get(settings.device_cookie_name)
    clauses = [
        *([DeviceSession.token_hash == hash_token(session_raw)] if session_raw else []),
        *([DeviceSession.device_key_hash == hash_token(device_raw)] if device_raw else []),
    ]
    if not clauses:
        return False
    return db.execute(select(DeviceSession.id).where(or_(*clauses)).limit(1)).first() is not None


def resolve_current_person(request: Request, db: Session) -> CurrentPerson | None:
    """Look the session cookie up without deciding what a miss means.

    `GET /api/auth/status` must answer 200 for a signed-out visitor, so it needs the
    lookup without the 401. Every rejection is logged here and rendered identically by
    `get_current_person`. The two anonymous cases — no cookie at all, and a cookie
    matching no live session — log at `debug`, not `info`: every signed-out SPA boot hits
    the first one, and an auth log that writes a line for each anonymous visit is an auth
    log nobody reads. The three that survive at `info`/`error` each describe a *specific*
    session that was refused, which is worth an operator's attention.
    """
    raw = request.cookies.get(get_settings().session_cookie_name)
    if not raw:
        logger.debug("Rejected request with no session cookie")
        return None

    device_session = db.execute(
        select(DeviceSession).where(
            DeviceSession.token_hash == hash_token(raw),
            DeviceSession.revoked_at.is_(None),
        )
    ).scalar_one_or_none()
    if device_session is None:
        logger.debug("Rejected request with an unknown or revoked session cookie")
        return None

    person = db.get(Person, device_session.person_id)
    if person is None:
        # The FK makes this unreachable short of manual surgery, but a dangling session
        # must not authenticate anyone.
        logger.error("Device session %s references a missing person", device_session.id)
        return None

    if person.removed_at is not None:
        # The chokepoint for `people/service.py::remove_person`. Removal revokes every session
        # too, so this is belt-and-braces — but it is the check that makes removal a *boundary*
        # rather than a list filter: any session that survives a race, a restore of an old
        # database, or a future code path that forgets to revoke, stops here.
        logger.info("Rejected a session for removed person %s", person.id)
        return None

    if is_expired(device_session, is_steward=person.is_steward):
        logger.info("Rejected an expired session %s", device_session.id)
        return None

    return CurrentPerson(person=person, session=device_session)


def get_current_person(
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_session)],
) -> CurrentPerson:
    """Resolve the session cookie to a person, or raise a uniform 401."""
    current = resolve_current_person(request, db)
    if current is None:
        raise HTTPException(status_code=401, detail=_NOT_SIGNED_IN)

    device_session = current.session
    if should_touch(device_session):
        touch_session(db, device_session)
        # No new token is minted: the cookie is refreshed so its Max-Age slides forward
        # with the row.
        raw = request.cookies[get_settings().session_cookie_name]
        set_session_cookie(response, raw, is_steward=current.is_steward)

    return current


CurrentPersonDep = Annotated[CurrentPerson, Depends(get_current_person)]


def get_current_steward(current: CurrentPersonDep) -> CurrentPerson:
    """Steward-only routes.

    A non-Steward gets 403, not 404: being signed in is already established, so there is
    nothing to hide by pretending the route does not exist.
    """
    if not current.is_steward:
        raise HTTPException(status_code=403, detail=_NOT_THE_STEWARD)
    return current


StewardDep = Annotated[CurrentPerson, Depends(get_current_steward)]
