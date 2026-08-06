"""In-app notifications: what a family member is told, and what they are never told.

One rule holds this module together: **rows are written eagerly, but every read re-resolves
the referenced entry through `visible_entry_filter`.** A row is a record that something
happened; it is never itself permission to see it. A grant revoked after the row was written,
an audience narrowed, an answer moved to the trash — each makes the notification silently stop
being served, with no cleanup pass to forget and no cache to invalidate.

Email delivery reads these same rows; that is why they are stored rather than derived on the
fly, and why `read_at` lives here. `record_answer` queues the matching email through
`mail/producers.py`, and `mail/context.py` applies exactly the same `visible_entry_filter`
re-check at send time that `list_for` applies at read time — so an answer that goes private
between the publish and the tick is never mailed out.
"""

import logging
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals.visibility import visible_entry_filter
from evertold.mail.producers import enqueue_answered
from evertold.models import Entry, Journal, Notification, Prompt, utcnow

logger = logging.getLogger(__name__)

#: A question this person asked has been answered by an entry they may read.
KIND_ANSWERED = "answered"


@dataclass(frozen=True)
class NotificationView:
    """One notification, joined to the entry it points at — after the visibility check."""

    notification: Notification
    entry_id: str
    entry_title: str | None
    journal_id: str
    journaler_display_name: str


def record_answer(session: Session, entry: Entry) -> Notification | None:
    """Note that `entry` answers somebody's question, if it answers anybody's.

    Called wherever an entry can *become* readable — publish, and a visibility change — rather
    than at create time, because an entry starts life as a draft that nobody but the Journaler
    can see. Safe to call on every publish: it is a no-op when there is nothing to record.

    Returns None (and writes nothing) when:

    * the entry answers no prompt;
    * the prompt has no author (a reservoir draw — nobody is waiting on it);
    * the author is the journal's own Journaler (they are the one who just wrote it);
    * a row for this person, kind, and entry already exists.

    Deliberately does **not** check whether the entry is visible to the author. Visibility is
    re-evaluated on every read by `list_for`, so a row written for an answer that is private
    today and shared tomorrow starts being served the moment it becomes readable — and one
    that is shared today and revoked tomorrow stops. Checking here as well would only add a
    second, staler copy of a decision this module has already decided to make at read time.

    Commits, matching every other service in this codebase.
    """
    if entry.answered_prompt_id is None:
        return None
    prompt = session.get(Prompt, entry.answered_prompt_id)
    if prompt is None or prompt.author_person_id is None:
        return None
    journal = session.get(Journal, entry.journal_id)
    if journal is None or prompt.author_person_id == journal.journaler_person_id:
        return None

    existing = session.execute(
        sa.select(Notification.id).where(
            Notification.person_id == prompt.author_person_id,
            Notification.kind == KIND_ANSWERED,
            sa.func.json_extract(Notification.payload, "$.entry_id") == entry.id,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return None

    notification = Notification(
        person_id=prompt.author_person_id,
        kind=KIND_ANSWERED,
        payload={"entry_id": entry.id, "prompt_id": prompt.id, "journal_id": entry.journal_id},
    )
    session.add(notification)
    session.commit()
    logger.info(
        "Notified %s that entry %s answers prompt %s",
        prompt.author_person_id,
        entry.id,
        prompt.id,
    )
    # The email counterpart of the row just written. Enqueue only, and unconditional: the
    # producer no-ops without a transport, dedupes per (entry, person), and the visibility
    # re-check that makes this row safe to *read* is applied again before it is *sent*.
    enqueue_answered(session, entry=entry, notification=notification)
    return notification


def list_for(
    session: Session, person_id: str, *, unread_only: bool = False
) -> list[NotificationView]:
    """This person's notifications, newest first — **only** those still readable.

    The join to `Entry` carries `visible_entry_filter(person_id)`, so a row whose entry has
    since gone private, been trashed, or fallen outside a revoked grant simply does not come
    back. It is not filtered out afterwards and it is not deleted; it stops matching. That is
    the phase-8 requirement "if the answer's visibility excludes the asker, they simply never
    hear more", implemented as a property of this query.

    `Journal` is resolved in a second query rather than joined into the main `select`: the
    predicate's own subqueries reference `Journal` internally, and adding it to this query's
    FROM makes SQLAlchemy auto-correlate those references to the outer copy, breaking the
    audience-membership subquery. `prompts.service.list_asks` composes the predicate the same
    way for the same reason.
    """
    query = (
        sa.select(Notification, Entry)
        .join(Entry, Entry.id == sa.func.json_extract(Notification.payload, "$.entry_id"))
        .where(Notification.person_id == person_id, visible_entry_filter(person_id))
        .order_by(Notification.created_at.desc(), Notification.id.desc())
    )
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    rows = session.execute(query).all()
    if not rows:
        return []

    journals = {
        journal.id: journal
        for journal in session.execute(
            sa.select(Journal).where(Journal.id.in_({entry.journal_id for _, entry in rows}))
        ).scalars()
    }
    return [
        NotificationView(
            notification=notification,
            entry_id=entry.id,
            entry_title=entry.title,
            journal_id=entry.journal_id,
            journaler_display_name=journals[entry.journal_id].journaler_display_name,
        )
        for notification, entry in rows
    ]


def unread_count(session: Session, person_id: str) -> int:
    """How many the bell should show. Same visibility rule as `list_for`, by construction."""
    return len(list_for(session, person_id, unread_only=True))


def mark_read(session: Session, person_id: str, notification_id: str) -> None:
    """Mark one notification read. Idempotent, and a no-op for somebody else's row.

    Scoped by `person_id` in the WHERE clause rather than by a fetch-then-check: an id that
    belongs to another person must be indistinguishable from one that does not exist.
    """
    notification = session.execute(
        sa.select(Notification).where(
            Notification.id == notification_id, Notification.person_id == person_id
        )
    ).scalar_one_or_none()
    if notification is not None and notification.read_at is None:
        notification.read_at = utcnow()
        session.commit()


def mark_all_read(session: Session, person_id: str) -> int:
    """Mark every *currently visible* notification read. Returns how many changed.

    Deliberately goes through `list_for` rather than a bulk UPDATE over `person_id`: marking a
    row read is an assertion that the person saw it, and they cannot have seen one that the
    visibility rule is withholding.
    """
    views = [view for view in list_for(session, person_id) if view.notification.read_at is None]
    now = utcnow()
    for view in views:
        view.notification.read_at = now
    if views:
        session.commit()
    return len(views)
