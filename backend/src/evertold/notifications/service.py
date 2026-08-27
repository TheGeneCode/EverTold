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
from evertold.mail.producers import enqueue_answered, enqueue_asked
from evertold.models import Entry, Journal, Notification, Prompt, PromptState, utcnow
from evertold.paging import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    Page,
    clamp_page_args,
    paginate,
)

logger = logging.getLogger(__name__)

#: A question this person asked has been answered by an entry they may read.
KIND_ANSWERED = "answered"

#: Somebody in the family has asked this Journaler a question, and it is still waiting.
KIND_ASKED = "asked"

#: The prompt states an `asked` notification is still true for. Answering, skipping, snoozing
#: past it or retiring it are all "the elder has dealt with this", and `list_for` stops
#: serving the row — no cleanup pass, nothing to mark read. `snoozed` counts as waiting: the
#: elder pushed it back, they did not dismiss it.
_WAITING_STATES = (PromptState.pile, PromptState.offered, PromptState.snoozed)


@dataclass(frozen=True)
class NotificationView:
    """One notification, joined to whatever it points at — after that thing's own re-check.

    Exactly one of the two groups below is populated, decided by `notification.kind`. They are
    optional rather than two classes because `list_for` returns one ordered stream and the
    bell renders one list; a union would push the branch out to every caller.
    """

    notification: Notification
    journal_id: str
    journaler_display_name: str
    #: `answered` rows only.
    entry_id: str | None = None
    entry_title: str | None = None
    #: `asked` rows only.
    prompt_id: str | None = None
    prompt_text: str | None = None
    asker_display_name: str | None = None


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


def record_question(session: Session, prompt: Prompt) -> Notification | None:
    """Note that somebody has asked this journal's writer a question.

    The mirror image of `record_answer`, and guarded the same way. Returns None (and writes
    nothing) when:

    * the prompt has no author (a reservoir draw — nobody asked, the app offered);
    * the author *is* the journal's own Journaler (they wrote their own question);
    * the prompt is a fan-out `template` parent or one of its children (`parent_prompt_id`
      set) — a Steward expanding a collection is one deliberate act, and six rows for it is
      noise an elder cannot act on six ways;
    * a row for this journaler and this prompt already exists.

    Unlike `record_answer`, the *recipient* is the journal's writer rather than the prompt's
    author. Everything else — eager write, re-resolution at read time, commit — is identical.
    """
    if prompt.author_person_id is None or prompt.parent_prompt_id is not None:
        return None
    if prompt.state is PromptState.template:
        return None
    journal = session.get(Journal, prompt.journal_id)
    if journal is None or prompt.author_person_id == journal.journaler_person_id:
        return None

    existing = session.execute(
        sa.select(Notification.id).where(
            Notification.person_id == journal.journaler_person_id,
            Notification.kind == KIND_ASKED,
            sa.func.json_extract(Notification.payload, "$.prompt_id") == prompt.id,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return None

    notification = Notification(
        person_id=journal.journaler_person_id,
        kind=KIND_ASKED,
        payload={"prompt_id": prompt.id, "journal_id": prompt.journal_id},
    )
    session.add(notification)
    session.commit()
    logger.info(
        "Notified %s that %s asked question %s",
        journal.journaler_person_id,
        prompt.author_person_id,
        prompt.id,
    )
    # The email counterpart of the row just written, in the same position and on the same
    # terms as `record_answer`'s: enqueue only, unconditional, deduped per prompt, and
    # re-checked by `mail/context.py::_asked_context` before it is ever sent.
    enqueue_asked(session, prompt=prompt, journal=journal)
    return notification


def list_for(
    session: Session,
    person_id: str,
    *,
    unread_only: bool = False,
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
) -> Page[NotificationView]:
    """This person's notifications, newest first — **only** those still true.

    Two kinds, two re-checks, one rule: a row is a record that something happened, never
    permission to see it.

    * `answered` rows re-resolve through `visible_entry_filter`, so a revoked grant, a
      narrowed audience or a trashed answer makes the row stop matching.
    * `asked` rows re-resolve through the prompt: still live, still waiting, and this person
      still the journal's writer. Answering or skipping the question therefore clears the
      notification with nothing to mark and nothing to clean up.

    Paging is applied to the **merged** list, never per arm. Each arm is ordered by
    `(created_at, id)` descending and fetched at `offset + limit + 1` rows, the two are merged
    and re-sorted, and only then is the window taken — the same reasoning
    `sync/service.py::pull` documents for paging three tables under one cursor. Limiting each
    arm to `limit` independently would drop a row whenever one arm holds more of the newest
    notifications than the other, and the row it drops is a real event somebody is waiting to
    see.

    Merged in Python rather than as a SQL union: the two branches have genuinely different
    joins, and `visible_entry_filter`'s subqueries reference `Journal` internally — adding it
    to a combined query's FROM makes SQLAlchemy auto-correlate them to the outer copy and
    silently break the audience-membership leg. That is the same trap the two builders below
    each sidestep by resolving `Journal` separately.
    """
    limit, offset = clamp_page_args(limit, offset)
    # Each arm must be able to supply the whole window on its own: if every one of the newest
    # rows came from one arm, a smaller cap would leave a hole the merge cannot refill.
    cap = offset + limit + 1
    views = [
        *_answered_views(session, person_id, unread_only=unread_only, cap=cap),
        *_asked_views(session, person_id, unread_only=unread_only, cap=cap),
    ]
    views.sort(key=lambda view: (view.notification.created_at, view.notification.id), reverse=True)
    # The offset lands here, not in either arm's SQL: the merge order is not either arm's own
    # order, so an arm that skipped `offset` of its own rows would skip the wrong ones.
    return paginate(views[offset:], limit=limit, offset=offset)


def _all_views(session: Session, person_id: str, *, unread_only: bool) -> list[NotificationView]:
    """Every currently-visible view — for callers that need the whole set, not a bell's-worth
    window (`unread_count`, `mark_all_read`).
    """
    views: list[NotificationView] = []
    offset = 0
    while True:
        page = list_for(
            session, person_id, unread_only=unread_only, limit=MAX_PAGE_SIZE, offset=offset
        )
        views.extend(page.items)
        if page.next_offset is None:
            return views
        offset = page.next_offset


def _answered_views(
    session: Session, person_id: str, *, unread_only: bool, cap: int
) -> list[NotificationView]:
    query = (
        sa.select(Notification, Entry)
        .join(Entry, Entry.id == sa.func.json_extract(Notification.payload, "$.entry_id"))
        .where(
            Notification.person_id == person_id,
            Notification.kind == KIND_ANSWERED,
            visible_entry_filter(person_id),
        )
    )
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    query = query.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(cap)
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
            journal_id=entry.journal_id,
            journaler_display_name=journals[entry.journal_id].journaler_display_name,
            entry_id=entry.id,
            entry_title=entry.title,
        )
        for notification, entry in rows
    ]


