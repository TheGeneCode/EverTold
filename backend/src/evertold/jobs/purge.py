"""Trash retention: the one place entries are ever hard-deleted."""

import logging
from datetime import datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.models import Attachment, Entry, EntryShare, Prompt, utcnow

logger = logging.getLogger(__name__)


def purge_expired_trash(session: Session, *, now: datetime | None = None) -> int:
    """Hard-delete entries trashed more than the retention window ago.

    **v1 SAFETY INVARIANT: memories are sacred.** This is the ONLY hard-delete path for
    entries, it is disabled by default (`EVERTOLD_PURGE_ENABLED`), and nothing in v1
    schedules it — wiring it to APScheduler is a later, deliberate ops decision. An entry's
    attachment rows go with it; the blobs they name never do, and are left on disk on purpose.

    The enabled-check lives inside the function rather than at the call site so a future
    scheduler can call it unconditionally and still respect the flag.

    Returns the number of entries purged.
    """
    settings = get_settings()
    if not settings.purge_enabled:
        return 0

    cutoff = (now or utcnow()) - timedelta(days=settings.purge_retention_days)
    # Strictly older than the cutoff: an entry trashed exactly `retention_days` ago is
    # kept. The window is a promise to the family, so its edge favours the memory.
    expired = list(
        session.execute(
            sa.select(Entry).where(Entry.deleted_at.is_not(None), Entry.deleted_at < cutoff)
        ).scalars()
    )
    if not expired:
        return 0

    purged = 0
    for entry in expired:
        # One transaction per entry. A single unexpected reference must not roll back the
        # whole run: a scheduled job that aborts on one bad row would silently stop
        # purging forever, and a partial run is still honest progress.
        try:
            _detach_references(session, entry.id)
            # Deleted through the ORM (not bulk) so the FTS delete trigger fires per row.
            session.delete(entry)
            session.commit()
        except IntegrityError:
            session.rollback()
            logger.error(
                "Could not purge entry %s: something still references it. Skipping it and "
                "continuing with the rest of the batch.",
                entry.id,
                exc_info=True,
            )
            continue
        purged += 1

    logger.warning(
        "Purged %d of %d expired entries trashed before %s — this is irreversible",
        purged,
        len(expired),
        cutoff,
    )
    return purged


def _detach_references(session: Session, entry_id: str) -> None:
    """Clear the rows that point at an entry so it can be deleted.

    Shares and attachment rows die with the entry. The two pointers, though, live on rows
    that outlive it: a follow-up Prompt keeps its question text and simply stops pointing at
    a memory that no longer exists, and a conflict copy loses its link to the original.
    Neither is worth keeping an expired entry alive for, and neither may block the delete.
    """
    session.execute(sa.delete(EntryShare).where(EntryShare.entry_id == entry_id))

    # Attachment rows die with the entry, exactly as shares do. Their BLOBS DO NOT: nothing
    # in this codebase ever unlinks a file from the content-addressed store, and this is the
    # one place that asymmetry is deliberate rather than incidental. Purge is already the
    # single irreversible act in the app and it is off by default; making it also delete
    # bytes off the disk — bytes another entry may legitimately share, since blobs are
    # content-addressed and refcount-free — is a second irreversible act nobody asked for.
    # The blobs those rows leave behind are reported by `attachments/integrity.py` and are
    # removed, if ever, by a deliberate ops action.
    orphaned = list(
        session.execute(
            sa.select(Attachment.sha256).where(Attachment.entry_id == entry_id)
        ).scalars()
    )
    session.execute(sa.delete(Attachment).where(Attachment.entry_id == entry_id))
    if orphaned:
        logger.warning(
            "Purging entry %s leaves %d attachment blob(s) with no row: %s. Files are kept "
            "on purpose; see attachments/integrity.py.",
            entry_id,
            len(orphaned),
            ", ".join(sorted(set(orphaned))),
        )

    session.execute(
        sa.update(Prompt).where(Prompt.about_entry_id == entry_id).values(about_entry_id=None)
    )
    session.execute(
        sa.update(Entry)
        .where(Entry.conflict_of_entry_id == entry_id)
        .values(conflict_of_entry_id=None)
    )
