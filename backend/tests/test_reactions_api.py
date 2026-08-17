"""Reactions over HTTP: the REST surface phase 1's service sits behind.

The service already carries every domain rule (`test_reactions_service.py`); this file proves
the router wires it up without adding or dropping a guard, and that the global `_ERROR_MAP`
(`main.py`) maps its exceptions to the right status codes. The existence-oracle shape matters
here too: a stranger and a private/draft entry must both come back 404 with nothing about the
entry in the body, exactly like `test_viewer_asks.py`.
"""

from dataclasses import dataclass

from factories import login_as, make_audience, make_entry, make_grant, make_journal, make_person
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold.models import (
    AudienceMember,
    Entry,
    EntryStatus,
    Grant,
    GrantRole,
    Journal,
    Person,
    Visibility,
)
from evertold.models.base import utcnow


@dataclass
class Family:
    """Mary writes; Ruth is a granted viewer; Eve is a stranger. `entry_id` is Mary's
    published, standing entry -- visible to Ruth, reactable by Ruth, not by Mary."""

    mary: Person
    ruth: Person
    eve: Person
    journal_id: str
    entry_id: str


def _family(session: Session) -> Family:
    mary = make_person(session, name="Mary")
    ruth = make_person(session, name="Ruth")
    eve = make_person(session, name="Eve")
    journal = make_journal(session, mary, title="Mary's journal")
    make_audience(session, journal, [ruth], name="family", default=True)
    make_grant(session, journal, ruth, role=GrantRole.viewer)
    entry = make_entry(
        session, journal, status=EntryStatus.published, visibility=Visibility.standing
    )
    return Family(mary=mary, ruth=ruth, eve=eve, journal_id=journal.id, entry_id=entry.id)


def _journal(session: Session, journal_id: str) -> Journal:
    journal = session.get(Journal, journal_id)
    assert journal is not None
    return journal


def _react(client: TestClient, entry_id: str, emoji: str, on: bool = True):
    return client.post(f"/api/entries/{entry_id}/reactions", json={"emoji": emoji, "on": on})


def _list_reactions(client: TestClient, entry_id: str):
    return client.get(f"/api/entries/{entry_id}/reactions")


_TWELVE_EMOJI = ["❤️", "🫂", "😊", "😮", "👏", "🎉", "🎊", "🎈", "🎁", "⭐", "🌟", "✨"]


# --- Setting a reaction ----------------------------------------------------------------------


