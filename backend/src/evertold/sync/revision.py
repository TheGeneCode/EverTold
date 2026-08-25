"""Sync conventions: the per-row `rev` sequence, write stamping, and tombstones.

This module never imports `evertold.db` — it receives sessions as arguments, which keeps
`db -> sync.revision` acyclic (db.py registers the listener below on its session factory).
"""

import itertools
import logging

from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from evertold.models import SyncMixin, utcnow

logger = logging.getLogger(__name__)


def next_rev(session: Session) -> int:
    """Atomically increment and return the per-instance rev sequence.

    Runs inside the caller's transaction: the rev a row receives commits or rolls back
    together with the row itself. SQLite's WAL single-writer model makes the read-modify-
    write of the singleton counter race-free without extra locking.
    """
    # scalar_one (not scalar_one_or_none): a missing counter row means the migration is
    # broken, and that must fail loudly rather than silently stamping rev=None.
    return session.execute(
        text("UPDATE rev_counter SET value = value + 1 WHERE id = 1 RETURNING value")
    ).scalar_one()


def stamp_sync_columns(session: Session, flush_context: object, instances: object) -> None:
    """before_flush listener: stamp rev + updated_at on every syncable write.

    Registered on the session factory in `db.py`, so no write path can forget it — most
    importantly the sync push path added in MVP phase 5.
    """
    now = utcnow()
    for obj in itertools.chain(session.new, session.dirty):
        if not isinstance(obj, SyncMixin):
            continue
        # Membership in session.dirty only means "was touched", not "actually changed";
        # without this guard a re-assignment of an identical value would burn a rev and
        # push a no-op change to every client.
        if obj in session.dirty and not session.is_modified(obj, include_collections=False):
            continue
        obj.updated_at = now
        # Each object draws its own rev (the sequence is per-row, not per-flush, per
        # ARCHITECTURE.md), so a flush of three objects consumes three revs.
        obj.rev = next_rev(session)

    # session.deleted is deliberately ignored: v1 has no hard deletes outside the purge
    # job, which operates below the sync layer on already-tombstoned rows.


def touch(obj: SyncMixin) -> None:
    """Re-stamp a syncable row whose *audience* changed outside the row itself.

    `pull` pages by `rev`: a client is only ever told about a row whose `rev` has moved past
    their cursor. Share rows carry no `rev` of their own (`entry_share` is not a synced table),
    so replacing them changes who may read an entry without changing anything on the entry —
    and `stamp_sync_columns` deliberately skips a row it does not consider modified. Without
    this, widening a `custom` entry's share list would never reach the person it was widened
    to, and narrowing it would never withdraw it from the person it was taken from: both
    silent, both indistinguishable from a broken sync.

    Marks `updated_at` dirty rather than stamping here, so the rev still comes from the one
    listener and the row draws exactly one rev per flush, like every other write.
    """
    flag_modified(obj, "updated_at")


def soft_delete(obj: SyncMixin) -> None:
    """Tombstone a syncable row (move to trash). The flush listener stamps rev/updated_at."""
    obj.deleted_at = utcnow()


def restore(obj: SyncMixin) -> None:
    """Clear a tombstone (restore from trash). A no-op on a row that is not tombstoned.

    The `is not None` guard is load-bearing, not defensive style: assigning None over an
    untouched `deleted_at` still marks the object dirty (the mixin's Python-side
    `default=None` is not a committed baseline SQLAlchemy can compare against), so the
    flush listener's `is_modified` check does not catch it and a defensive `restore()`
    would burn a rev and push a no-op change to every client.
    """
    if obj.deleted_at is not None:
        obj.deleted_at = None
