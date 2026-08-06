"""Self-service email preferences.

The address itself is still edited through `PATCH /api/auth/me`, which already exists and
already backs the claim page's optional email capture — do not add a second write path for it.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from evertold.api.schemas import NotificationPrefsOut, NotificationPrefsPatch
from evertold.auth.deps import CurrentPersonDep
from evertold.db import get_session
from evertold.mail.prefs import TOGGLE_BY_KIND, all_preferences

logger = logging.getLogger(__name__)

DbDep = Annotated[Session, Depends(get_session)]

router = APIRouter(prefix="/me", tags=["me"])


def _prefs_out(current: CurrentPersonDep) -> NotificationPrefsOut:
    return NotificationPrefsOut(email=current.person.email, **all_preferences(current.person))


@router.get("/notifications")
def get_notification_prefs(current: CurrentPersonDep) -> NotificationPrefsOut:
    return _prefs_out(current)


@router.patch("/notifications")
def patch_notification_prefs(
    payload: NotificationPrefsPatch, current: CurrentPersonDep, db: DbDep
) -> NotificationPrefsOut:
    """Only sent keys change (`model_fields_set`), matching `PATCH /api/auth/me`."""
    changed = False
    for kind, column in TOGGLE_BY_KIND.items():
        if kind in payload.model_fields_set:
            setattr(current.person, column, getattr(payload, kind))
            changed = True
    if changed:
        db.commit()
        logger.info("Updated notification preferences for person %s", current.person.id)
    return _prefs_out(current)
