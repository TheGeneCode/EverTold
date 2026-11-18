"""Sync pull/push: cursor correctness, idempotency, and the conflict-copy rule."""

from dataclasses import dataclass

import pytest
from factories import (
    login_as,
    make_audience,
    make_grant,
    make_journal,
    make_person,
)
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from evertold.models import Attachment, Entry, Journal, Person
from evertold.models.base import new_id


@dataclass
class Fixture:
    journaler: Person
    journal: Journal


@pytest.fixture
def owned(client: TestClient, app_db: Session) -> Fixture:
    """A journaler signed in on `client`, with one journal."""
    journaler = make_person(app_db, name="journaler")
    journal = make_journal(app_db, journaler)
    login_as(client, app_db, journaler)
    return Fixture(journaler=journaler, journal=journal)


def _create(client: TestClient, journal_id: str, **body: object) -> dict:
    response = client.post(f"/api/journals/{journal_id}/entries", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _pull(client: TestClient, **body: object) -> dict:
    response = client.post("/api/sync/pull", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _op(action: str, entity_id: str, **extra: object) -> dict:
    """One push op with a fresh idempotency key unless the test pins its own."""
    return {"op_id": new_id(), "entity": "entry", "action": action, "entity_id": entity_id, **extra}


def _push(client: TestClient, *ops: dict) -> list[dict]:
    response = client.post("/api/sync/push", json={"ops": list(ops)})
    assert response.status_code == 200, response.text
    return response.json()["results"]


def _conflict_copies(session: Session, journal_id: str) -> int:
    session.rollback()
    return session.execute(
        select(func.count())
        .select_from(Entry)
        .where(Entry.journal_id == journal_id, Entry.conflict_of_entry_id.is_not(None))
    ).scalar_one()


# --------------------------------------------------------------------------- pull


def test_pull_from_zero_returns_all_the_journalers_entries(
    client: TestClient, owned: Fixture
) -> None:
    created = [_create(client, owned.journal.id, body=f"memory {n}") for n in range(3)]

    page = _pull(client, cursor=0)

    assert {entry["id"] for entry in page["entries"]} == {entry["id"] for entry in created}
    assert page["entry_tombstones"] == []
    assert page["new_cursor"] == max(entry["rev"] for entry in created)
    assert page["has_more"] is False


def test_pull_with_cursor_returns_only_newer_revs(client: TestClient, owned: Fixture) -> None:
    first = _create(client, owned.journal.id, body="one")
    _create(client, owned.journal.id, body="two")
    caught_up = _pull(client, cursor=0)

    client.patch(f"/api/entries/{first['id']}", json={"body": "one, edited"})
    page = _pull(client, cursor=caught_up["new_cursor"])

    assert [entry["id"] for entry in page["entries"]] == [first["id"]]
    assert page["new_cursor"] > caught_up["new_cursor"]


def test_pull_gives_the_journaler_their_own_trash_as_an_entry_not_a_tombstone(
    client: TestClient, owned: Fixture
) -> None:
    """The 30-day restore window only exists if the trash reaches the device.

    A tombstone means "drop this id from your mirror", so tombstoning the Journaler's own
    trash would be a hard delete on the client — the one thing CLAUDE.md forbids outright.
    `visible_entry_filter` already keeps a Journaler's trashed rows visible to them and hides
    them from every viewer, and `pull` now defers to it.
    """
    created = _create(client, owned.journal.id, body="regrettable")
    client.post(f"/api/entries/{created['id']}/trash")

    page = _pull(client, cursor=0)

    assert page["entry_tombstones"] == []
    [entry] = page["entries"]
    assert entry["id"] == created["id"]
    assert entry["deleted_at"] is not None


def test_pull_gives_a_viewer_a_tombstone_for_a_trashed_entry(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """The other half of the asymmetry: a viewer must lose a trashed entry from their mirror."""
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="family", default=True)
    created = _create(client, owned.journal.id, body="the orchard summer")
    client.post(f"/api/entries/{created['id']}/publish")

    login_as(client, app_db, viewer)
    seen = _pull(client, cursor=0)
    assert [entry["id"] for entry in seen["entries"]] == [created["id"]]

    login_as(client, app_db, owned.journaler)
    client.post(f"/api/entries/{created['id']}/trash")
    login_as(client, app_db, viewer)
    page = _pull(client, cursor=seen["new_cursor"])

    assert [tombstone["id"] for tombstone in page["entry_tombstones"]] == [created["id"]]
    assert page["entries"] == []


def test_pull_hides_another_journalers_entries_entirely(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Not even the id: a stranger's row must not surface as a tombstone either."""
    mine = _create(client, owned.journal.id, body="mine")
    stranger = make_person(app_db, name="stranger")
    stranger_journal = make_journal(app_db, stranger)
    login_as(client, app_db, stranger)
    theirs = _create(client, stranger_journal.id, body="theirs")

    their_page = _pull(client, cursor=0)
    login_as(client, app_db, owned.journaler)
    my_page = _pull(client, cursor=0)

    assert _ids(their_page) == {theirs["id"]}
    assert _ids(my_page) == {mine["id"]}


def _ids(page: dict) -> set[str]:
    """Every id the page names, in either list."""
    return {entry["id"] for entry in page["entries"]} | {
        tombstone["id"] for tombstone in page["entry_tombstones"]
    }


def test_pull_gives_a_viewer_a_tombstone_for_a_newly_private_entry(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="family", default=True)
    created = _create(client, owned.journal.id, body="the orchard summer")
    client.post(f"/api/entries/{created['id']}/publish")

    login_as(client, app_db, viewer)
    seen = _pull(client, cursor=0)
    assert [entry["id"] for entry in seen["entries"]] == [created["id"]]

    login_as(client, app_db, owned.journaler)
    client.put(f"/api/entries/{created['id']}/visibility", json={"visibility": "private"})
    login_as(client, app_db, viewer)
    response = client.post("/api/sync/pull", json={"cursor": seen["new_cursor"]})

    assert response.status_code == 200, response.text
    assert [tombstone["id"] for tombstone in response.json()["entry_tombstones"]] == [created["id"]]
    # A tombstone carries an id and a rev — never a word of the body it is withdrawing.
    assert "the orchard summer" not in response.text


def test_pull_paging_advances_without_skipping_a_rev(client: TestClient, owned: Fixture) -> None:
    created = {_create(client, owned.journal.id, body=f"memory {n}")["id"] for n in range(5)}

    seen: list[str] = []
    cursor = 0
    for _ in range(10):  # bounded so a paging bug fails the test instead of hanging it
        page = _pull(client, cursor=cursor, limit=2)
        seen.extend(entry["id"] for entry in page["entries"])
        cursor = page["new_cursor"]
        if not page["has_more"]:
            break

    assert set(seen) == created
    assert len(seen) == len(created)


def test_pull_on_an_exhausted_cursor_returns_it_unchanged(
    client: TestClient, owned: Fixture
) -> None:
    _create(client, owned.journal.id, body="only")
    caught_up = _pull(client, cursor=0)

    page = _pull(client, cursor=caught_up["new_cursor"])

    assert page["entries"] == []
    assert page["entry_tombstones"] == []
    assert page["new_cursor"] == caught_up["new_cursor"]
    assert page["has_more"] is False


def test_pull_requires_a_signed_in_person(client: TestClient) -> None:
    assert client.post("/api/sync/pull", json={"cursor": 0}).status_code == 401


# --------------------------------------------------------------------------- push


def test_push_create_uses_the_client_supplied_id(client: TestClient, owned: Fixture) -> None:
    entry_id = new_id()

    payload = {"journal_id": owned.journal.id, "body": "written offline"}

    [result] = _push(client, _op("create", entry_id, payload=payload))

    assert result["status"] == "applied"
    assert result["entry"]["id"] == entry_id
    fetched = client.get(f"/api/entries/{entry_id}")
    assert fetched.status_code == 200
    assert fetched.json()["body"] == "written offline"


def test_push_replaying_the_same_op_id_is_a_duplicate(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    op = _op("create", new_id(), payload={"journal_id": owned.journal.id, "body": "once"})

    [first] = _push(client, op)
    [second] = _push(client, op)

    assert first["status"] == "applied"
    assert second["status"] == "duplicate"
    app_db.rollback()
    count = app_db.execute(
        select(func.count()).select_from(Entry).where(Entry.journal_id == owned.journal.id)
    ).scalar_one()
    assert count == 1


def test_push_create_replayed_under_a_new_op_id_returns_the_same_row(
    client: TestClient, owned: Fixture
) -> None:
    """A lost response makes the client retry with a fresh op_id — still one memory."""
    entry_id = new_id()
    payload = {"journal_id": owned.journal.id, "body": "once"}

    [first] = _push(client, _op("create", entry_id, payload=payload))
    [second] = _push(client, _op("create", entry_id, payload=payload))

    assert second["status"] == "duplicate"
    assert second["entry"]["id"] == first["entry"]["id"]


def test_push_update_with_matching_base_rev_applies(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    created = _create(client, owned.journal.id, body="draft")

    [result] = _push(
        client,
        _op("update", created["id"], payload={"body": "edited"}, base_rev=created["rev"]),
    )

    assert result["status"] == "applied"
    assert result["entry"]["body"] == "edited"
    assert result["entry"]["rev"] > created["rev"]
    assert result["conflict_entry"] is None
    assert _conflict_copies(app_db, owned.journal.id) == 0


def test_push_update_with_stale_base_rev_makes_a_conflict_copy(
    client: TestClient, owned: Fixture
) -> None:
    created = _create(client, owned.journal.id, body="draft")
    server = client.patch(f"/api/entries/{created['id']}", json={"body": "typed on the iPad"})
    assert server.status_code == 200

    [result] = _push(
        client,
        _op(
            "update",
            created["id"],
            payload={"body": "typed on the phone, offline"},
            base_rev=created["rev"],
        ),
    )

    assert result["status"] == "conflict"
    # The winner is untouched — nothing in sync overwrites a body destructively.
    assert result["entry"]["body"] == "typed on the iPad"
    copy = result["conflict_entry"]
    assert copy["body"] == "typed on the phone, offline"
    assert copy["status"] == "draft"
    assert copy["visibility"] == "private"
    assert copy["conflict_of_entry_id"] == created["id"]


def test_push_update_with_null_base_rev_skips_the_conflict_check(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    created = _create(client, owned.journal.id, body="draft")
    client.patch(f"/api/entries/{created['id']}", json={"body": "moved on"})

    [result] = _push(client, _op("update", created["id"], payload={"body": "no base tracked"}))

    assert result["status"] == "applied"
    assert result["entry"]["body"] == "no base tracked"
    assert _conflict_copies(app_db, owned.journal.id) == 0


def test_push_conflict_copy_is_invisible_to_a_viewer(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="family", default=True)
    created = _create(client, owned.journal.id, body="draft")
    client.post(f"/api/entries/{created['id']}/publish")
    client.patch(f"/api/entries/{created['id']}", json={"body": "the published version"})
    [result] = _push(
        client,
        _op(
            "update",
            created["id"],
            payload={"body": "half-finished offline text"},
            base_rev=created["rev"],
        ),
    )
    copy_id = result["conflict_entry"]["id"]

    login_as(client, app_db, viewer)
    response = client.post("/api/sync/pull", json={"cursor": 0})

    assert response.status_code == 200, response.text
    assert copy_id not in {entry["id"] for entry in response.json()["entries"]}
    assert "half-finished offline text" not in response.text


def test_push_op_on_a_foreign_journal_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    stranger = make_person(app_db, name="stranger")
    stranger_journal = make_journal(app_db, stranger)
    login_as(client, app_db, stranger)
    theirs = _create(client, stranger_journal.id, body="not yours")

    login_as(client, app_db, owned.journaler)
    [result] = _push(client, _op("update", theirs["id"], payload={"body": "mine now"}))

    assert result["status"] == "rejected"
    assert result["detail"]
    login_as(client, app_db, stranger)
    assert client.get(f"/api/entries/{theirs['id']}").json()["body"] == "not yours"


def test_push_a_viewer_cannot_provoke_a_conflict_copy(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """A conflict copy is a write into the journaler's journal, so read access is not enough."""
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="family", default=True)
    created = _create(client, owned.journal.id, body="the orchard")
    client.post(f"/api/entries/{created['id']}/publish")

    login_as(client, app_db, viewer)
    [result] = _push(
        client,
        _op("update", created["id"], payload={"body": "not the viewer's to write"}, base_rev=1),
    )

    assert result["status"] == "rejected"
    assert _conflict_copies(app_db, owned.journal.id) == 0


def test_push_rejected_op_does_not_block_the_ops_behind_it(
    client: TestClient, owned: Fixture
) -> None:
    first_id, second_id = new_id(), new_id()

    results = _push(
        client,
        _op("create", first_id, payload={"journal_id": owned.journal.id, "body": "before"}),
        _op("update", new_id(), payload={"body": "no such entry"}),
        _op("create", second_id, payload={"journal_id": owned.journal.id, "body": "after"}),
    )

    assert [result["status"] for result in results] == ["applied", "rejected", "applied"]
    assert client.get(f"/api/entries/{first_id}").json()["body"] == "before"
    assert client.get(f"/api/entries/{second_id}").json()["body"] == "after"


def test_push_rejected_op_is_ledgered_and_not_retried(client: TestClient, owned: Fixture) -> None:
    op = _op("update", new_id(), payload={"body": "no such entry"})

    [first] = _push(client, op)
    [second] = _push(client, op)

    assert first["status"] == "rejected"
    assert second["status"] == "duplicate"


def test_push_trash_and_restore_round_trip(client: TestClient, owned: Fixture) -> None:
    created = _create(client, owned.journal.id, body="keep me")

    [trashed] = _push(client, _op("trash", created["id"]))
    [restored] = _push(client, _op("restore", created["id"]))

    assert trashed["status"] == "applied"
    assert trashed["entry"]["deleted_at"] is not None
    assert restored["status"] == "applied"
    assert restored["entry"]["deleted_at"] is None
    assert restored["entry"]["rev"] > trashed["entry"]["rev"] > created["rev"]


def test_push_empty_op_list_is_a_no_op(client: TestClient, owned: Fixture) -> None:
    response = client.post("/api/sync/push", json={"ops": []})

    assert response.status_code == 200
    assert response.json()["results"] == []


def test_push_requires_a_signed_in_person(client: TestClient) -> None:
    assert client.post("/api/sync/push", json={"ops": []}).status_code == 401


# --------------------------------------------------------- pull: schema boundaries


def test_pull_cursor_negative_is_rejected(client: TestClient, owned: Fixture) -> None:
    assert client.post("/api/sync/pull", json={"cursor": -1}).status_code == 422


def test_pull_limit_zero_is_rejected(client: TestClient, owned: Fixture) -> None:
    assert client.post("/api/sync/pull", json={"cursor": 0, "limit": 0}).status_code == 422


def test_pull_limit_above_max_is_rejected(client: TestClient, owned: Fixture) -> None:
    assert client.post("/api/sync/pull", json={"cursor": 0, "limit": 1001}).status_code == 422


def test_pull_limit_at_min_boundary_returns_one_row_at_a_time(
    client: TestClient, owned: Fixture
) -> None:
    _create(client, owned.journal.id, body="one")
    _create(client, owned.journal.id, body="two")

    page = _pull(client, cursor=0, limit=1)

    assert len(page["entries"]) == 1
    assert page["has_more"] is True


def test_pull_limit_at_max_boundary_is_accepted(client: TestClient, owned: Fixture) -> None:
    _create(client, owned.journal.id, body="only")

    page = _pull(client, cursor=0, limit=1000)

    assert len(page["entries"]) == 1
    assert page["has_more"] is False


def test_pull_cursor_far_beyond_max_rev_returns_empty_and_unchanged_cursor(
    client: TestClient, owned: Fixture
) -> None:
    _create(client, owned.journal.id, body="only")

    page = _pull(client, cursor=999999)

    assert page["entries"] == []
    assert page["entry_tombstones"] == []
    assert page["new_cursor"] == 999999
    assert page["has_more"] is False


# --------------------------------------------------------- pull: paging correctness


def test_pull_paging_with_limit_one_across_live_and_tombstoned_rows(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Driven from a viewer, because losing visibility is now the only way to earn a tombstone.

    The Journaler's own trash arrives as an ordinary entry — see
    `test_pull_gives_the_journaler_their_own_trash_as_an_entry_not_a_tombstone`.
    """
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="family", default=True)
    live = _create(client, owned.journal.id, body="stays")
    client.post(f"/api/entries/{live['id']}/publish")
    gone = _create(client, owned.journal.id, body="goes")
    client.post(f"/api/entries/{gone['id']}/publish")
    client.put(f"/api/entries/{gone['id']}/visibility", json={"visibility": "private"})
    login_as(client, app_db, viewer)

    seen_live: list[str] = []
    seen_gone: list[str] = []
    cursor = 0
    for _ in range(10):  # bounded so a paging bug fails the test instead of hanging it
        page = _pull(client, cursor=cursor, limit=1)
        seen_live.extend(entry["id"] for entry in page["entries"])
        seen_gone.extend(tombstone["id"] for tombstone in page["entry_tombstones"])
        cursor = page["new_cursor"]
        if not page["has_more"]:
            break

    assert seen_live == [live["id"]]
    assert seen_gone == [gone["id"]]


def test_pull_page_ending_on_a_tombstone_advances_the_cursor_to_its_rev(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="family", default=True)
    first = _create(client, owned.journal.id, body="one")
    client.post(f"/api/entries/{first['id']}/publish")
    second = _create(client, owned.journal.id, body="two")
    client.post(f"/api/entries/{second['id']}/publish")
    hidden = client.put(
        f"/api/entries/{second['id']}/visibility", json={"visibility": "private"}
    ).json()
    login_as(client, app_db, viewer)

    page = _pull(client, cursor=0, limit=2)

    assert page["has_more"] is False
    assert [entry["id"] for entry in page["entries"]] == [first["id"]]
    assert [tombstone["id"] for tombstone in page["entry_tombstones"]] == [second["id"]]
    assert page["new_cursor"] == hidden["rev"]


# --------------------------------------------------------- push: payload coercion


def test_push_create_with_null_body_is_rejected(client: TestClient, owned: Fixture) -> None:
    payload = {"journal_id": owned.journal.id, "body": None}
    [result] = _push(client, _op("create", new_id(), payload=payload))

    assert result["status"] == "rejected"
    assert result["detail"]


def test_push_create_with_body_as_a_number_is_rejected(client: TestClient, owned: Fixture) -> None:
    payload = {"journal_id": owned.journal.id, "body": 42}
    [result] = _push(client, _op("create", new_id(), payload=payload))

    assert result["status"] == "rejected"


def test_push_create_with_body_as_a_dict_is_rejected(client: TestClient, owned: Fixture) -> None:
    payload = {"journal_id": owned.journal.id, "body": {"x": 1}}
    [result] = _push(client, _op("create", new_id(), payload=payload))

    assert result["status"] == "rejected"


@pytest.mark.parametrize(
    "bad_value",
    ["", "1962-13-45", 19620401, True, ["1962-04-01"]],
    ids=["empty-string", "invalid-calendar-date", "int-not-str", "bool-not-str", "list-not-str"],
)
def test_push_update_with_unparseable_occurred_start_is_rejected(
    client: TestClient, owned: Fixture, bad_value: object
) -> None:
    created = _create(client, owned.journal.id, body="draft")

    [result] = _push(client, _op("update", created["id"], payload={"occurred_start": bad_value}))

    assert result["status"] == "rejected"
    assert result["detail"]
    fetched = client.get(f"/api/entries/{created['id']}")
    assert fetched.json()["occurred_start"] is None


@pytest.mark.parametrize(
    "bad_value",
    ["Exact", "century", None],
    ids=["wrong-case", "unknown-value", "null-not-nullable"],
)
def test_push_update_with_invalid_occurred_precision_is_rejected(
    client: TestClient, owned: Fixture, bad_value: object
) -> None:
    created = _create(client, owned.journal.id, body="draft")

    [result] = _push(
        client, _op("update", created["id"], payload={"occurred_precision": bad_value})
    )

    assert result["status"] == "rejected"


def test_push_update_with_title_null_is_allowed(client: TestClient, owned: Fixture) -> None:
    created = _create(client, owned.journal.id, title="original", body="draft")

    [result] = _push(client, _op("update", created["id"], payload={"title": None}))

    assert result["status"] == "applied"
    assert result["entry"]["title"] is None


def test_push_update_with_unknown_payload_key_is_ignored(
    client: TestClient, owned: Fixture
) -> None:
    created = _create(client, owned.journal.id, body="draft")

    [result] = _push(
        client, _op("update", created["id"], payload={"body": "changed", "not_a_field": "x"})
    )

    assert result["status"] == "applied"
    assert result["entry"]["body"] == "changed"


# --------------------------------------------------------- push: set_visibility


def test_push_set_visibility_custom_with_audience_and_person(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    audience = make_audience(app_db, owned.journal, [viewer], name="family")
    created = _create(client, owned.journal.id, body="draft")

    payload = {
        "visibility": "custom",
        "audience_ids": [audience.id],
        "person_ids": [viewer.id],
    }
    [result] = _push(client, _op("set_visibility", created["id"], payload=payload))

    assert result["status"] == "applied"
    assert result["entry"]["visibility"] == "custom"


def test_push_set_visibility_defaults_to_standing_when_payload_omits_visibility(
    client: TestClient, owned: Fixture
) -> None:
    created = _create(client, owned.journal.id, body="draft")
    client.put(f"/api/entries/{created['id']}/visibility", json={"visibility": "private"})

    [result] = _push(client, _op("set_visibility", created["id"], payload={}))

    assert result["status"] == "applied"
    assert result["entry"]["visibility"] == "standing"


def test_push_set_visibility_naming_a_foreign_journals_audience_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    stranger = make_person(app_db, name="stranger")
    stranger_journal = make_journal(app_db, stranger)
    foreign_audience = make_audience(app_db, stranger_journal, [stranger], name="not-yours")
    created = _create(client, owned.journal.id, body="draft")

    payload = {"visibility": "custom", "audience_ids": [foreign_audience.id]}
    [result] = _push(client, _op("set_visibility", created["id"], payload=payload))

    assert result["status"] == "rejected"


def test_push_set_visibility_with_audience_ids_not_a_list_is_rejected(
    client: TestClient, owned: Fixture
) -> None:
    created = _create(client, owned.journal.id, body="draft")

    payload = {"visibility": "custom", "audience_ids": "not-a-list"}
    [result] = _push(client, _op("set_visibility", created["id"], payload=payload))

    assert result["status"] == "rejected"


def test_push_set_visibility_with_person_ids_containing_non_string_items_is_rejected(
    client: TestClient, owned: Fixture
) -> None:
    created = _create(client, owned.journal.id, body="draft")

    payload = {"visibility": "custom", "person_ids": [123]}
    [result] = _push(client, _op("set_visibility", created["id"], payload=payload))

    assert result["status"] == "rejected"


# --------------------------------------------------------- push: idempotency & the ledger


def test_push_same_op_id_twice_within_one_batch_is_applied_then_duplicate(
    client: TestClient, owned: Fixture
) -> None:
    entry_id = new_id()
    op = _op("create", entry_id, payload={"journal_id": owned.journal.id, "body": "once"})

    results = _push(client, op, op)

    assert [result["status"] for result in results] == ["applied", "duplicate"]
    assert results[0]["entry"]["id"] == results[1]["entry"]["id"] == entry_id


def test_push_two_creates_same_entity_id_in_one_batch_second_is_duplicate(
    client: TestClient, owned: Fixture
) -> None:
    entity_id = new_id()
    first = _op("create", entity_id, payload={"journal_id": owned.journal.id, "body": "first"})
    second = _op("create", entity_id, payload={"journal_id": owned.journal.id, "body": "second"})

    results = _push(client, first, second)

    assert results[0]["status"] == "applied"
    assert results[1]["status"] == "duplicate"
    assert results[1]["entry"]["body"] == "first"


def test_push_two_updates_same_entity_in_one_batch_the_second_conflicts(
    client: TestClient, owned: Fixture
) -> None:
    """Ops apply in order within a batch: the first update's rev bump makes the second op's
    base_rev — computed against the same pre-batch snapshot — genuinely stale."""
    created = _create(client, owned.journal.id, body="draft")
    first = _op("update", created["id"], payload={"body": "from phone"}, base_rev=created["rev"])
    second = _op("update", created["id"], payload={"body": "from ipad"}, base_rev=created["rev"])

    results = _push(client, first, second)

    assert results[0]["status"] == "applied"
    assert results[1]["status"] == "conflict"
    assert results[1]["entry"]["body"] == "from phone"
    assert results[1]["conflict_entry"]["body"] == "from ipad"


def test_push_create_colliding_with_a_trashed_entry_is_a_duplicate_not_an_error(
    client: TestClient, owned: Fixture
) -> None:
    created = _create(client, owned.journal.id, body="original")
    client.post(f"/api/entries/{created['id']}/trash")

    payload = {"journal_id": owned.journal.id, "body": "resurrect?"}
    [result] = _push(client, _op("create", created["id"], payload=payload))

    assert result["status"] == "duplicate"
    assert result["entry"]["body"] == "original"
    assert result["entry"]["deleted_at"] is not None


def test_push_create_colliding_with_an_invisible_foreign_entry_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    stranger = make_person(app_db, name="stranger")
    stranger_journal = make_journal(app_db, stranger)
    login_as(client, app_db, stranger)
    theirs = _create(client, stranger_journal.id, body="not yours")

    login_as(client, app_db, owned.journaler)
    payload = {"journal_id": owned.journal.id, "body": "steal?"}
    [result] = _push(client, _op("create", theirs["id"], payload=payload))

    assert result["status"] == "rejected"
    login_as(client, app_db, stranger)
    assert client.get(f"/api/entries/{theirs['id']}").json()["body"] == "not yours"


def test_push_exactly_200_ops_all_apply(client: TestClient, owned: Fixture) -> None:
    ops = [
        _op("create", new_id(), payload={"journal_id": owned.journal.id, "body": f"memory {n}"})
        for n in range(200)
    ]

    results = _push(client, *ops)

    assert [result["status"] for result in results] == ["applied"] * 200


def test_push_201_ops_is_rejected_at_the_envelope(client: TestClient, owned: Fixture) -> None:
    ops = [
        _op("create", new_id(), payload={"journal_id": owned.journal.id, "body": f"memory {n}"})
        for n in range(201)
    ]

    response = client.post("/api/sync/push", json={"ops": ops})

    assert response.status_code == 422


# --------------------------------------------------------- push: the conflict path


def test_push_update_base_rev_zero_conflicts(client: TestClient, owned: Fixture) -> None:
    created = _create(client, owned.journal.id, body="draft")

    [result] = _push(client, _op("update", created["id"], payload={"body": "edited"}, base_rev=0))

    assert result["status"] == "conflict"


def test_push_update_negative_base_rev_conflicts(client: TestClient, owned: Fixture) -> None:
    created = _create(client, owned.journal.id, body="draft")

    [result] = _push(client, _op("update", created["id"], payload={"body": "edited"}, base_rev=-1))

    assert result["status"] == "conflict"


def test_push_update_base_rev_ahead_of_server_conflicts(client: TestClient, owned: Fixture) -> None:
    created = _create(client, owned.journal.id, body="draft")

    [result] = _push(
        client,
        _op("update", created["id"], payload={"body": "edited"}, base_rev=created["rev"] + 999),
    )

    assert result["status"] == "conflict"


def test_push_update_stale_base_rev_with_empty_payload_copies_current_fields(
    client: TestClient, owned: Fixture
) -> None:
    """An update op that changes nothing still forks a conflict copy if base_rev is stale —
    the copy carries the entry's *current* server field values, not blanks."""
    created = _create(client, owned.journal.id, title="t", body="original body")
    client.patch(f"/api/entries/{created['id']}", json={"body": "moved on"})

    [result] = _push(client, _op("update", created["id"], payload={}, base_rev=created["rev"]))

    assert result["status"] == "conflict"
    copy = result["conflict_entry"]
    assert copy["body"] == "moved on"
    assert copy["title"] == "t"


def test_push_conflict_on_an_already_conflicted_copy_chains_to_a_new_copy(
    client: TestClient, owned: Fixture
) -> None:
    created = _create(client, owned.journal.id, body="draft")
    client.patch(f"/api/entries/{created['id']}", json={"body": "server wins"})
    [first] = _push(
        client, _op("update", created["id"], payload={"body": "loses"}, base_rev=created["rev"])
    )
    copy_id = first["conflict_entry"]["id"]
    copy_rev = first["conflict_entry"]["rev"]
    client.patch(f"/api/entries/{copy_id}", json={"body": "copy edited on the server"})

    [second] = _push(
        client,
        _op("update", copy_id, payload={"body": "another device's edit"}, base_rev=copy_rev),
    )

    assert second["status"] == "conflict"
    assert second["conflict_entry"]["conflict_of_entry_id"] == copy_id


def test_pull_viewer_gets_no_tombstone_for_conflict_copy(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """BACKLOG #37: a conflict copy is a draft, so it never sat in a Viewer's mirror and its
    id must not surface even as a tombstone. The cursor still moves past it."""
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="family", default=True)
    created = _create(client, owned.journal.id, body="draft")
    client.post(f"/api/entries/{created['id']}/publish")
    client.patch(f"/api/entries/{created['id']}", json={"body": "published text"})
    [result] = _push(
        client,
        _op("update", created["id"], payload={"body": "half-finished"}, base_rev=created["rev"]),
    )
    copy = result["conflict_entry"]

    login_as(client, app_db, viewer)
    page = _pull(client, cursor=0)

    assert copy["id"] not in {entry["id"] for entry in page["entries"]}
    assert copy["id"] not in {tombstone["id"] for tombstone in page["entry_tombstones"]}
    assert "half-finished" not in str(page)
    assert page["new_cursor"] >= copy["rev"]


def test_pull_viewer_gets_no_tombstone_for_private_draft(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="family", default=True)
    draft = _create(client, owned.journal.id, body="not ready")
    client.patch(f"/api/entries/{draft['id']}", json={"body": "still not ready"})

    login_as(client, app_db, viewer)
    page = _pull(client, cursor=0)

    assert page["entries"] == []
    assert page["entry_tombstones"] == []
    assert page["new_cursor"] >= draft["rev"]


# --------------------------------------------------------- push: authorization


@pytest.mark.parametrize("action", ["publish", "trash", "restore"])
def test_push_lifecycle_action_by_a_viewer_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture, action: str
) -> None:
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="family", default=True)
    created = _create(client, owned.journal.id, body="draft")
    client.post(f"/api/entries/{created['id']}/publish")

    login_as(client, app_db, viewer)
    [result] = _push(client, _op(action, created["id"]))

    assert result["status"] == "rejected"


def test_push_set_visibility_by_a_viewer_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="family", default=True)
    created = _create(client, owned.journal.id, body="draft")
    client.post(f"/api/entries/{created['id']}/publish")

    login_as(client, app_db, viewer)
    payload = {"visibility": "standing"}
    [result] = _push(client, _op("set_visibility", created["id"], payload=payload))

    assert result["status"] == "rejected"


def test_push_create_by_a_total_stranger_in_someone_elses_journal_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    stranger = make_person(app_db, name="stranger")
    login_as(client, app_db, stranger)

    payload = {"journal_id": owned.journal.id, "body": "not my journal"}
    [result] = _push(client, _op("create", new_id(), payload=payload))

    assert result["status"] == "rejected"


@pytest.mark.parametrize(
    ("action", "payload"),
    [
        ("update", {"body": "after trash"}),
        ("publish", {}),
        ("set_visibility", {"visibility": "standing"}),
    ],
)
def test_push_action_against_a_trashed_entry_is_rejected_not_a_crash(
    client: TestClient, owned: Fixture, action: str, payload: dict
) -> None:
    created = _create(client, owned.journal.id, body="draft")
    client.post(f"/api/entries/{created['id']}/trash")

    [result] = _push(client, _op(action, created["id"], payload=payload))

    assert result["status"] == "rejected"
    assert result["detail"]


# --------------------------------------------------------- push: envelope schema boundaries


@pytest.mark.parametrize(
    "bad_op",
    [
        {"op_id": new_id(), "entity": "life_fact", "action": "create", "entity_id": new_id()},
        {"op_id": new_id(), "entity": "entry", "action": "delete", "entity_id": new_id()},
        {
            "op_id": new_id(),
            "entity": "entry",
            "action": "create",
            "entity_id": new_id(),
            "payload": ["not", "a", "dict"],
        },
        {"op_id": "x" * 37, "entity": "entry", "action": "create", "entity_id": new_id()},
        {"op_id": new_id(), "entity": "entry", "action": "create", "entity_id": "x" * 37},
        {"op_id": "", "entity": "entry", "action": "create", "entity_id": new_id()},
    ],
    ids=[
        "unknown-entity",
        "unknown-action",
        "payload-not-an-object",
        "op_id-over-max-length",
        "entity_id-over-max-length",
        "op_id-empty",
    ],
)
def test_push_malformed_op_is_rejected_at_the_envelope(
    client: TestClient, owned: Fixture, bad_op: dict
) -> None:
    response = client.post("/api/sync/push", json={"ops": [bad_op]})

    assert response.status_code == 422


# --------------------------------------------- pull: share-list changes on a custom entry


def _share(client: TestClient, entry_id: str, *person_ids: str) -> None:
    """Set an entry `custom`, shared with exactly these people."""
    response = client.put(
        f"/api/entries/{entry_id}/visibility",
        json={"visibility": "custom", "person_ids": list(person_ids)},
    )
    assert response.status_code == 200, response.text


def test_pull_gives_a_viewer_an_entry_widened_to_them_without_the_visibility_changing(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Adding somebody to a `custom` share is a visibility change, even though the column
    does not move: `pull` pages by `rev`, so the entry has to be re-stamped or the person it
    was just shared with is never told."""
    asker = make_person(app_db, name="asker")
    make_grant(app_db, owned.journal, asker)
    widened_to = make_person(app_db, name="widened-to")
    make_grant(app_db, owned.journal, widened_to)
    created = _create(client, owned.journal.id, body="the orchard summer")
    client.post(f"/api/entries/{created['id']}/publish")
    _share(client, created["id"], asker.id)

    login_as(client, app_db, widened_to)
    seen = _pull(client, cursor=0)
    assert seen["entries"] == []

    login_as(client, app_db, owned.journaler)
    _share(client, created["id"], asker.id, widened_to.id)
    login_as(client, app_db, widened_to)
    page = _pull(client, cursor=seen["new_cursor"])

    assert [entry["id"] for entry in page["entries"]] == [created["id"]]
    assert page["entry_tombstones"] == []


def test_pull_withdraws_an_entry_a_viewer_is_dropped_from_without_the_visibility_changing(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """The safety twin: taking somebody off a `custom` share must tombstone the entry out of
    their mirror on the next pull, exactly as narrowing to `private` does."""
    asker = make_person(app_db, name="asker")
    make_grant(app_db, owned.journal, asker)
    dropped = make_person(app_db, name="dropped")
    make_grant(app_db, owned.journal, dropped)
    created = _create(client, owned.journal.id, body="the orchard summer")
    client.post(f"/api/entries/{created['id']}/publish")
    _share(client, created["id"], asker.id, dropped.id)

    login_as(client, app_db, dropped)
    seen = _pull(client, cursor=0)
    assert [entry["id"] for entry in seen["entries"]] == [created["id"]]

    login_as(client, app_db, owned.journaler)
    _share(client, created["id"], asker.id)
    login_as(client, app_db, dropped)
    page = _pull(client, cursor=seen["new_cursor"])

    assert [tombstone["id"] for tombstone in page["entry_tombstones"]] == [created["id"]]
    assert page["entries"] == []


def test_setting_the_same_share_list_again_burns_no_rev(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """A replayed outbox op must stay a no-op: an unchanged audience is not a change, and
    burning a rev for it would push a no-op row to every client (`test_noop_flush_burns_no_rev`)."""
    asker = make_person(app_db, name="asker")
    make_grant(app_db, owned.journal, asker)
    created = _create(client, owned.journal.id, body="the orchard summer")
    _share(client, created["id"], asker.id)
    settled = _pull(client, cursor=0)["new_cursor"]

    _share(client, created["id"], asker.id)

    assert _pull(client, cursor=settled)["entries"] == []


# --------------------------------------------------------- pull: attachments


def test_pull_entry_carries_attachments(client: TestClient, owned: Fixture) -> None:
    """An entry with attachments includes them in the pull page, ordered by position."""
    entry = _create(client, owned.journal.id, body="memory with photos")
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 20

    # Upload two attachments
    for i in range(2):
        response = client.post(
            f"/api/entries/{entry['id']}/attachments",
            files={"file": (f"photo{i}.jpg", jpeg, "image/jpeg")},
        )
        assert response.status_code == 201

    page = _pull(client, cursor=0)

    [pulled_entry] = page["entries"]
    assert len(pulled_entry["attachments"]) == 2
    # Verify ordered by position
    assert pulled_entry["attachments"][0]["position"] == 0
    assert pulled_entry["attachments"][1]["position"] == 1


def test_pull_omits_trashed_attachment(client: TestClient, owned: Fixture) -> None:
    """Trashing an attachment removes it from the entry's attachments array."""
    entry = _create(client, owned.journal.id, body="photo gallery")
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 20

    resp1 = client.post(
        f"/api/entries/{entry['id']}/attachments",
        files={"file": ("p1.jpg", jpeg, "image/jpeg")},
    )
    att1_id = resp1.json()["id"]
    resp2 = client.post(
        f"/api/entries/{entry['id']}/attachments",
        files={"file": ("p2.jpg", jpeg, "image/jpeg")},
    )
    assert resp2.status_code == 201

    # Trash the first attachment
    client.post(f"/api/attachments/{att1_id}/trash")

    page = _pull(client, cursor=0)

    [pulled_entry] = page["entries"]
    assert len(pulled_entry["attachments"]) == 1
    assert "attachment_tombstones" not in page


def test_attachment_write_moves_entry_rev_past_cursor(client: TestClient, owned: Fixture) -> None:
    """Adding an attachment to an entry moves the entry's rev, so it appears in the next pull."""
    entry = _create(client, owned.journal.id, body="will add photo")
    caught_up = _pull(client, cursor=0)

    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 20
    client.post(
        f"/api/entries/{entry['id']}/attachments",
        files={"file": ("photo.jpg", jpeg, "image/jpeg")},
    )

    page = _pull(client, cursor=caught_up["new_cursor"])

    [pulled_entry] = page["entries"]
    assert pulled_entry["id"] == entry["id"]
    assert len(pulled_entry["attachments"]) == 1


def test_trashing_attachment_moves_entry_rev(client: TestClient, owned: Fixture) -> None:
    """Trashing an attachment moves the entry's rev, so the change reaches the client."""
    entry = _create(client, owned.journal.id, body="photo to remove")
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 20
    resp = client.post(
        f"/api/entries/{entry['id']}/attachments",
        files={"file": ("photo.jpg", jpeg, "image/jpeg")},
    )
    att_id = resp.json()["id"]
    caught_up = _pull(client, cursor=0)

    client.post(f"/api/attachments/{att_id}/trash")

    page = _pull(client, cursor=caught_up["new_cursor"])

    [pulled_entry] = page["entries"]
    assert pulled_entry["id"] == entry["id"]
    assert len(pulled_entry["attachments"]) == 0


def test_viewer_pull_sees_attachments_on_visible_entry(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """A viewer with read access to an entry sees its attachments in pull."""
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    audience = make_audience(app_db, owned.journal, [viewer], name="family")
    entry = _create(client, owned.journal.id, body="shared memory")
    client.post(f"/api/entries/{entry['id']}/publish")

    # Share the entry with the viewer via custom visibility
    client.put(
        f"/api/entries/{entry['id']}/visibility",
        json={"visibility": "custom", "audience_ids": [audience.id]},
    )

    # Add an attachment as journaler
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 20
    client.post(
        f"/api/entries/{entry['id']}/attachments",
        files={"file": ("photo.jpg", jpeg, "image/jpeg")},
    )

    # Viewer pulls
    login_as(client, app_db, viewer)
    page = _pull(client, cursor=0)

    [pulled_entry] = page["entries"]
    assert len(pulled_entry["attachments"]) == 1


def test_viewer_pull_loses_attachments_when_entry_withdrawn(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Revoking visibility tombstones the entry and removes its attachments from viewer mirror."""
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    audience = make_audience(app_db, owned.journal, [viewer], name="family")
    entry = _create(client, owned.journal.id, body="shared memory")
    client.post(f"/api/entries/{entry['id']}/publish")
    client.put(
        f"/api/entries/{entry['id']}/visibility",
        json={"visibility": "custom", "audience_ids": [audience.id]},
    )

    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 20
    client.post(
        f"/api/entries/{entry['id']}/attachments",
        files={"file": ("photo.jpg", jpeg, "image/jpeg")},
    )

    login_as(client, app_db, viewer)
    seen = _pull(client, cursor=0)
    assert len(seen["entries"][0]["attachments"]) == 1

    # Journaler revokes visibility
    login_as(client, app_db, owned.journaler)
    client.put(f"/api/entries/{entry['id']}/visibility", json={"visibility": "private"})

    login_as(client, app_db, viewer)
    page = _pull(client, cursor=seen["new_cursor"])

    assert [ts["id"] for ts in page["entry_tombstones"]] == [entry["id"]]
    assert page["entries"] == []


def test_pull_attachments_do_not_cause_n_plus_one(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Loading 50 entries with attachments costs one extra query, not 50 more."""
    import sqlalchemy as sa

    # Create 50 baseline entries without attachments
    for n in range(50):
        _create(client, owned.journal.id, body=f"memory {n}")

    queries: list[str] = []

    def count_queries(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement)

    engine = app_db.get_bind()
    sa.event.listen(engine, "before_cursor_execute", count_queries)
    try:
        _pull(client, cursor=0, limit=200)
    finally:
        sa.event.remove(engine, "before_cursor_execute", count_queries)
    baseline_count = len(queries)

    # Now create 50 entries with one attachment each
    created = [_create(client, owned.journal.id, body=f"withattach {n}") for n in range(50)]
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 20
    for entry in created:
        client.post(
            f"/api/entries/{entry['id']}/attachments",
            files={"file": ("p.jpg", jpeg, "image/jpeg")},
        )

    queries2: list[str] = []

    def count_queries2(conn, cursor, statement, parameters, context, executemany):
        queries2.append(statement)

    sa.event.listen(engine, "before_cursor_execute", count_queries2)
    try:
        _pull(client, cursor=0, limit=200)
    finally:
        sa.event.remove(engine, "before_cursor_execute", count_queries2)

    # The selectin load should add roughly ONE extra query for all attachments, not 50.
    # Assert query count doesn't scale linearly with attachment count (N+1 would be
    # baseline + ~50; we expect baseline + a few).
    assert len(queries2) < baseline_count + 10, (
        f"N+1 detected: baseline={baseline_count}, with attachments={len(queries2)}"
    )


def test_pull_attachments_n_plus_one_isolated(client: TestClient, app_db: Session) -> None:
    """Tighter isolation than the loose baseline+10 test above.

    That test compares a 50-plain-entry pull against a 100-entry pull (50 plain + 50 with
    attachments), so its baseline and comparison sets don't hold entry count constant. Here
    two *equal-sized* (10 entries each), independent journals give an apples-to-apples delta:
    adding one attachment per entry should cost exactly one extra query (the selectin batch),
    not one per entry.
    """
    import sqlalchemy as sa

    plain_journaler = make_person(app_db, name="plain-journaler")
    plain_journal = make_journal(app_db, plain_journaler)
    login_as(client, app_db, plain_journaler)
    for n in range(10):
        _create(client, plain_journal.id, body=f"plain {n}")

    engine = app_db.get_bind()
    plain_queries: list[str] = []

    def count_plain(conn, cursor, statement, parameters, context, executemany):
        plain_queries.append(statement)

    sa.event.listen(engine, "before_cursor_execute", count_plain)
    try:
        _pull(client, cursor=0, limit=200)
    finally:
        sa.event.remove(engine, "before_cursor_execute", count_plain)

    attach_journaler = make_person(app_db, name="attach-journaler")
    attach_journal = make_journal(app_db, attach_journaler)
    login_as(client, app_db, attach_journaler)
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 20
    for n in range(10):
        entry = _create(client, attach_journal.id, body=f"withattach {n}")
        response = client.post(
            f"/api/entries/{entry['id']}/attachments",
            files={"file": ("p.jpg", jpeg, "image/jpeg")},
        )
        assert response.status_code == 201

    attach_queries: list[str] = []

    def count_attach(conn, cursor, statement, parameters, context, executemany):
        attach_queries.append(statement)

    sa.event.listen(engine, "before_cursor_execute", count_attach)
    try:
        _pull(client, cursor=0, limit=200)
    finally:
        sa.event.remove(engine, "before_cursor_execute", count_attach)

    # Same entry count (10) on both sides. If selectin regressed to per-row lazy loading this
    # would be len(plain_queries) + 10; a healthy batch load adds at most a couple of queries
    # (the attachment selectin itself, plus whatever the visible_ids/prompt/fact/reaction arms
    # already cost identically on both sides).
    assert len(attach_queries) <= len(plain_queries) + 2, (
        f"N+1 detected with matched entry counts: plain={len(plain_queries)}, "
        f"attach={len(attach_queries)}"
    )


def test_pull_trashed_entry_still_shows_owner_its_attachments(
    client: TestClient, owned: Fixture
) -> None:
    """Trashing the *entry* (not the attachment) doesn't touch attachment rows at all.

    `journals/service.py::trash_entry` only soft-deletes the entry; `Entry.attachments`
    filters on the attachment's own `deleted_at`, which trash_entry never sets. Per
    `test_pull_gives_the_journalers_their_own_trash_as_an_entry_not_a_tombstone`, the owner's
    own trash comes back as a live entry, not a tombstone — so the owner should still see the
    attachment riding along, exactly as before the trash.
    """
    entry = _create(client, owned.journal.id, body="memory to trash")
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 20
    response = client.post(
        f"/api/entries/{entry['id']}/attachments",
        files={"file": ("photo.jpg", jpeg, "image/jpeg")},
    )
    assert response.status_code == 201

    client.post(f"/api/entries/{entry['id']}/trash")

    page = _pull(client, cursor=0)

    [pulled_entry] = page["entries"]
    assert pulled_entry["deleted_at"] is not None
    assert len(pulled_entry["attachments"]) == 1


def test_pull_orders_tied_positions_by_created_at(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Two attachments sharing a `position` (e.g. from a lost upload race) still order
    deterministically, falling back to `created_at` exactly as the relationship's
    `order_by="(Attachment.position, Attachment.created_at)"` declares.
    """
    entry = _create(client, owned.journal.id, body="tied positions")
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 20
    resp1 = client.post(
        f"/api/entries/{entry['id']}/attachments",
        files={"file": ("first.jpg", jpeg, "image/jpeg")},
    )
    resp2 = client.post(
        f"/api/entries/{entry['id']}/attachments",
        files={"file": ("second.jpg", jpeg, "image/jpeg")},
    )
    first_id, second_id = resp1.json()["id"], resp2.json()["id"]

    # Force a tie: both attachments now claim position 0, as an interleaved
    # _next_position race could produce. created_at ordering (first < second) still holds.
    app_db.execute(update(Attachment).where(Attachment.id == second_id).values(position=0))
    app_db.commit()

    page = _pull(client, cursor=0)

    [pulled_entry] = page["entries"]
    ids_in_order = [a["id"] for a in pulled_entry["attachments"]]
    assert ids_in_order == [first_id, second_id]


def test_pull_narrowed_audience_removes_attachments_without_full_revoke(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Narrowing custom visibility to exclude a viewer withdraws their attachments too, even
    though the entry stays shared (just with somebody else) rather than going fully private.

    This exercises `visible_entry_filter` losing the viewer via an audience swap rather than
    `visibility=private`, which is the scenario the phase's own risk note #2 flags as untested:
    `readable_attachment` (phase 2's blob-route guard) and this pull-time predicate are claimed
    to agree, but nothing cross-checks them directly.
    """
    excluded_viewer = make_person(app_db, name="excluded-viewer")
    included_viewer = make_person(app_db, name="included-viewer")
    make_grant(app_db, owned.journal, excluded_viewer)
    make_grant(app_db, owned.journal, included_viewer)
    audience_a = make_audience(app_db, owned.journal, [excluded_viewer], name="family-a")
    audience_b = make_audience(app_db, owned.journal, [included_viewer], name="family-b")

    entry = _create(client, owned.journal.id, body="shared then narrowed")
    client.post(f"/api/entries/{entry['id']}/publish")
    client.put(
        f"/api/entries/{entry['id']}/visibility",
        json={"visibility": "custom", "audience_ids": [audience_a.id]},
    )

    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 20
    client.post(
        f"/api/entries/{entry['id']}/attachments",
        files={"file": ("photo.jpg", jpeg, "image/jpeg")},
    )

    login_as(client, app_db, excluded_viewer)
    seen = _pull(client, cursor=0)
    assert len(seen["entries"][0]["attachments"]) == 1

    # Journaler swaps the audience — the entry is still shared, just not with this viewer.
    login_as(client, app_db, owned.journaler)
    client.put(
        f"/api/entries/{entry['id']}/visibility",
        json={"visibility": "custom", "audience_ids": [audience_b.id]},
    )

    login_as(client, app_db, excluded_viewer)
    page = _pull(client, cursor=seen["new_cursor"])

    assert [ts["id"] for ts in page["entry_tombstones"]] == [entry["id"]]
    assert page["entries"] == []
