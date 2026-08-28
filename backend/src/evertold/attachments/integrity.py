"""Do the rows and the files still agree?

This exists because of one asymmetry a family will otherwise meet years later, in the worst
possible way. Litestream replicates `/data/evertold.db` and nothing else, so a database-only
restore — a Litestream restore, or a checkpoint restore into a fresh volume — brings back
every `attachment` row and not one attachment file. Nothing errors. The journal opens, the
words are all there, and the photographs are broken images.

restic is the layer that carries the files (`ops/backup/restic-backup.sh` snapshots `/data`
whole), so a full restore is fine. This module is how a Steward finds out *which* kind of
restore they just did, on the day they do it, instead of finding out from an elder.

Read-only, always. Nothing here deletes a row or a blob: v1 has no hard deletes, and an
orphaned file is harmless — it costs disk and nothing else. Removing one is a deliberate ops
act, not a button.
"""

import logging
from dataclasses import dataclass
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.attachments import blobs
from evertold.attachments.service import attachment_root
from evertold.models import Attachment

logger = logging.getLogger(__name__)

#: Cap on how many identifiers a report names individually. The counts are always exact; the
#: lists are a sample, because a report that tries to render 50,000 digests is a report nobody
#: can read and a response nobody should build.
MAX_LISTED = 50


@dataclass(frozen=True)
class IntegrityReport:
    attachment_count: int
    #: Distinct digests referenced by at least one row.
    referenced_digest_count: int
    #: Files present in the store, whether referenced or not.
    stored_blob_count: int
    #: Rows whose file is not on disk. Non-zero almost always means a database-only restore.
    missing_count: int
    missing_attachment_ids: list[str]
    #: Files no row points at. Harmless; usually a purged entry or an abandoned upload.
    orphan_count: int
    orphan_digests: list[str]
    #: Only populated when `deep` was asked for: files whose contents no longer hash to their
    #: own name, i.e. bit rot or tampering.
    corrupt_digests: list[str]
    deep: bool

    @property
    def ok(self) -> bool:
        """Every row has its file, and nothing checked was corrupt. Orphans do not count —
        a spare file has never lost anybody a memory."""
        return self.missing_count == 0 and not self.corrupt_digests


def report(session: Session, root: Path | None = None, *, deep: bool = False) -> IntegrityReport:
    """Compare the `attachment` table against the blob store.

    `deep=True` re-hashes every stored file, which is O(bytes) and is meant for the restore
    drill and a manual Steward action — never for a page load.
    """
    store_root = root if root is not None else attachment_root()

    # Tombstoned rows included — a trashed attachment's file must still be there for the
    # restore window (see `attachments/service.py::restore_attachment`).
    rows = session.execute(sa.select(Attachment.id, Attachment.sha256)).all()

    referenced_digests: set[str] = set()
    digest_to_ids: dict[str, list[str]] = {}
    for attachment_id, sha256 in rows:
        referenced_digests.add(sha256)
        digest_to_ids.setdefault(sha256, []).append(attachment_id)

    stored_digests = set(blobs.iter_digests(store_root))

    missing_digests = referenced_digests - stored_digests
    missing_attachment_ids = sorted(
        attachment_id
        for digest in missing_digests
        for attachment_id in digest_to_ids[digest]
    )
    missing_count = len(missing_attachment_ids)

    orphan_digests_set = stored_digests - referenced_digests
    orphan_digests = sorted(orphan_digests_set)
    orphan_count = len(orphan_digests)

    corrupt_digests: list[str] = []
    if deep:
        corrupt_digests = sorted(
            digest for digest in stored_digests if not blobs.verify(store_root, digest)
        )

    if missing_count:
        logger.error(
            "Attachment integrity: %d row(s) have no file on disk — this almost always means "
            "a database-only restore happened (Litestream replicates the database and not "
            "attachment files; see docs/ops/BACKUPS.md). Restore data/attachments/ from the "
            "most recent restic snapshot.",
            missing_count,
        )
    if corrupt_digests:
        logger.error(
            "Attachment integrity: %d stored blob(s) failed a deep hash check — possible bit "
            "rot or tampering.",
            len(corrupt_digests),
        )

    return IntegrityReport(
        attachment_count=len(rows),
        referenced_digest_count=len(referenced_digests),
        stored_blob_count=len(stored_digests),
        missing_count=missing_count,
        missing_attachment_ids=missing_attachment_ids[:MAX_LISTED],
        orphan_count=orphan_count,
        orphan_digests=orphan_digests[:MAX_LISTED],
        corrupt_digests=corrupt_digests[:MAX_LISTED],
        deep=deep,
    )
