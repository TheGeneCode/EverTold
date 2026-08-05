"""Export: the archive endpoint every signed-in person calls with the same meaning.

Its own module for the reason `search.py` documents — this route carries no uniform guard.
A Journaler exporting their own journal, a Steward exporting someone else's and a Viewer
exporting what they were shown all run the identical code, differing only in what
`visible_entry_filter` lets into the zip.
"""

import logging
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from evertold.auth.deps import CurrentPersonDep
from evertold.db import get_session
from evertold.export import ExportScope, ScopeKind, build_export
from evertold.journals.service import NotFoundError
from evertold.models import Entry

logger = logging.getLogger(__name__)

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]

#: A selection is a person ticking memories on one screen, not a scripted bulk pull. The cap
#: keeps a hand-built query string from becoming a 10k-term SQL `IN`.
MAX_SELECTED_ENTRIES = 500

#: Matches the column's own limit; a longer value could never match a stored era anyway.
MAX_ERA_LABEL_LEN = 200


@router.get("/journals/{journal_id}/export")
def export_journal(
    journal_id: str,
    current: CurrentPersonDep,
    db: DbDep,
    entry_id: Annotated[list[str] | None, Query()] = None,
    occurred_from: Annotated[date | None, Query()] = None,
    occurred_to: Annotated[date | None, Query()] = None,
    era_label: Annotated[str | None, Query(max_length=MAX_ERA_LABEL_LEN)] = None,
) -> FileResponse:
    """A zip of everything in this journal the caller may read, optionally narrowed.

    There is no `scope=` parameter: the shape of the request already says which kind it is —
    any filter present makes it a selection, none makes it the whole journal. A `scope`
    string that disagreed with the filters would be a third thing to validate and a fourth
    way to be wrong.
    """
    entry_ids = tuple(entry_id or ())
    if len(entry_ids) > MAX_SELECTED_ENTRIES:
        raise HTTPException(400, "That's more memories than we can put in one file at once.")
    if occurred_from is not None and occurred_to is not None and occurred_from > occurred_to:
        raise HTTPException(400, "Those dates are the wrong way round.")

    narrowed = bool(entry_ids) or not (
        occurred_from is None and occurred_to is None and era_label is None
    )
    scope = ExportScope(
        kind=ScopeKind.selection if narrowed else ScopeKind.journal,
        journal_id=journal_id,
        entry_ids=entry_ids,
        occurred_from=occurred_from,
        occurred_to=occurred_to,
        era_label=era_label,
    )
    return _archive_response(db, current.person.id, scope)


@router.get("/entries/{entry_id}/export")
def export_entry(entry_id: str, current: CurrentPersonDep, db: DbDep) -> FileResponse:
    """A zip of one memory, in the same archive format as the whole journal.

    The row is read only far enough to learn its `journal_id`; `build_export` re-checks the
    entry through `visible_entry_filter` and answers "we couldn't find that memory" if the
    caller may not read it. Reading `journal_id` off an unreadable entry reveals nothing —
    the caller had to know the entry id to ask in the first place.
    """
    entry = db.get(Entry, entry_id)
    if entry is None:
        raise NotFoundError("We couldn't find that memory.")

    scope = ExportScope(kind=ScopeKind.entry, journal_id=entry.journal_id, entry_ids=(entry.id,))
    return _archive_response(db, current.person.id, scope)


def _archive_response(db: Session, person_id: str, scope: ExportScope) -> FileResponse:
    """Stream a freshly built archive, then delete it.

    `FileResponse` sends the file in chunks rather than holding a whole archive in memory per
    concurrent request, and the `BackgroundTask` runs after the body is finished — including
    when the client disconnects mid-download — so a temp file never outlives its download.
    `missing_ok=True` keeps a double-run (or a swept temp dir) from raising inside the
    response cycle, where there is no longer a request to fail.

    The filename is safe to interpolate into `Content-Disposition` because
    `archive_filename` already collapsed the journaler's display name to `[a-z0-9-]`. That
    scrub lives in the builder, not here, so every future caller of it inherits the guarantee
    rather than having to remember this one.
    """
    built = build_export(db, person_id, scope)
    logger.info(
        "Export built: kind=%s journal=%s person=%s file=%s",
        scope.kind.value,
        scope.journal_id,
        person_id,
        built.filename,
    )
    return FileResponse(
        built.path,
        media_type="application/zip",
        filename=built.filename,
        background=BackgroundTask(built.path.unlink, missing_ok=True),
    )
