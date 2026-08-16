"""Turning email off without signing in.

The only unauthenticated write in the app. Three things hold it safe:

* the token is 32 random bytes, stored in plaintext (see `models/people.py::Person` for why
  that departure from every other token in this app is deliberate), and resolved by exact
  match — guessing is not a strategy;
* every failure is the same failure, so the route is no oracle for which tokens exist;
* it can only ever flip a toggle to *off*. There is no state it can reach that a person could
  not reach themselves, and nothing it can read.
"""

import logging
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from evertold.auth.ratelimit import RateLimit, client_bucket, limiter
from evertold.config import get_settings
from evertold.db import get_session
from evertold.mail.prefs import (
    TOGGLE_BY_KIND,
    UnknownUnsubscribeTokenError,
    person_by_unsubscribe_token,
    set_preference,
)

logger = logging.getLogger(__name__)

DbDep = Annotated[Session, Depends(get_session)]

_TOO_MANY_ATTEMPTS = "Too many attempts. Please wait a few minutes and try again."

router = APIRouter(tags=["unsubscribe"])


class UnsubscribeIn(BaseModel):
    token: str
    # Which toggle to flip. "all" turns off every kind at once — the honest reading of somebody
    # clicking "stop emailing me".
    kind: Literal["nudge", "digest", "answered", "asked", "all"]


class UnsubscribeOut(BaseModel):
    # Deliberately says nothing about who this was. The page shows warm confirmation copy and
    # nothing identifying: an email may be forwarded, and a stranger clicking the link must not
    # learn whose address it was.
    ok: bool


@router.post("/unsubscribe")
def unsubscribe(payload: UnsubscribeIn, request: Request, db: DbDep) -> UnsubscribeOut:
    limit = RateLimit(
        max_attempts=get_settings().unsubscribe_attempts_per_hour, window=timedelta(hours=1)
    )
    if not limiter.check(client_bucket(request, "unsubscribe"), limit):
        logger.warning("Rate-limited an unsubscribe attempt")
        raise HTTPException(status_code=429, detail=_TOO_MANY_ATTEMPTS)

    try:
        person = person_by_unsubscribe_token(db, payload.token)
    except UnknownUnsubscribeTokenError:
        # 200, not 404: a 404 tells a prober the token is wrong, and there is nothing useful
        # to do with a failure anyway — the page's copy is the same either way.
        return UnsubscribeOut(ok=True)

    if payload.kind == "all":
        for kind in TOGGLE_BY_KIND:
            set_preference(db, person, kind, False)
    else:
        set_preference(db, person, payload.kind, False)
    logger.info("Unsubscribed person %s from %s", person.id, payload.kind)
    return UnsubscribeOut(ok=True)