def test_post_reaction_creates_it(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _react(client, fam.entry_id, "❤️")

    assert response.status_code == 200
    body = response.json()
    assert body["emoji"] == "❤️"
    assert body["label"] == "a heart"
    assert body["person_display_name"] == "Ruth"


def test_post_reaction_is_idempotent(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    first = _react(client, fam.entry_id, "❤️")
    second = _react(client, fam.entry_id, "❤️")

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    assert first.json()["rev"] == second.json()["rev"]


def test_post_off_clears_it(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    _react(client, fam.entry_id, "❤️", True)

    response = _react(client, fam.entry_id, "❤️", False)

    assert response.status_code == 200
    body = response.json()
    assert body is not None
    assert body["deleted_at"] is not None


def test_post_off_with_nothing_to_clear(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _react(client, fam.entry_id, "❤️", False)

    assert response.status_code == 200
    assert response.json() is None


def test_post_off_then_on_restores(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    first = _react(client, fam.entry_id, "❤️", True).json()
    _react(client, fam.entry_id, "❤️", False)

    restored = _react(client, fam.entry_id, "❤️", True)

    assert restored.status_code == 200
    assert restored.json()["id"] == first["id"]
    assert restored.json()["deleted_at"] is None


def test_post_text_is_422(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _react(client, fam.entry_id, "lovely story")

    assert response.status_code == 422
    assert _list_reactions(client, fam.entry_id).json() == []


def test_post_emoji_plus_text_is_422(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _react(client, fam.entry_id, "❤️ lovely")

    assert response.status_code == 422
    assert _list_reactions(client, fam.entry_id).json() == []


def test_post_thirteenth_is_409(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    for emoji in _TWELVE_EMOJI:
        assert _react(client, fam.entry_id, emoji).status_code == 200

    response = _react(client, fam.entry_id, "🎵")

    assert response.status_code == 409
    assert len(_list_reactions(client, fam.entry_id).json()) == 12


def test_journaler_reacting_to_own_entry_is_403(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    response = _react(client, fam.entry_id, "❤️")

    assert response.status_code == 403


def test_stranger_reacting_is_404(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.eve)

    response = _react(client, fam.entry_id, "❤️")

    assert response.status_code == 404
    assert fam.entry_id not in response.text


def test_private_entry_is_404(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    private_entry = make_entry(
        app_db, _journal(app_db, fam.journal_id), visibility=Visibility.private
    )
    login_as(client, app_db, fam.ruth)

    response = _react(client, private_entry.id, "❤️")

    assert response.status_code == 404


def test_draft_entry_is_404(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    draft_entry = make_entry(app_db, _journal(app_db, fam.journal_id), status=EntryStatus.draft)
    login_as(client, app_db, fam.ruth)

    response = _react(client, draft_entry.id, "❤️")

    assert response.status_code == 404


def test_unauthenticated_is_401(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    client.cookies.clear()

    assert _react(client, fam.entry_id, "❤️").status_code == 401
    assert _list_reactions(client, fam.entry_id).status_code == 401


# --- Listing reactions -------------------------------------------------------------------


def test_get_reactions_lists_live_only(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    _react(client, fam.entry_id, "❤️")
    _react(client, fam.entry_id, "🫂")
    _react(client, fam.entry_id, "❤️", False)

    response = _list_reactions(client, fam.entry_id)

    assert response.status_code == 200
    items = response.json()
    assert len(items) == 1
    assert items[0]["emoji"] == "🫂"


def test_get_reactions_ordered_oldest_first(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    journal = _journal(app_db, fam.journal_id)
    seth = make_person(app_db, name="Seth")
    make_grant(app_db, journal, seth, role=GrantRole.viewer)
    # `standing` visibility needs default-audience membership, not just a grant
    # (`visible_entry_filter`'s `in_default_audience` leg) -- Ruth got this via `_family`.
    app_db.add(AudienceMember(audience_id=journal.default_audience_id, person_id=seth.id))
    app_db.commit()
    login_as(client, app_db, fam.ruth)
    first = _react(client, fam.entry_id, "❤️").json()
    second = _react(client, fam.entry_id, "🫂").json()
    login_as(client, app_db, seth)
    third = _react(client, fam.entry_id, "😊").json()

    items = _list_reactions(client, fam.entry_id).json()

    assert [item["id"] for item in items] == [first["id"], second["id"], third["id"]]


def test_journaler_can_get_own_entry_reactions(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    _react(client, fam.entry_id, "❤️")

    login_as(client, app_db, fam.mary)
    response = _list_reactions(client, fam.entry_id)

    assert response.status_code == 200
    assert len(response.json()) == 1


def test_get_reactions_for_unreachable_entry_is_404(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.eve)

    response = _list_reactions(client, fam.entry_id)

    assert response.status_code == 404


def test_get_reactions_after_grant_revoked_is_404(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    _react(client, fam.entry_id, "❤️")
    assert _list_reactions(client, fam.entry_id).status_code == 200

    grant = app_db.execute(
        select(Grant).where(Grant.journal_id == fam.journal_id, Grant.person_id == fam.ruth.id)
    ).scalar_one()
    app_db.delete(grant)
    app_db.commit()

    response = _list_reactions(client, fam.entry_id)

    assert response.status_code == 404


def test_label_is_null_for_unnameable(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _react(client, fam.entry_id, "👨‍👩‍👧")

    assert response.status_code == 200
    assert response.json()["label"] is None


# --- Trash asymmetry --------------------------------------------------------------------
#
# `visible_entry_filter` is deliberately asymmetric: a viewer never sees a tombstoned entry,
# while the Journaler still does (`journals/visibility.py`). The handoff flagged this pair as
# not yet exercised through the reactions routes specifically.


def test_react_to_trashed_entry_as_viewer_is_404(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    live_entry = app_db.get(Entry, fam.entry_id)
    assert live_entry is not None
    live_entry.deleted_at = utcnow()
    app_db.commit()
    login_as(client, app_db, fam.ruth)

    response = _react(client, fam.entry_id, "❤️")

    assert response.status_code == 404
    assert fam.entry_id not in response.text


def test_get_reactions_on_trashed_entry_as_viewer_is_404(
    client: TestClient, app_db: Session
) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    _react(client, fam.entry_id, "❤️")

    live_entry = app_db.get(Entry, fam.entry_id)
    assert live_entry is not None
    live_entry.deleted_at = utcnow()
    app_db.commit()

    response = _list_reactions(client, fam.entry_id)

    assert response.status_code == 404


def test_journaler_can_list_reactions_on_own_trashed_entry(
    client: TestClient, app_db: Session
) -> None:
    """The Journaler still sees a trashed entry (30-day restore window); reactions left on it
    before the trash stay listable by them even though a viewer is now locked out."""
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    _react(client, fam.entry_id, "❤️")

    live_entry = app_db.get(Entry, fam.entry_id)
    assert live_entry is not None
    live_entry.deleted_at = utcnow()
    app_db.commit()

    login_as(client, app_db, fam.mary)
    response = _list_reactions(client, fam.entry_id)

    assert response.status_code == 200
    assert len(response.json()) == 1

    login_as(client, app_db, fam.ruth)
    assert _list_reactions(client, fam.entry_id).status_code == 404


# --- Nonexistent entry id, as opposed to an unreachable one -----------------------------


def test_react_to_nonexistent_entry_id_is_404(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _react(client, "not-a-real-entry-id", "❤️")

    assert response.status_code == 404


def test_get_reactions_for_nonexistent_entry_id_is_404(
    client: TestClient, app_db: Session
) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _list_reactions(client, "not-a-real-entry-id")

    assert response.status_code == 404


# --- Pydantic-level 422 vs the domain-level `is_emoji` 422 -------------------------------
#
# `ReactionIn.emoji` has an outer `Field(min_length=1, max_length=64)` bound distinct from the
# real gate, `reactions.emoji.is_emoji` (which caps at `MAX_CODEPOINTS == 8`). Both return 422,
# but for different reasons and at different layers — worth pinning both boundaries so a future
# change to either does not silently swap which layer is doing the rejecting.


def test_post_empty_emoji_is_422(client: TestClient, app_db: Session) -> None:
    """Empty string fails Pydantic's `min_length=1` before `is_emoji` is ever called."""
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _react(client, fam.entry_id, "")

    assert response.status_code == 422
    assert _list_reactions(client, fam.entry_id).json() == []


def test_post_65_char_emoji_is_422_at_pydantic_layer(client: TestClient, app_db: Session) -> None:
    """65 chars overflows the outer `max_length=64` Pydantic bound."""
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _react(client, fam.entry_id, "a" * 65)

    assert response.status_code == 422
    assert _list_reactions(client, fam.entry_id).json() == []


def test_post_9_char_non_emoji_is_422_at_domain_layer(client: TestClient, app_db: Session) -> None:
    """9 non-emoji chars clears the Pydantic bound (<=64) but still fails `is_emoji`'s own
    `MAX_CODEPOINTS == 8` cap — the domain gate, not the wire-schema gate, must catch this."""
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _react(client, fam.entry_id, "a" * 9)

    assert response.status_code == 422
    assert _list_reactions(client, fam.entry_id).json() == []


# --- Restore-bypasses-cap, re-proven through the HTTP dispatch --------------------------


def test_post_restore_past_cap_is_409_over_http(client: TestClient, app_db: Session) -> None:
    """The phase-1 service fix (a tombstoned row restoring must still respect
    `MAX_PER_PERSON`) is covered at the service layer; this proves the router's `on=True`
    dispatch reaches the same guard rather than short-circuiting to a bare insert/restore."""
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    for emoji in _TWELVE_EMOJI:
        assert _react(client, fam.entry_id, emoji).status_code == 200
    # Clear one, filling the twelfth slot with a fresh reaction so the tombstoned one is no
    # longer occupying a live slot when we try to restore it back past the cap.
    assert _react(client, fam.entry_id, _TWELVE_EMOJI[0], False).status_code == 200
    assert _react(client, fam.entry_id, "🎵").status_code == 200

    response = _react(client, fam.entry_id, _TWELVE_EMOJI[0], True)

    assert response.status_code == 409
    assert len(_list_reactions(client, fam.entry_id).json()) == 12
