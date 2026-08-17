"""Reactions service: setting, clearing, listing, and all guards.

Uses `db_session` (a real migrated session with the rev-stamping listener) and the shared
`factories`. Every domain rule and exception carries its own test here.
"""

import pytest
import sqlalchemy as sa
from factories import make_audience, make_entry, make_grant, make_journal, make_person
from sqlalchemy.orm import Session

from evertold.journals.service import ForbiddenError, NotFoundError
from evertold.models import EntryStatus, Visibility
from evertold.reactions import service
from evertold.sync.revision import soft_delete


def _journaler_and_journal(session: Session) -> tuple[object, object]:
    """Build a journaler person and their journal."""
    journaler = make_person(session, name="Journaler")
    journal = make_journal(session, journaler, title="Journal")
    return journaler, journal


def _journaler_journal_and_viewer(session: Session) -> tuple[object, object, object]:
    """Build a journaler, their journal, a viewer with a grant, and in the default audience."""
    journaler, journal = _journaler_and_journal(session)
    viewer = make_person(session, name="Viewer")
    make_grant(session, journal, viewer)
    make_audience(session, journal, [viewer], name="Default", default=True)
    return journaler, journal, viewer


def test_set_reaction_creates_a_row(db_session: Session) -> None:
    """A new reaction creates a live Reaction row."""
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry = make_entry(
        db_session, journal, status=EntryStatus.published, visibility=Visibility.standing
    )

    reaction = service.set_reaction(db_session, viewer.id, entry.id, "❤️")

    assert reaction.entry_id == entry.id
    assert reaction.person_id == viewer.id
    assert reaction.emoji == "❤️"
    assert reaction.deleted_at is None
    assert reaction.rev > 0


def test_set_reaction_honours_a_client_id(db_session: Session) -> None:
    """set_reaction(reaction_id=...) uses the supplied id if the row doesn't exist."""
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry = make_entry(db_session, journal)
    client_id = "client-reac-001"

    reaction = service.set_reaction(db_session, viewer.id, entry.id, "❤️", reaction_id=client_id)

    assert reaction.id == client_id


def test_set_reaction_is_idempotent(db_session: Session) -> None:
    """Calling set_reaction twice with the same triple returns the same row untouched."""
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry = make_entry(db_session, journal)

    first = service.set_reaction(db_session, viewer.id, entry.id, "❤️")
    rev_after_first = first.rev
    second = service.set_reaction(db_session, viewer.id, entry.id, "❤️")

    assert second.id == first.id
    assert second.rev == rev_after_first


def test_set_reaction_restores_a_cleared_one(db_session: Session) -> None:
    """set_reaction on a cleared emoji restores the row (same id, deleted_at=None)."""
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry = make_entry(db_session, journal)

    first = service.set_reaction(db_session, viewer.id, entry.id, "❤️")
    cleared = service.clear_reaction(db_session, viewer.id, entry.id, "❤️")
    assert cleared.deleted_at is not None
    rev_after_clear = cleared.rev

    restored = service.set_reaction(db_session, viewer.id, entry.id, "❤️")

    assert restored.id == first.id
    assert restored.deleted_at is None
    assert restored.rev > rev_after_clear


def test_many_emoji_per_person_allowed(db_session: Session) -> None:
    """One viewer may send multiple distinct emoji on one entry."""
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry = make_entry(db_session, journal)

    service.set_reaction(db_session, viewer.id, entry.id, "❤️")
    service.set_reaction(db_session, viewer.id, entry.id, "🫂")

    reactions = service.list_for_entry(db_session, viewer.id, entry.id)
    assert len(reactions) == 2
    emojis = {r.emoji for r in reactions}
    assert emojis == {"❤️", "🫂"}


def test_reaction_cap(db_session: Session) -> None:
    """After MAX_PER_PERSON (12) live reactions, a 13th distinct emoji is rejected."""
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry = make_entry(db_session, journal)

    emoji_list = ["❤️", "🫂", "😊", "😮", "👏", "🎉", "🎊", "🎈", "🎁", "⭐", "🌟", "✨"]
    for emoji in emoji_list:
        service.set_reaction(db_session, viewer.id, entry.id, emoji)

    with pytest.raises(service.TooManyReactionsError):
        service.set_reaction(db_session, viewer.id, entry.id, "🎵")

    # Exactly 12 live reactions remain.
    reactions = service.list_for_entry(db_session, viewer.id, entry.id)
    assert len(reactions) == 12


def test_cap_counts_live_only(db_session: Session) -> None:
    """Cleared reactions don't count toward the cap."""
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry = make_entry(db_session, journal)

    emoji_list = ["❤️", "🫂", "😊", "😮", "👏", "🎉", "🎊", "🎈", "🎁", "⭐", "🌟", "✨"]
    for emoji in emoji_list:
        service.set_reaction(db_session, viewer.id, entry.id, emoji)

    # Clear the first one.
    service.clear_reaction(db_session, viewer.id, entry.id, "❤️")

    # Now adding a 13th should succeed (12 live + 1 cleared = 13 total, but only 12 live).
    service.set_reaction(db_session, viewer.id, entry.id, "🎵")
    reactions = service.list_for_entry(db_session, viewer.id, entry.id)
    assert len(reactions) == 12