def _asked_views(
    session: Session, person_id: str, *, unread_only: bool, cap: int
) -> list[NotificationView]:
    """Questions still waiting for this person, whose journal it still is.

    The `journaler_person_id == person_id` leg is the permission check: it is what makes the
    row stop being served if this person stops being the journal's writer, without anything
    having to remember to delete it.
    """
    query = (
        sa.select(Notification, Prompt, Journal)
        .join(Prompt, Prompt.id == sa.func.json_extract(Notification.payload, "$.prompt_id"))
        .join(Journal, Journal.id == Prompt.journal_id)
        .where(
            Notification.person_id == person_id,
            Notification.kind == KIND_ASKED,
            Journal.journaler_person_id == person_id,
            Prompt.deleted_at.is_(None),
            Prompt.state.in_(_WAITING_STATES),
        )
    )
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    query = query.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(cap)
    return [
        NotificationView(
            notification=notification,
            journal_id=journal.id,
            journaler_display_name=journal.journaler_display_name,
            prompt_id=prompt.id,
            prompt_text=prompt.rendered_text,
            # `Prompt.author` is a `selectin`-batched viewonly relationship, so this costs no
            # extra query per row.
            asker_display_name=prompt.author_display_name,
        )
        for notification, prompt, journal in session.execute(query).all()
    ]


# Unlike `_answered_views`, this branch *can* join `Journal` into its main query: nothing here
# composes `visible_entry_filter`, so there are no correlated subqueries for SQLAlchemy to
# re-point at the outer copy. Do not "tidy" `_answered_views` to match — that one's second query
# is load-bearing.


def unread_count(session: Session, person_id: str) -> int:
    """How many the bell should show. Same visibility rule as `list_for`, by construction."""
    return len(_all_views(session, person_id, unread_only=True))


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
    visibility rule is withholding. It walks *every* page (`_all_views`) rather than the first:
    "mark all read" means all of them, not the bell's-worth the Viewer happened to be looking at.
    """
    views = [
        view
        for view in _all_views(session, person_id, unread_only=False)
        if view.notification.read_at is None
    ]
    now = utcnow()
    for view in views:
        view.notification.read_at = now
    if views:
        session.commit()
    return len(views)
