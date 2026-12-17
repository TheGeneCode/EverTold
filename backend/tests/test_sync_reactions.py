"""Sync pull/push for reactions: the reaction arm of the four-way rev-merged pull, the
`set` push verb, and the visibility partition that piggybacks on the entry's own —
phase-03 of entry-reactions (plans/entry-reactions/strategy-entry-reactions.md)."""

import threading
from dataclasses import dataclass

import pytest
from factories import (
    login_as,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_life_fact,
    make_person,
    make_prompt,
    share_entry,
)
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold import db as db_module
from evertold.models import (
    Audience,
    AudienceMember,
    Entry,
    EntryStatus,
    Grant,
    GrantRole,
    Journal,
    Person,
    PromptSource,
    Reaction,
    Visibility,
)
from evertold.models.base import new_id
from evertold.reactions import service as reactions_service


@dataclass
class Fixture:
    journaler: Person
    journal: Journal
    audience: Audience
    entry: Entry


@pytest.fixture
def owned(client: TestClient, app_db: Session) -> Fixture:
    """A journaler signed in on `client`, with one journal, its default audience (initially
    empty), and one published, standing entry."""
    journaler = make_person(app_db, name="journaler")
    journal = make_journal(app_db, journaler)
    audience = make_audience(app_db, journal, [], name="family", default=True)
    entry = make_entry(
        app_db, journal, status=EntryStatus.published, visibility=Visibility.standing
    )
    login_as(client, app_db, journaler)
    return Fixture(journaler=journaler, journal=journal, audience=audience, entry=entry)


def _add_viewer(app_db: Session, journal: Journal, audience: Audience, viewer: Person) -> None:
    """Grant + default-audience membership: what a `standing` entry's visibility needs (the
    same two-step `test_reactions_api.py`'s `_family` uses)."""
    make_grant(app_db, journal, viewer, role=GrantRole.viewer)
    app_db.add(AudienceMember(audience_id=audience.id, person_id=viewer.id))
    app_db.commit()


