"""Import: Steward-only, always dry-run-then-apply.

The archive is uploaded twice — once to preview, once to apply — deliberately. Nothing is
staged on the server, so there is no expiring row and no orphaned upload; and because apply
re-reads and re-plans the same bytes, "the diff you saw is the diff that ran" is a property of
the code rather than a promise about it.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from evertold.api.schemas import ImportDecisionIn, ImportPlanOut, ImportResultOut
from evertold.auth.deps import get_current_steward
from evertold.db import get_session
from evertold.importer.apply import apply_plan
from evertold.importer.people import PersonAction, PersonDecision
from evertold.importer.plan import build_plan
from evertold.importer.reader import MAX_ARCHIVE_BYTES, ArchiveError, read_archive

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/import", dependencies=[Depends(get_current_steward)])

DbDep = Annotated[Session, Depends(get_session)]


async def _read_upload(file: UploadFile) -> bytes:
    """Bound the read itself — `await file.read()` unbounded would buffer an attacker's
    entire body before this module ever gets a chance to reject it."""
    payload = await file.read(MAX_ARCHIVE_BYTES + 1)
    if len(payload) > MAX_ARCHIVE_BYTES:
        raise ArchiveError("That file is too big to import (the limit is 64 MB).")
    return payload


@router.post("/preview")
async def preview_import(file: Annotated[UploadFile, File()], db: DbDep) -> ImportPlanOut:
    payload = await _read_upload(file)
    archive = read_archive(payload)
    plan = build_plan(db, archive)
    logger.info("Import preview built for journal %s: %s", plan.journal_id, plan.totals())
    return ImportPlanOut.from_plan(plan, archive)


@router.post("/apply")
async def apply_import(
    file: Annotated[UploadFile, File()],
    decisions: Annotated[str, Form()],
    db: DbDep,
) -> ImportResultOut:
    payload = await _read_upload(file)
    archive = read_archive(payload)

    try:
        decision_ins = TypeAdapter(list[ImportDecisionIn]).validate_json(decisions)
    except ValidationError:
        raise HTTPException(
            status_code=400, detail="We couldn't read the choices you made."
        ) from None

    person_decisions = [
        PersonDecision(
            archive_person_id=decision.archive_person_id,
            action=PersonAction(decision.action),
            local_person_id=decision.local_person_id,
            restore_grant=decision.restore_grant,
        )
        for decision in decision_ins
    ]
    # Re-planned from the same bytes, not trusted from whatever the preview call returned —
    # "the diff you saw is the diff that ran" is enforced here, not just documented. The
    # decisions go in so the plan is expressed in the same local person ids `apply` will
    # write under; the preview had only the defaults to go on.
    plan = build_plan(db, archive, person_decisions)
    result = apply_plan(db, archive, plan, person_decisions)
    logger.info(
        "Import applied for journal %s: %d person(s) created, %d conflict copy(s), "
        "%d reference(s) dropped",
        plan.journal_id,
        len(result.created_person_ids),
        len(result.conflict_copy_ids),
        result.dropped_references,
    )
    return ImportResultOut.from_result(result)
