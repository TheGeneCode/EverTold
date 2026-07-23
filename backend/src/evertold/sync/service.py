"""The sync protocol's two halves: cursor-paged pull, and idempotent op push.

Every write goes through `evertold.journals.service`, never the ORM directly, so the push
path inherits the journaler-only rule, the trash guard, and share validation rather than
restating them. Reads compose `visible_entry_filter`, exactly as list/get/export do.
"""

import logging
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals import service
from evertold.journals.visibility import visible_entry_filter
from evertold.models import Entry, Grant, Journal, OccurredPrecision, SyncOp, Visibility

logger = logging.getLogger(__name__)


def _reachable_journal_ids(person_id: str) -> sa.ScalarSelect[str]:
    """Journals the caller writes or holds a grant on.

    Scoping the pull sweep to these keeps a tombstone from ever naming a row in a journal
    the caller has no relationship with — the id itself would otherwise be a (small) leak.
    """
    return (
        sa.select(Journal.id)
        .outerjoin(Grant, sa.and_(Grant.journal_id == Journal.id, Grant.person_id == person_id))
        .where(sa.or_(Journal.journaler_person_id == person_id, Grant.person_id == person_id))
        .scalar_subquery()
    )


def pull(
    session: Session, person_id: str, *, cursor: int = 0, limit: int = 200
) -> tuple[list[Entry], list[Entry], int, bool]:
    """Rows with `rev > cursor`, split into (visible, tombstoned, new_cursor, has_more).

    One `rev`-ordered query, partitioned in Python. Two separately-paged queries (one for
    live rows, one for tombstones) could each stop at a different rev, and any row between
    the two stopping points would be skipped by the next cursor and never seen again.

    `limit + 1` is fetched so truncation is detectable; `new_cursor` is then pinned to the
    last row actually returned, never to the row that was cut.

    The partition is `visible_entry_filter` and nothing else — deliberately *not* "visible
    and not trashed". That predicate already draws the trash line correctly and
    asymmetrically: a viewer never sees a trashed entry, while the Journaler still does, which
    is what makes the 30-day restore window exist at all. Adding a second `deleted_at` check
    here contradicted it, and the client felt that as a hard delete: a tombstone means "drop
    this id from your mirror", so a Journaler's own trash was erased from the device the
    moment they trashed it and the restore screen had nothing to list. Their trashed rows now
    arrive as ordinary entries carrying `deleted_at`, and the mirror's `is_deleted` index is
    what separates the trash view from My Journal.
    """
    rows = list(
        session.execute(
            sa.select(Entry)
            .where(Entry.rev > cursor, Entry.journal_id.in_(_reachable_journal_ids(person_id)))
            .order_by(Entry.rev)
            .limit(limit + 1)
        ).scalars()
    )

    has_more = len(rows) > limit
    page = rows[:limit]
    if not page:
        return [], [], cursor, False

    # Re-run the predicate over just this page rather than as a second full query: the set
    # is already bounded by `limit`, and one ordering query is what keeps the cursor honest
    # (see docstring).
    visible_ids = set(
        session.execute(
            sa.select(Entry.id).where(
                Entry.id.in_([row.id for row in page]), visible_entry_filter(person_id)
            )
        ).scalars()
    )

    live = [row for row in page if row.id in visible_ids]
    gone = [row for row in page if row.id not in visible_ids]
    return live, gone, page[-1].rev, has_more


# Payload keys `create` accepts, mapped onto create_entry's keyword arguments.
_CREATE_FIELDS = frozenset(
    {
        "title",
        "body",
        "visibility",
        "occurred_precision",
        "occurred_start",
        "occurred_end",
        "era_label",
    }
)

_TEXT_FIELDS = frozenset({"title", "body", "era_label"})
_DATE_FIELDS = frozenset({"occurred_start", "occurred_end"})
_ENUM_FIELDS: dict[str, type[StrEnum]] = {
    "visibility": Visibility,
    "occurred_precision": OccurredPrecision,
}
# NOT NULL columns. `EntryPatch` guards these for the REST path; the sync payload is a
# free-form dict, so an explicit null would otherwise reach flush as an IntegrityError 500.
_NON_NULLABLE = frozenset({"body", "occurred_precision"})

_REJECTABLE = (
    service.NotFoundError,
    service.ForbiddenError,
    service.ConflictStateError,
    service.InvalidShareTargetError,
)


class OpPayloadError(ValueError):
    """A payload value this op could never apply: bad date, unknown enum, null on NOT NULL.

    Its own type because it must reject exactly one op. The REST routers get this
    conversion from `EntryCreate` / `EntryPatch`, but a schema-level failure there is a
    422 for the whole request — which in a push would take the valid ops down with it.
    """


@dataclass(frozen=True)
class OpOutcome:
    """What one op did, before the router turns it into a `SyncOpResult`."""

    status: str
    entry: Entry | None = None
    conflict_entry: Entry | None = None
    detail: str | None = None


