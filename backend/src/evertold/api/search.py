"""Search: the one read endpoint every signed-in person calls with the same meaning.

Its own module rather than a route bolted onto `viewer.py` or `entries.py`. Both of those
have a uniform guard — Viewer-facing and grant-guarded, Journaler-facing and
journaler-guarded — and search has neither: a Journaler searching their own journal and a
Viewer searching what they were shown run the identical query, differing only in what
`visible_entry_filter` lets through. Sitting it in a module whose every other route carries a
different guard is how a guard eventually gets copied from the wrong neighbour.
"""

import logging
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from evertold.api.schemas import SearchOut
from evertold.auth.deps import CurrentPersonDep
from evertold.auth.ratelimit import RateLimit, limiter, session_bucket
from evertold.config import get_settings
from evertold.db import get_session
from evertold.search import service

logger = logging.getLogger(__name__)

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]

#: Longer than any query a person types. A cap here rather than in the service so an
#: oversized body is rejected at the boundary, before it becomes 12 LIKE patterns.
MAX_QUERY_LEN = 200

_TOO_MANY_ATTEMPTS = "Too many attempts. Please wait a moment and try again."


@router.get("/search")
def search(
    request: Request,
    current: CurrentPersonDep,
    db: DbDep,
    q: Annotated[str, Query(max_length=MAX_QUERY_LEN)] = "",
) -> SearchOut:
    """Everything the caller may read that matches `q`, grouped by journal.

    No `journal_id` parameter, and that is the feature: "every entry I'm allowed to see"
    crosses journals, which is what makes a Viewer holding two grants able to search their
    whole family at once. Narrowing to one journal is a filter, and filters are out of scope.

    An empty or punctuation-only `q` returns empty groups, not every entry. There is no
    "browse everything" mode hiding behind the search box.
    """
    limit = RateLimit(
        max_attempts=get_settings().search_attempts_per_minute, window=timedelta(minutes=1)
    )
    bucket = session_bucket(request, "search", session_id=current.session.id)
    if not limiter.check(bucket, limit):
        logger.warning("Rate-limited a search call")
        raise HTTPException(status_code=429, detail=_TOO_MANY_ATTEMPTS)
    return SearchOut.from_results(service.search(db, current.person.id, q))
