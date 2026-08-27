"""Reactions: setting one, clearing one, and reading a journal's back.

Every write goes through `journals.service.get_entry`, which composes `visible_entry_filter` —
so "can this person reach this entry at all" is never restated here, and a revoked grant stops
reactions the same moment it stops reads.

Commits, matching every other service in this codebase.
"""

import logging
import threading

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals import service as journals
from evertold.models import Entry, Journal, Reaction, new_id
from evertold.reactions.emoji import is_emoji
from evertold.sync.revision import restore, soft_delete

logger = logging.getLogger(__name__)

#: Live reactions one person may hold on one entry. Many are allowed on purpose (a heart *and*
#: a hug is a real thing to feel about a memory); an unbounded pile is not, because the
#: Journaler's view of it is a sentence they have to read.
MAX_PER_PERSON = 12

# One lock per (entry_id, person_id, emoji) triple, serializing `set_reaction`'s "does a row
# already hold this triple" check against its own insert — the same check-then-act gap
# `prompts.service._journal_offer_lock` exists to close, here for two of one person's own
# devices racing to set the identical triple for the first time. Without it, both can read
# "nothing here yet" before either writes, and the UNIQUE index (not this lock) is the only
# thing left to stop a duplicate row — which it does by raising a raw `IntegrityError`
# instead of the "applied, here is the other device's row" outcome the sync push path
# promises. Locks are created lazily and never removed; one per triple that has ever
# contended for a few hundred bytes is immaterial at family scale.
_reaction_locks: dict[tuple[str, str, str], threading.Lock] = {}
_reaction_locks_guard = threading.Lock()


def _reaction_lock(entry_id: str, person_id: str, emoji: str) -> threading.Lock:
    with _reaction_locks_guard:
        return _reaction_locks.setdefault((entry_id, person_id, emoji), threading.Lock())


class InvalidEmojiError(ValueError):
    """The reaction was not an emoji. Its own type so the sync push path can reject one op."""


class TooManyReactionsError(Exception):
    """This person already holds `MAX_PER_PERSON` live reactions on this entry."""


def _reachable_entry(session: Session, person_id: str, entry_id: str) -> Entry:
    """The entry, if this person may react to it at all.

    Two checks, in this order. `get_entry` is the visibility boundary and raises
    `NotFoundError` for an entry this person cannot see — which is also the right answer for
    one that does not exist, so nothing about which entries exist leaks. Then the writer is
    refused: reacting to your own memory is self-congratulation, and because a draft or a
    private entry is visible to nobody *but* the writer, this one line is also what makes
    those unreactable without a second rule to keep in sync.
    """
    entry = journals.get_entry(session, person_id, entry_id)
    journal = session.get(Journal, entry.journal_id)
    if journal is not None and journal.journaler_person_id == person_id:
        raise journals.ForbiddenError("You can't react to your own memory.")
    return entry


def _live_count(session: Session, person_id: str, entry_id: str) -> int:
    """How many live reactions this person currently holds on this entry."""
    return session.execute(
        sa.select(sa.func.count(Reaction.id)).where(
            Reaction.entry_id == entry_id,
            Reaction.person_id == person_id,
            Reaction.deleted_at.is_(None),
        )
    ).scalar_one()


def set_reaction(
    session: Session,
    person_id: str,
    entry_id: str,
    emoji: str,
    *,
    reaction_id: str | None = None,
) -> Reaction:
    """Leave `emoji` on `entry_id`, or restore it if this person left it before.

    Idempotent: a live row is returned untouched, which deliberately burns no rev and pushes
    no no-op change to every client.

    `reaction_id` lets an offline client keep the id it minted, mirroring
    `prompts.service.compose_question(prompt_id=...)`. It is honoured only when a row for this
    triple does not already exist — a row minted on another device wins, and the caller gets
    that row back so the ack can reconcile.
    """
    if not is_emoji(emoji):
        raise InvalidEmojiError("Please pick an emoji.")
    _reachable_entry(session, person_id, entry_id)

    with _reaction_lock(entry_id, person_id, emoji):
        existing = session.execute(
            sa.select(Reaction).where(
                Reaction.entry_id == entry_id,
                Reaction.person_id == person_id,
                Reaction.emoji == emoji,
            )
        ).scalar_one_or_none()
        if existing is not None:
            # A tombstoned row becomes live again on restore, so it competes for the cap
            # just like a brand-new row would — skipping this check here would let a
            # full-then-clear-then-refill-then-restore sequence push a person past
            # MAX_PER_PERSON. A live row short-circuits past this: `restore` is already a
            # no-op on it, and its `is not None` guard is what stops that no-op from marking
            # the object dirty and burning a rev (see sync/revision.py).
            was_tombstoned = existing.deleted_at is not None
            if was_tombstoned and _live_count(session, person_id, entry_id) >= MAX_PER_PERSON:
                raise TooManyReactionsError("That's plenty of reactions for one memory.")
            restore(existing)
            session.commit()
            return existing

        if _live_count(session, person_id, entry_id) >= MAX_PER_PERSON:
            raise TooManyReactionsError("That's plenty of reactions for one memory.")

        reaction = Reaction(
            id=reaction_id or new_id(),
            entry_id=entry_id,
            person_id=person_id,
            emoji=emoji,
        )
        session.add(reaction)
        session.commit()
        logger.info("Person %s reacted to entry %s", person_id, entry_id)
        return reaction


def clear_reaction(session: Session, person_id: str, entry_id: str, emoji: str) -> Reaction | None:
    """Take `emoji` back off `entry_id`. Returns the tombstoned row, or None if there was none.

    Keyed on the triple rather than on a row id, for the same reason `set_reaction` is: the
    client that queued this may have minted a different id than the row that actually exists.

    Soft delete, never a hard one (CLAUDE.md). The tombstone is also what the client's mirror
    needs in order to forget the row.
    """
    if not is_emoji(emoji):
        raise InvalidEmojiError("Please pick an emoji.")
    _reachable_entry(session, person_id, entry_id)

    reaction = session.execute(
        sa.select(Reaction).where(
            Reaction.entry_id == entry_id,
            Reaction.person_id == person_id,
            Reaction.emoji == emoji,
            Reaction.deleted_at.is_(None),
        )
    ).scalar_one_or_none()
    if reaction is None:
        return None
    soft_delete(reaction)
    session.commit()
    return reaction


def list_for_entry(session: Session, person_id: str, entry_id: str) -> list[Reaction]:
    """Every live reaction on one entry, oldest first — for a caller who may read that entry.

    Goes through `get_entry` rather than `_reachable_entry`: *reading* the reactions on your
    own memory is the entire point of the feature, even though leaving one is not.

    Deliberately unbounded: bounded per parent row. One entry collects reactions from the
    handful of people who can read it, one row per (person, emoji), and `set_reaction` upserts
    rather than appends.
    """
    journals.get_entry(session, person_id, entry_id)
    return list(
        session.execute(
            sa.select(Reaction)
            .where(Reaction.entry_id == entry_id, Reaction.deleted_at.is_(None))
            .order_by(Reaction.created_at, Reaction.id)
        ).scalars()
    )