def _pull(client: TestClient, **body: object) -> dict:
    response = client.post("/api/sync/pull", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _op(entity: str, action: str, entity_id: str, **extra: object) -> dict:
    """One push op with a fresh idempotency key unless the test pins its own."""
    return {"op_id": new_id(), "entity": entity, "action": action, "entity_id": entity_id, **extra}


def _push(client: TestClient, *ops: dict) -> list[dict]:
    response = client.post("/api/sync/push", json={"ops": list(ops)})
    assert response.status_code == 200, response.text
    return response.json()["results"]


def _reaction_payload(entry_id: str, emoji: str = "❤️", on: bool = True) -> dict:
    return {"entry_id": entry_id, "emoji": emoji, "on": on}


_TWELVE_EMOJI = ["❤️", "🫂", "😊", "😮", "👏", "🎉", "🎊", "🎈", "🎁", "⭐", "🌟", "✨"]


# --------------------------------------------------------------------------- pull


def test_pull_carries_a_reaction(client: TestClient, app_db: Session, owned: Fixture) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    reaction = reactions_service.set_reaction(app_db, viewer.id, owned.entry.id, "❤️")

    page = _pull(client, cursor=0)

    assert [row["id"] for row in page["reactions"]] == [reaction.id]
    assert page["reactions"][0]["label"] == "a heart"


def test_pull_carries_the_reactors_own_row(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    reaction = reactions_service.set_reaction(app_db, viewer.id, owned.entry.id, "❤️")

    login_as(client, app_db, viewer)
    page = _pull(client, cursor=0)

    assert [row["id"] for row in page["reactions"]] == [reaction.id]


def test_cleared_reaction_pulls_as_a_tombstone(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    reaction = reactions_service.set_reaction(app_db, viewer.id, owned.entry.id, "❤️")
    caught_up = _pull(client, cursor=0)
    reactions_service.clear_reaction(app_db, viewer.id, owned.entry.id, "❤️")

    page = _pull(client, cursor=caught_up["new_cursor"])

    assert page["reactions"] == []
    assert [row["id"] for row in page["reaction_tombstones"]] == [reaction.id]


def test_reaction_on_an_invisible_entry_is_a_tombstone(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    onlooker = make_person(app_db, name="w")
    make_grant(app_db, owned.journal, onlooker, role=GrantRole.viewer)
    custom_entry = make_entry(
        app_db, owned.journal, status=EntryStatus.published, visibility=Visibility.custom
    )
    share_entry(app_db, custom_entry, person=viewer)
    reaction = reactions_service.set_reaction(app_db, viewer.id, custom_entry.id, "❤️")

    login_as(client, app_db, onlooker)
    page = _pull(client, cursor=0)

    assert reaction.id not in [row["id"] for row in page["reactions"]]
    assert reaction.id in [row["id"] for row in page["reaction_tombstones"]]


def test_revoked_grant_withdraws_reactions(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    reactions_service.set_reaction(app_db, viewer.id, owned.entry.id, "❤️")

    grant = app_db.execute(
        select(Grant).where(Grant.journal_id == owned.journal.id, Grant.person_id == viewer.id)
    ).scalar_one()
    app_db.delete(grant)
    app_db.commit()

    login_as(client, app_db, viewer)
    page = _pull(client, cursor=0)

    assert page["entries"] == []
    assert page["reactions"] == []


def test_reaction_outside_reachable_journals_never_appears(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    stranger = make_person(app_db, name="stranger")
    stranger_journal = make_journal(app_db, stranger)
    stranger_entry = make_entry(
        app_db, stranger_journal, status=EntryStatus.published, visibility=Visibility.standing
    )
    reaction = Reaction(entry_id=stranger_entry.id, person_id=stranger.id, emoji="❤️")
    app_db.add(reaction)
    app_db.commit()

    page = _pull(client, cursor=0)

    reaction_ids = {row["id"] for row in page["reactions"]}
    tombstone_ids = {row["id"] for row in page["reaction_tombstones"]}
    assert reaction.id not in reaction_ids
    assert reaction.id not in tombstone_ids


def test_cursor_never_skips_a_reaction(client: TestClient, app_db: Session, owned: Fixture) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    created: set[str] = set()
    for _ in range(5):
        entry = make_entry(
            app_db, owned.journal, status=EntryStatus.published, visibility=Visibility.standing
        )
        reaction = reactions_service.set_reaction(app_db, viewer.id, entry.id, "❤️")
        created.add(reaction.id)

    seen: set[str] = set()
    cursor = 0
    for _ in range(30):  # bounded so a paging bug fails the test instead of hanging it
        page = _pull(client, cursor=cursor, limit=3)
        seen.update(row["id"] for row in page["reactions"])
        cursor = page["new_cursor"]
        if not page["has_more"]:
            break

    assert seen == created


def test_pull_merges_four_tables_in_rev_order(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    entry = make_entry(
        app_db, owned.journal, status=EntryStatus.published, visibility=Visibility.standing
    )
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)
    fact = make_life_fact(app_db, owned.journal, name="Ruth")
    reaction = reactions_service.set_reaction(app_db, viewer.id, entry.id, "❤️")

    page = _pull(client, cursor=0)

    all_revs = [owned.entry.rev, entry.rev, prompt.rev, fact.rev, reaction.rev]
    assert page["new_cursor"] == max(all_revs)


# --------------------------------------------------------------------------- push: set


def test_push_set_applies(client: TestClient, app_db: Session, owned: Fixture) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)

    [result] = _push(
        client, _op("reaction", "set", new_id(), payload=_reaction_payload(owned.entry.id))
    )

    assert result["status"] == "applied"
    assert result["reaction"]["emoji"] == "❤️"
    assert result["reaction"]["entry_id"] == owned.entry.id
    row = app_db.execute(
        select(Reaction).where(Reaction.id == result["reaction"]["id"])
    ).scalar_one()
    assert row.deleted_at is None


def test_push_set_honours_the_client_id(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)
    client_id = new_id()

    [result] = _push(
        client, _op("reaction", "set", client_id, payload=_reaction_payload(owned.entry.id))
    )

    assert result["status"] == "applied"
    assert result["reaction"]["id"] == client_id


def test_push_set_returns_the_existing_row_id(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    existing = reactions_service.set_reaction(app_db, viewer.id, owned.entry.id, "❤️")
    login_as(client, app_db, viewer)
    other_client_id = new_id()

    [result] = _push(
        client,
        _op("reaction", "set", other_client_id, payload=_reaction_payload(owned.entry.id)),
    )

    assert result["status"] == "applied"
    assert result["reaction"]["id"] == existing.id
    assert result["reaction"]["id"] != other_client_id


def test_push_set_off_clears(client: TestClient, app_db: Session, owned: Fixture) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)
    _push(client, _op("reaction", "set", new_id(), payload=_reaction_payload(owned.entry.id)))

    [result] = _push(
        client,
        _op("reaction", "set", new_id(), payload=_reaction_payload(owned.entry.id, on=False)),
    )

    assert result["status"] == "applied"
    assert result["reaction"]["deleted_at"] is not None


def test_push_set_off_with_nothing_is_applied_with_no_row(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)

    [result] = _push(
        client,
        _op("reaction", "set", new_id(), payload=_reaction_payload(owned.entry.id, on=False)),
    )

    assert result["status"] == "applied"
    assert result["reaction"] is None


def test_push_replay_is_idempotent(client: TestClient, app_db: Session, owned: Fixture) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)
    op = _op("reaction", "set", new_id(), payload=_reaction_payload(owned.entry.id))

    [first] = _push(client, op)
    [second] = _push(client, op)

    assert first["status"] == "applied"
    assert second["status"] == "duplicate"
    assert second["reaction"]["id"] == first["reaction"]["id"]
    assert second["reaction"]["rev"] == first["reaction"]["rev"]
    rows = (
        app_db.execute(select(Reaction).where(Reaction.entry_id == owned.entry.id)).scalars().all()
    )
    assert len(rows) == 1


# --------------------------------------------------------------------------- push: guards


def test_push_text_emoji_is_rejected(client: TestClient, app_db: Session, owned: Fixture) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)

    results = _push(
        client,
        _op(
            "reaction",
            "set",
            new_id(),
            payload=_reaction_payload(owned.entry.id, emoji="lovely"),
        ),
        _op("reaction", "set", new_id(), payload=_reaction_payload(owned.entry.id, emoji="🎉")),
    )

    assert results[0]["status"] == "rejected"
    assert results[1]["status"] == "applied"


def test_push_non_bool_on_is_rejected(client: TestClient, app_db: Session, owned: Fixture) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)

    [result] = _push(
        client,
        _op(
            "reaction",
            "set",
            new_id(),
            payload={"entry_id": owned.entry.id, "emoji": "❤️", "on": "false"},
        ),
    )

    assert result["status"] == "rejected"
    rows = (
        app_db.execute(select(Reaction).where(Reaction.entry_id == owned.entry.id)).scalars().all()
    )
    assert rows == []


def test_push_missing_entry_id_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)

    [result] = _push(client, _op("reaction", "set", new_id(), payload={"emoji": "❤️", "on": True}))

    assert result["status"] == "rejected"
    assert result["detail"]


def test_push_by_a_stranger_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    stranger = make_person(app_db, name="stranger")
    login_as(client, app_db, stranger)

    [result] = _push(
        client, _op("reaction", "set", new_id(), payload=_reaction_payload(owned.entry.id))
    )

    assert result["status"] == "rejected"
    rows = (
        app_db.execute(select(Reaction).where(Reaction.entry_id == owned.entry.id)).scalars().all()
    )
    assert rows == []


def test_push_by_the_journaler_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    [result] = _push(
        client, _op("reaction", "set", new_id(), payload=_reaction_payload(owned.entry.id))
    )

    assert result["status"] == "rejected"
    rows = (
        app_db.execute(select(Reaction).where(Reaction.entry_id == owned.entry.id)).scalars().all()
    )
    assert rows == []


def test_push_over_the_cap_is_rejected(client: TestClient, app_db: Session, owned: Fixture) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)
    for emoji in _TWELVE_EMOJI:
        payload = _reaction_payload(owned.entry.id, emoji=emoji)
        [result] = _push(client, _op("reaction", "set", new_id(), payload=payload))
        assert result["status"] == "applied"

    [result] = _push(
        client,
        _op("reaction", "set", new_id(), payload=_reaction_payload(owned.entry.id, emoji="🎵")),
    )

    assert result["status"] == "rejected"
    rows = (
        app_db.execute(
            select(Reaction).where(
                Reaction.entry_id == owned.entry.id, Reaction.deleted_at.is_(None)
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 12


def test_illegal_verb_for_reaction_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    reaction = reactions_service.set_reaction(app_db, viewer.id, owned.entry.id, "❤️")
    login_as(client, app_db, viewer)

    [result] = _push(client, _op("reaction", "trash", reaction.id))

    assert result["status"] == "rejected"


def test_set_is_illegal_for_other_entities(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    [result] = _push(client, _op("entry", "set", owned.entry.id))

    assert result["status"] == "rejected"


# --------------------------------------------------------------------------- pull: union visibility


def test_pull_page_with_no_reactions_returns_empty_reaction_lists(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """No reaction exists anywhere yet -- `checked_entry_ids` degrades to just the page's own
    entry ids, and the reaction arm must come back empty rather than choke on an empty
    `page_reactions`."""
    page = _pull(client, cursor=0)

    assert [row["id"] for row in page["entries"]] == [owned.entry.id]
    assert page["reactions"] == []
    assert page["reaction_tombstones"] == []


def test_reaction_on_entry_not_in_this_page_is_still_visible(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """`checked_entry_ids` must widen past `page_entries`: the entry was already paged past
    on an earlier pull (its rev is <= this page's cursor), so it never appears in *this*
    page's `page_entries` at all -- only its id, via the reaction. The union query still has
    to resolve it correctly rather than default to "not in page_entries means invisible"."""
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)
    caught_up = _pull(client, cursor=0)
    assert [row["id"] for row in caught_up["entries"]] == [owned.entry.id]

    reaction = reactions_service.set_reaction(app_db, viewer.id, owned.entry.id, "❤️")
    page = _pull(client, cursor=caught_up["new_cursor"])

    assert page["entries"] == []
    assert [row["id"] for row in page["reactions"]] == [reaction.id]
    assert page["reaction_tombstones"] == []


def test_reaction_tombstoned_correctly_when_entrys_own_row_already_paged_past(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Same setup as above, but the grant is revoked before the reaction's page is pulled --
    the invisible-entry case must still tombstone the reaction (no leak) even though the
    entry itself is not part of this page's own `page_entries`.

    Narrows the entry's *audience* membership rather than revoking the grant outright: a
    revoked grant drops the journal from `_reachable_journal_ids` entirely, so the reaction
    row would never even be fetched by `pull`'s join -- that's the (already-covered) empty-
    page case in `test_revoked_grant_withdraws_reactions`, not the union-visibility path this
    test targets. Removing the audience membership keeps the grant (so the journal, and thus
    the reaction row, stays reachable) while still making `visible_entry_filter` exclude the
    entry -- the same mechanism `test_reaction_on_an_invisible_entry_is_a_tombstone` uses.
    """
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)
    caught_up = _pull(client, cursor=0)
    reaction = reactions_service.set_reaction(app_db, viewer.id, owned.entry.id, "❤️")

    membership = app_db.execute(
        select(AudienceMember).where(
            AudienceMember.audience_id == owned.audience.id,
            AudienceMember.person_id == viewer.id,
        )
    ).scalar_one()
    app_db.delete(membership)
    app_db.commit()

    page = _pull(client, cursor=caught_up["new_cursor"])

    assert page["entries"] == []
    assert page["reactions"] == []
    assert [row["id"] for row in page["reaction_tombstones"]] == [reaction.id]


def test_pull_reactions_cursor_beyond_all_revs_is_empty(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """A cursor past every rev in the system -- the early `if not page:` return -- must hand
    back every list empty and echo the cursor unchanged, not just an empty `reactions` list."""
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    reactions_service.set_reaction(app_db, viewer.id, owned.entry.id, "❤️")

    page = _pull(client, cursor=1_000_000)

    assert page == {
        "entries": [],
        "prompts": [],
        "facts": [],
        "reactions": [],
        "entry_tombstones": [],
        "prompt_tombstones": [],
        "fact_tombstones": [],
        "reaction_tombstones": [],
        "new_cursor": 1_000_000,
        "has_more": False,
        "journal_ids": [owned.journal.id],
        "resync": False,
        "resync_rev": 0,
    }


# --------------------------------------------------------------------------- pull: kind-boundary


def test_pull_reaction_kind_boundary_page_cuts_are_exact(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Reaction analogue of test_sync_prompts.py's `test_pull_kind_boundary_page_cuts_are_exact`
    -- every page boundary, at every limit from 1 up to the full row count, must land on an
    entry/reaction kind transition without dropping or duplicating a row."""
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    entry1 = make_entry(
        app_db, owned.journal, status=EntryStatus.published, visibility=Visibility.standing
    )
    reaction1 = reactions_service.set_reaction(app_db, viewer.id, entry1.id, "❤️")
    entry2 = make_entry(
        app_db, owned.journal, status=EntryStatus.published, visibility=Visibility.standing
    )
    reaction2 = reactions_service.set_reaction(app_db, viewer.id, entry2.id, "🎉")
    expected = [
        ("entry", owned.entry.id),
        ("entry", entry1.id),
        ("reaction", reaction1.id),
        ("entry", entry2.id),
        ("reaction", reaction2.id),
    ]

    login_as(client, app_db, viewer)
    for limit in (1, 2, 3, 4, 5):
        cursor = 0
        seen: list[tuple[int, str, str]] = []
        for _ in range(20):  # bounded so a stuck cursor fails the test instead of hanging it
            page = _pull(client, cursor=cursor, limit=limit)
            seen.extend((row["rev"], "entry", row["id"]) for row in page["entries"])
            seen.extend((row["rev"], "reaction", row["id"]) for row in page["reactions"])
            cursor = page["new_cursor"]
            if not page["has_more"]:
                break
        seen.sort()  # rev is a single global counter (unique per row), so this is total order
        assert [(kind, row_id) for _, kind, row_id in seen] == expected, f"limit={limit}"


# --------------------------------------------------------------------------- push: cap + replay


def test_push_restore_past_cap_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Sync-push analogue of
    test_reactions_api.py::test_post_restore_past_cap_is_409_over_http -- a `set` op that
    restores a tombstoned reaction must hit the same `MAX_PER_PERSON` guard as a fresh
    insert, not a bare `restore()` that bypasses it."""
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)
    for emoji in _TWELVE_EMOJI:
        [result] = _push(
            client,
            _op(
                "reaction", "set", new_id(), payload=_reaction_payload(owned.entry.id, emoji=emoji)
            ),
        )
        assert result["status"] == "applied"
    # Clear one, then refill the twelfth slot with a fresh emoji so the cleared reaction is
    # no longer occupying a live slot when we try to restore it back past the cap.
    _push(
        client,
        _op(
            "reaction",
            "set",
            new_id(),
            payload=_reaction_payload(owned.entry.id, emoji=_TWELVE_EMOJI[0], on=False),
        ),
    )
    _push(
        client,
        _op("reaction", "set", new_id(), payload=_reaction_payload(owned.entry.id, emoji="🎵")),
    )

    [result] = _push(
        client,
        _op(
            "reaction",
            "set",
            new_id(),
            payload=_reaction_payload(owned.entry.id, emoji=_TWELVE_EMOJI[0], on=True),
        ),
    )

    assert result["status"] == "rejected"
    rows = (
        app_db.execute(
            select(Reaction).where(
                Reaction.entry_id == owned.entry.id, Reaction.deleted_at.is_(None)
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 12


def test_replay_with_different_payload_echoes_the_second_payloads_triple(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Pins current behavior (handoff risk #5): `_visible_reaction_or_none`'s replay lookup
    is keyed on *this* push's payload triple, not on what the op_id actually applied the
    first time. A conforming client never varies an op_id's payload across retries, so
    nothing exercises this in practice -- but nothing guards against it either. If the
    payload did vary, the echoed reaction can belong to a completely different triple than
    the one the op_id originally applied."""
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)
    op_id = new_id()
    [first] = _push(
        client,
        _op(
            "reaction",
            "set",
            new_id(),
            op_id=op_id,
            payload=_reaction_payload(owned.entry.id, emoji="❤️"),
        ),
    )
    other = reactions_service.set_reaction(app_db, viewer.id, owned.entry.id, "🎉")

    [second] = _push(
        client,
        _op(
            "reaction",
            "set",
            new_id(),
            op_id=op_id,
            payload=_reaction_payload(owned.entry.id, emoji="🎉"),
        ),
    )

    assert first["status"] == "applied"
    assert second["status"] == "duplicate"
    assert second["reaction"]["id"] == other.id
    assert second["reaction"]["id"] != first["reaction"]["id"]


# --------------------------------------------------------------------------- push: entity_id hint


def test_push_set_with_entity_id_colliding_an_unrelated_reactions_row_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Every other entity's `create` verb (`_apply_one`'s entry/prompt/fact branches) checks
    `session.get(Model, op.entity_id)` before ever constructing a new row, so a colliding id
    becomes a graceful `duplicate`/`rejected` rather than reaching the DB constraint.
    `_apply_reaction_op` mirrors that guard: an id that already names an unrelated
    (different-triple) reaction is rejected before `set_reaction` is ever called, instead of
    hitting `ix_reaction_entry_person_emoji`'s PK collision directly."""
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    existing = reactions_service.set_reaction(app_db, viewer.id, owned.entry.id, "❤️")
    login_as(client, app_db, viewer)

    [result] = _push(
        client,
        _op(
            "reaction",
            "set",
            existing.id,
            payload=_reaction_payload(owned.entry.id, emoji="🎉"),
        ),
    )

    assert result["status"] == "rejected"
    rows = (
        app_db.execute(select(Reaction).where(Reaction.entry_id == owned.entry.id)).scalars().all()
    )
    assert [row.emoji for row in rows] == ["❤️"]


def test_set_reaction_concurrent_new_triple_does_not_race(db_session: Session) -> None:
    """Regression for the check-then-insert gap `_reaction_lock` closes
    (`reactions/service.py`), the same family as `test_prompt_fanout.py`'s
    `test_compose_fanout_concurrent_calls_can_collide_on_position` and
    `prompts.service.ensure_offered`'s `_journal_offer_lock`: two of this person's own
    devices setting the identical (entry_id, person_id, emoji) triple for the first time,
    each minting its own offline id, must both come back `applied` holding the *same*
    winning row -- never a raw `IntegrityError` from the UNIQUE index outrunning the lock.
    """
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    viewer = make_person(db_session, name="viewer")
    make_grant(db_session, journal, viewer, role=GrantRole.viewer)
    make_audience(db_session, journal, [viewer], name="family", default=True)
    entry = make_entry(
        db_session, journal, status=EntryStatus.published, visibility=Visibility.standing
    )
    entry_id, viewer_id = entry.id, viewer.id

    outcomes: dict[str, Reaction | BaseException] = {}

    def run(label: str, reaction_id: str) -> None:
        try:
            with db_module.session_scope() as session:
                outcomes[label] = reactions_service.set_reaction(
                    session, viewer_id, entry_id, "❤️", reaction_id=reaction_id
                )
        except BaseException as error:  # noqa: BLE001 -- surfaced across a thread boundary
            outcomes[label] = error

    id_a, id_b = new_id(), new_id()
    thread_a = threading.Thread(target=run, args=("a", id_a))
    thread_b = threading.Thread(target=run, args=("b", id_b))
    thread_a.start()
    thread_b.start()
    thread_a.join(timeout=10)
    thread_b.join(timeout=10)

    results = list(outcomes.values())
    successes = [row for row in results if isinstance(row, Reaction)]
    errors = [row for row in results if isinstance(row, BaseException)]
    assert not errors, f"expected no errors, got {results!r}"
    assert len(successes) == 2
    assert successes[0].id == successes[1].id

    db_session.expire_all()
    rows = (
        db_session.execute(
            select(Reaction).where(Reaction.entry_id == entry_id, Reaction.person_id == viewer_id)
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1


# --------------------------------------------------------------------------- push: payload bounds


def test_push_missing_emoji_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)

    [result] = _push(
        client, _op("reaction", "set", new_id(), payload={"entry_id": owned.entry.id, "on": True})
    )

    assert result["status"] == "rejected"


def test_push_empty_string_emoji_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)

    [result] = _push(
        client,
        _op("reaction", "set", new_id(), payload=_reaction_payload(owned.entry.id, emoji="")),
    )

    assert result["status"] == "rejected"


def test_push_non_string_entry_id_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)

    [result] = _push(
        client,
        _op("reaction", "set", new_id(), payload={"entry_id": 12345, "emoji": "❤️", "on": True}),
    )

    assert result["status"] == "rejected"


def test_push_non_string_emoji_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)

    [result] = _push(
        client,
        _op(
            "reaction",
            "set",
            new_id(),
            payload={"entry_id": owned.entry.id, "emoji": ["❤️"], "on": True},
        ),
    )

    assert result["status"] == "rejected"


def test_push_omitted_on_defaults_to_true(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)

    [result] = _push(
        client,
        _op("reaction", "set", new_id(), payload={"entry_id": owned.entry.id, "emoji": "❤️"}),
    )

    assert result["status"] == "applied"
    assert result["reaction"]["deleted_at"] is None


def test_push_on_null_is_rejected(client: TestClient, app_db: Session, owned: Fixture) -> None:
    """`on` omitted defaults to True (see above); `on` explicitly null must NOT be silently
    coerced to that same default -- it is a value the client sent, not an absent key."""
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)

    [result] = _push(
        client,
        _op(
            "reaction",
            "set",
            new_id(),
            payload={"entry_id": owned.entry.id, "emoji": "❤️", "on": None},
        ),
    )

    assert result["status"] == "rejected"
    rows = (
        app_db.execute(select(Reaction).where(Reaction.entry_id == owned.entry.id)).scalars().all()
    )
    assert rows == []


def test_push_on_as_int_is_rejected(client: TestClient, app_db: Session, owned: Fixture) -> None:
    """`1`/`0` are not `bool` in Python's type system even though `bool` subclasses `int` --
    confirms the reaction path doesn't fall into the same trap `_coerce_fact`'s year fields
    have to guard against explicitly."""
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)

    [result] = _push(
        client,
        _op(
            "reaction", "set", new_id(), payload={"entry_id": owned.entry.id, "emoji": "❤️", "on": 1}
        ),
    )

    assert result["status"] == "rejected"


def test_push_nonexistent_entry_id_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    _add_viewer(app_db, owned.journal, owned.audience, viewer)
    login_as(client, app_db, viewer)

    [result] = _push(client, _op("reaction", "set", new_id(), payload=_reaction_payload(new_id())))

    assert result["status"] == "rejected"