def test_text_reaction_rejected(db_session: Session) -> None:
    """set_reaction with non-emoji text raises InvalidEmojiError."""
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry = make_entry(db_session, journal)

    with pytest.raises(service.InvalidEmojiError):
        service.set_reaction(db_session, viewer.id, entry.id, "nice!")

    # No reaction row was created.
    reactions = service.list_for_entry(db_session, viewer.id, entry.id)
    assert len(reactions) == 0


def test_journaler_cannot_react_to_own_entry(db_session: Session) -> None:
    """The journal's writer (journaler) may not react to their own entries."""
    journaler, journal = _journaler_and_journal(db_session)
    entry = make_entry(db_session, journal)

    with pytest.raises(ForbiddenError):
        service.set_reaction(db_session, journaler.id, entry.id, "❤️")

    reactions = service.list_for_entry(db_session, journaler.id, entry.id)
    assert len(reactions) == 0


def test_stranger_cannot_react(db_session: Session) -> None:
    """A person with no grant on the journal raises NotFoundError (not Forbidden)."""
    journaler, journal = _journaler_and_journal(db_session)
    entry = make_entry(db_session, journal)
    stranger = make_person(db_session, name="Stranger")

    with pytest.raises(NotFoundError):
        service.set_reaction(db_session, stranger.id, entry.id, "❤️")


def test_cannot_react_to_a_private_entry(db_session: Session) -> None:
    """An entry with visibility=private is not visible even to granted viewers."""
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry = make_entry(db_session, journal, visibility=Visibility.private)

    with pytest.raises(NotFoundError):
        service.set_reaction(db_session, viewer.id, entry.id, "❤️")


def test_cannot_react_to_a_draft(db_session: Session) -> None:
    """A draft entry is not visible even to granted viewers."""
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry = make_entry(db_session, journal, status=EntryStatus.draft)

    with pytest.raises(NotFoundError):
        service.set_reaction(db_session, viewer.id, entry.id, "❤️")


def test_cannot_react_to_a_trashed_entry(db_session: Session) -> None:
    """A soft-deleted (trashed) entry is not visible."""
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry = make_entry(db_session, journal)

    # Soft-delete the entry.
    soft_delete(entry)
    db_session.commit()

    with pytest.raises(NotFoundError):
        service.set_reaction(db_session, viewer.id, entry.id, "❤️")


def test_clear_returns_none_when_nothing_to_clear(db_session: Session) -> None:
    """clear_reaction on an emoji never sent returns None."""
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry = make_entry(db_session, journal)

    result = service.clear_reaction(db_session, viewer.id, entry.id, "❤️")

    assert result is None


def test_clear_tombstones_and_bumps_rev(db_session: Session) -> None:
    """clear_reaction soft-deletes the row and increases rev."""
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry = make_entry(db_session, journal)

    reaction = service.set_reaction(db_session, viewer.id, entry.id, "❤️")
    rev_before_clear = reaction.rev

    cleared = service.clear_reaction(db_session, viewer.id, entry.id, "❤️")

    assert cleared.deleted_at is not None
    assert cleared.rev > rev_before_clear


def test_list_for_entry_excludes_cleared(db_session: Session) -> None:
    """Only live reactions are returned; cleared ones are excluded."""
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry = make_entry(db_session, journal)

    service.set_reaction(db_session, viewer.id, entry.id, "❤️")
    service.set_reaction(db_session, viewer.id, entry.id, "🫂")
    service.clear_reaction(db_session, viewer.id, entry.id, "❤️")

    reactions = service.list_for_entry(db_session, viewer.id, entry.id)
    assert len(reactions) == 1
    assert reactions[0].emoji == "🫂"


def test_list_for_entry_is_oldest_first(db_session: Session) -> None:
    """Reactions are ordered by created_at, then id."""
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry = make_entry(db_session, journal)

    first = service.set_reaction(db_session, viewer.id, entry.id, "❤️")
    second = service.set_reaction(db_session, viewer.id, entry.id, "🫂")
    third = service.set_reaction(db_session, viewer.id, entry.id, "😊")

    reactions = service.list_for_entry(db_session, viewer.id, entry.id)

    assert reactions[0].id == first.id
    assert reactions[1].id == second.id
    assert reactions[2].id == third.id


def test_journaler_may_list_own_entry_reactions(db_session: Session) -> None:
    """The writer may list reactions on their own entry (though they cannot send one)."""
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry = make_entry(db_session, journal)

    service.set_reaction(db_session, viewer.id, entry.id, "❤️")

    # Journaler reads their own entry's reactions.
    reactions = service.list_for_entry(db_session, journaler.id, entry.id)
    assert len(reactions) == 1
    assert reactions[0].emoji == "❤️"


