"""Import: Steward-only, always dry-run-then-apply.

The archive is uploaded twice — once to preview, once to apply — deliberately. Nothing is
staged on the server beyond the lifetime of one request: the upload is spooled to a per-request
temp file, read, and unlinked before the response is written — no expiring row, no orphaned
upload. Because apply re-reads and re-plans the same bytes, "the diff you saw is the diff that
ran" is a property of the code rather than a promise about it.
"""

import logging
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from evertold.api.schemas import ImportDecisionIn, ImportPlanOut, ImportResultOut
from evertold.attachments import blobs
from evertold.auth.deps import get_current_steward
from evertold.config import get_settings
from evertold.db import get_session
from evertold.importer.apply import apply_plan
from evertold.importer.people import PersonAction, PersonDecision
from evertold.importer.plan import build_plan
from evertold.importer.reader import ArchiveError, read_archive

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/import", dependencies=[Depends(get_current_steward)])

DbDep = Annotated[Session, Depends(get_session)]


async def _spool_upload(file: UploadFile) -> Path:
    """Copy `file` to a per-request temp file, bounding the read as it goes.

    Streamed in `blobs.CHUNK_BYTES` pieces rather than `await file.read()` unbounded, which
    would buffer an attacker's entire body before this module ever gets a chance to reject it.
    The caller owns unlinking the returned path — including on every error path, or a rejected
    upload stays on the NAS.
    """
    max_bytes = get_settings().max_upload_bytes
    max_mb = max_bytes // (1024 * 1024)
    size = 0
    with NamedTemporaryFile(delete=False, suffix=".zip") as tmp:
        target = Path(tmp.name)
        while chunk := await file.read(blobs.CHUNK_BYTES):
            size += len(chunk)
            if size > max_bytes:
                target.unlink(missing_ok=True)
                raise ArchiveError(f"That file is too big to import (the limit is {max_mb} MB).")
            tmp.write(chunk)
    return target


@router.post("/preview")
async def preview_import(file: Annotated[UploadFile, File()], db: DbDep) -> ImportPlanOut:
    path = await _spool_upload(file)
    try:
        archive = read_archive(path)
        plan = build_plan(db, archive)
        logger.info("Import preview built for journal %s: %s", plan.journal_id, plan.totals())
        return ImportPlanOut.from_plan(plan, archive)
    finally:
        path.unlink(missing_ok=True)


@router.post("/apply")
async def apply_import(
    file: Annotated[UploadFile, File()],
    decisions: Annotated[str, Form()],
    db: DbDep,
) -> ImportResultOut:
    path = await _spool_upload(file)
    try:
        return await _apply_import(path, decisions, db)
    finally:
        path.unlink(missing_ok=True)


async def _apply_import(path: Path, decisions: str, db: Session) -> ImportResultOut:
    archive = read_archive(path)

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
