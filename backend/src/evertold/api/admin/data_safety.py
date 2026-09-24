"""Steward view of whether the family's data is safe: backup status and attachment integrity."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from evertold.api.schemas import AttachmentIntegrityOut, BackupStatusOut, BackupTargetOut
from evertold.attachments import integrity as attachment_integrity_service
from evertold.db import get_session
from evertold.ops import backup_status as backup_status_service

logger = logging.getLogger(__name__)

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]


@router.get("/backups/status")
def backup_status() -> BackupStatusOut:
    """How the two backup layers are doing, per the sidecars' status files.

    No database access at all — this reads files on the data volume, which is exactly what
    makes it still answerable when the database is the thing that is broken.
    """
    statuses = backup_status_service.read_all()
    return BackupStatusOut(
        targets=[
            BackupTargetOut(
                target=s.target,
                staleness=str(s.staleness),
                ok=s.ok,
                finished_at=s.finished_at,
                age_seconds=s.age_seconds,
                threshold_seconds=s.threshold_seconds,
                repository=s.repository,
                error=s.error,
            )
            for s in statuses
        ],
        overall=str(backup_status_service.overall(statuses)),
    )


@router.get("/attachments/integrity")
def attachment_integrity(
    db: DbDep, deep: Annotated[bool, Query()] = False
) -> AttachmentIntegrityOut:
    """Whether every attachment row still has its file.

    Lives beside `GET /admin/backups/status` on purpose: this is the question that status
    cannot answer. Litestream's replica being fresh says the database is safe and says nothing
    at all about the photographs, because Litestream replicates the database file and nothing
    else (docs/ops/BACKUPS.md §1). A non-zero `missing_count` after a restore means the restore
    was database-only and the files need to come from the restic snapshot.

    `deep=1` re-hashes every stored file. It is O(bytes) — a Steward action and a restore-drill
    step, never something a page polls.
    """
    result = attachment_integrity_service.report(db, deep=deep)
    logger.info(
        "Attachment integrity report: %d attachment(s), %d missing, %d orphaned, deep=%s",
        result.attachment_count,
        result.missing_count,
        result.orphan_count,
        deep,
    )
    return AttachmentIntegrityOut(
        attachment_count=result.attachment_count,
        referenced_digest_count=result.referenced_digest_count,
        stored_blob_count=result.stored_blob_count,
        missing_count=result.missing_count,
        missing_attachment_ids=result.missing_attachment_ids,
        orphan_count=result.orphan_count,
        orphan_digests=result.orphan_digests,
        corrupt_digests=result.corrupt_digests,
        deep=result.deep,
        ok=result.ok,
    )