def test_list_for_entry_refuses_a_stranger(db_session: Session) -> None:
    """A person with no grant raises NotFoundError when listing reactions."""
    journaler, journal = _journaler_and_journal(db_session)
    entry = make_entry(db_session, journal)
    stranger = make_person(db_session, name="Stranger")

    with pytest.raises(NotFoundError):
        service.list_for_entry(db_session, stranger.id, entry.id)


def test_journaler_cannot_react_to_own_draft_entry(db_session: Session) -> None:
    """A draft is visible to its own journaler (unlike a viewer), so the guard order matters:
    the journaler must get ForbiddenError (self-react), never NotFoundError, on their own
    draft — NotFoundError here would be a existence leak in the other direction (implying
    the entry itself is unreachable, when actually it's the self-react rule that fires).
    """
    journaler, journal = _journaler_and_journal(db_session)
    entry = make_entry(db_session, journal, status=EntryStatus.draft)

    with pytest.raises(ForbiddenError):
        service.set_reaction(db_session, journaler.id, entry.id, "❤️")


def test_journaler_cannot_react_to_own_private_entry(db_session: Session) -> None:
    """Same guard-order check as the draft case, for visibility=private."""
    journaler, journal = _journaler_and_journal(db_session)
    entry = make_entry(db_session, journal, visibility=Visibility.private)

    with pytest.raises(ForbiddenError):
        service.set_reaction(db_session, journaler.id, entry.id, "❤️")


def test_stranger_cannot_clear(db_session: Session) -> None:
    """A person with no grant raises NotFoundError from clear_reaction too, mirroring
    set_reaction's stranger guard (not previously covered — only set_reaction's stranger
    path had a test)."""
    journaler, journal = _journaler_and_journal(db_session)
    entry = make_entry(db_session, journal)
    stranger = make_person(db_session, name="Stranger")

    with pytest.raises(NotFoundError):
        service.clear_reaction(db_session, stranger.id, entry.id, "❤️")


def test_journaler_cannot_clear_own_entry(db_session: Session) -> None:
    """clear_reaction runs the same self-react guard as set_reaction, so a journaler who
    (somehow) held a reaction on their own entry still can't clear it themselves."""
    journaler, journal = _journaler_and_journal(db_session)
    entry = make_entry(db_session, journal)

    with pytest.raises(ForbiddenError):
        service.clear_reaction(db_session, journaler.id, entry.id, "❤️")


def test_restoring_a_tombstoned_reaction_bypasses_the_cap(db_session: Session) -> None:
    """BUG: restoring a previously-cleared reaction does not go through the MAX_PER_PERSON
    check at all, because `set_reaction` takes the `existing is not None` early-return branch
    for *any* existing row (live or tombstoned) before the cap is ever counted. That lets a
    person end up with 13 live reactions: fill the cap, clear one *different* emoji that was
    never sent (so it never occupied a tombstoned row)... actually the simplest repro is:
    fill to the cap with 12 distinct emoji, clear one of them (11 live), send a 13th distinct
    emoji to fill back up to 12 live, then restore the cleared one — the restore path skips
    the live-count check entirely and pushes the person to 13 live reactions.

    This assertion documents the *correct* behavior (the cap should still apply to a restore)
    and is expected to fail against the current implementation.
    """
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry = make_entry(db_session, journal)

    twelve = ["❤️", "🫂", "😊", "😮", "👏", "🎉", "🎊", "🎈", "🎁", "⭐", "🌟", "✨"]
    for emoji in twelve:
        service.set_reaction(db_session, viewer.id, entry.id, emoji)

    # Clear one, refill with a brand-new 13th distinct emoji: back to 12 live, 1 tombstoned.
    service.clear_reaction(db_session, viewer.id, entry.id, "❤️")
    service.set_reaction(db_session, viewer.id, entry.id, "🎵")

    # Restoring the tombstoned "❤️" should be refused — it would make 13 live reactions.
    with pytest.raises(service.TooManyReactionsError):
        service.set_reaction(db_session, viewer.id, entry.id, "❤️")

    reactions = service.list_for_entry(db_session, viewer.id, entry.id)
    assert len(reactions) == 12


def test_reaction_id_collision_across_unrelated_triples(db_session: Session) -> None:
    """A client-supplied `reaction_id` is only checked for collision against the (entry,
    person, emoji) triple it's being set on — never against the global `id` primary key.
    Two unrelated triples sharing the same client-minted id therefore fail at the database
    with an IntegrityError instead of a clean domain error, rather than being validated by
    the service layer. This documents that gap rather than asserting it should not happen
    (client ids are UUIDs in practice, so real-world collision is effectively impossible;
    this is a defense-in-depth gap, not a live security issue).
    """
    journaler, journal, viewer = _journaler_journal_and_viewer(db_session)
    entry_one = make_entry(db_session, journal)
    entry_two = make_entry(db_session, journal)
    shared_id = "client-minted-id-reused"

    service.set_reaction(db_session, viewer.id, entry_one.id, "❤️", reaction_id=shared_id)

    with pytest.raises(sa.exc.IntegrityError):
        service.set_reaction(db_session, viewer.id, entry_two.id, "🫂", reaction_id=shared_id)