def _coerce(payload: dict[str, Any], keys: frozenset[str]) -> dict[str, Any]:
    """Keep only the keys this action may set, converting JSON scalars to domain types.

    Pydantic validated the envelope, not the free-form payload, so an unexpected key must
    be dropped here rather than reach `setattr` on the model — and a date that arrived as
    the ISO string JSON can carry must become a `date` before SQLAlchemy sees it.
    """
    fields: dict[str, Any] = {}
    for key, value in payload.items():
        if key not in keys:
            continue
        if value is None:
            if key in _NON_NULLABLE:
                raise OpPayloadError(f"'{key}' can't be emptied.")
            fields[key] = None
            continue
        try:
            if key in _DATE_FIELDS:
                fields[key] = value if isinstance(value, date) else date.fromisoformat(value)
            elif key in _ENUM_FIELDS:
                fields[key] = _ENUM_FIELDS[key](value)
            elif key in _TEXT_FIELDS and not isinstance(value, str):
                raise OpPayloadError(f"We couldn't read the '{key}' field.")
            else:
                fields[key] = value
        except (TypeError, ValueError) as exc:
            raise OpPayloadError(f"We couldn't read the '{key}' field.") from exc
    return fields


def _string_list(value: Any) -> list[str]:
    """Share targets, or a rejection. A non-list would reach `IN (...)` as anything at all."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise OpPayloadError("We couldn't read who that entry is for.")
    return value


def _visible_or_none(session: Session, person_id: str, entry_id: str) -> Entry | None:
    """The caller's own view of a row, or nothing.

    Every `duplicate` result echoes a row back to the client, so the lookup has to go
    through the visibility predicate: `session.get` would happily return an entry the
    caller has no right to read if they guessed (or replayed) its id.
    """
    try:
        return service.get_entry(session, person_id, entry_id)
    except service.NotFoundError:
        return None


def _apply_one(session: Session, person_id: str, op: Any) -> OpOutcome:
    """Dispatch one op onto the shared service layer. Caller owns the SyncOp ledger row."""
    if op.action == "create":
        # A create whose row already exists is a replay whose ledger row was lost (or a
        # client retrying under a fresh op_id after a dropped response). Returning the
        # existing row is the only answer that cannot produce two entries for one memory.
        if session.get(Entry, op.entity_id) is not None:
            existing = _visible_or_none(session, person_id, op.entity_id)
            if existing is None:
                # The id is taken by a row this caller cannot see. Echoing it back would
                # leak somebody else's entry; a UUIDv7 collision is not a real case, so
                # this is a client that sent an id it had no business sending.
                return OpOutcome("rejected", detail="We couldn't save that entry.")
            return OpOutcome("duplicate", existing)
        journal_id = op.payload.get("journal_id")
        if not isinstance(journal_id, str):
            return OpOutcome("rejected", detail="We couldn't find that journal.")
        entry = service.create_entry(
            session,
            person_id,
            journal_id,
            entry_id=op.entity_id,
            **_coerce(op.payload, _CREATE_FIELDS),
        )
        return OpOutcome("applied", entry)

    if op.action == "update":
        # The full write guard, not just visibility: a conflict copy is a write into the
        # journaler's journal, so a viewer who can *read* this entry must not be able to
        # provoke one by pushing a stale base_rev.
        entry = service.get_writable_entry(session, person_id, op.entity_id)
        fields = _coerce(op.payload, service.PATCHABLE_FIELDS)
        # The conflict rule, and the only place base_rev matters. publish/trash/restore/
        # visibility are idempotent state-sets, so a stale rev tells us nothing there.
        if op.base_rev is not None and entry.rev != op.base_rev:
            copy = service.create_conflict_copy(session, entry, fields=fields)
            logger.info(
                "Conflict on entry %s (base_rev=%s, server rev=%s) -> copy %s",
                entry.id,
                op.base_rev,
                entry.rev,
                copy.id,
            )
            return OpOutcome("conflict", entry, copy)
        return OpOutcome(
            "applied", service.update_entry(session, person_id, op.entity_id, fields=fields)
        )

    if op.action == "publish":
        return OpOutcome("applied", service.publish_entry(session, person_id, op.entity_id))

    if op.action == "trash":
        return OpOutcome("applied", service.trash_entry(session, person_id, op.entity_id))

    if op.action == "restore":
        return OpOutcome("applied", service.restore_entry(session, person_id, op.entity_id))

    entry = service.set_visibility(
        session,
        person_id,
        op.entity_id,
        visibility=_coerce(op.payload, frozenset({"visibility"})).get(
            "visibility", Visibility.standing
        ),
        audience_ids=_string_list(op.payload.get("audience_ids")),
        person_ids=_string_list(op.payload.get("person_ids")),
    )
    return OpOutcome("applied", entry)


def push(
    session: Session, person_id: str, device_session_id: str, ops: list[Any]
) -> list[OpOutcome]:
    """Apply ops in order, recording every op id in `sync_op`.

    Per-op rather than one batch transaction: an op that can never succeed must not roll
    back the ops around it, and the client is told about each independently.
    """
    outcomes: list[OpOutcome] = []
    for op in ops:
        if session.get(SyncOp, op.op_id) is not None:
            # Replay-safe forever (ARCHITECTURE §Sync): the ledger is never purged, so an
            # op the client keeps retrying after a lost response is a no-op, not a second
            # entry.
            known = _visible_or_none(session, person_id, op.entity_id)
            outcomes.append(OpOutcome("duplicate", known))
            continue

        try:
            outcome = _apply_one(session, person_id, op)
        except (*_REJECTABLE, OpPayloadError) as exc:
            session.rollback()
            logger.info("Rejected op %s (%s): %s", op.op_id, type(exc).__name__, exc)
            outcome = OpOutcome("rejected", detail=str(exc))

        # Ledger every settled op, rejected ones included: re-running a rejection on the
        # next push would only produce the same rejection, and the client has already
        # dropped it.
        session.add(SyncOp(id=op.op_id, device_session_id=device_session_id))
        session.commit()
        outcomes.append(outcome)

    return outcomes
