"""Flag-gated development fixture: a Steward with a usable device session.

Exists only so API work can be exercised before MVP phase 3 ships real claim/invite
links and session creation. Guarded by `EVERTOLD_DEV_SEED`, which defaults to off.
"""

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold.auth.tokens import hash_token
from evertold.config import get_settings
from evertold.models import DeviceSession, Person

logger = logging.getLogger(__name__)

DEV_STEWARD_NAME = "Dev Steward"
DEV_SESSION_LABEL = "dev fixture"


def ensure_dev_fixture(session: Session) -> None:
    """Idempotently create the dev Steward and device session.

    Keyed on the session's `token_hash`, so repeated boots reuse the existing rows
    rather than piling up duplicate Stewards.
    """
    settings = get_settings()
    token_hash = hash_token(settings.dev_session_token)

    existing = session.execute(
        select(DeviceSession).where(DeviceSession.token_hash == token_hash)
    ).scalar_one_or_none()
    if existing is not None:
        logger.info("Dev fixture already present (person_id=%s)", existing.person_id)
        return

    steward = Person(display_name=DEV_STEWARD_NAME, is_steward=True)
    session.add(steward)
    session.flush()
    session.add(DeviceSession(person_id=steward.id, token_hash=token_hash, label=DEV_SESSION_LABEL))
    session.commit()
    logger.warning(
        "EVERTOLD_DEV_SEED is on — created dev Steward %s with a live device session",
        steward.id,
    )
