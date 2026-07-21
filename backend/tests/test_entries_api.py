"""Entry API happy paths and lifecycle. The error matrix and leak tests are phase 6."""

from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from factories import (
    login_as,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
)
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from evertold.journals import service
from evertold.models import EntryShare, Journal, Person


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


def test_create_entry_draft(client: TestClient, owned: Fixture) -> None:
    entry = _create(client, owned.journal.id, body="the day we moved house")

    assert entry["status"] == "draft"
    assert entry["visibility"] == "standing"
    assert entry["body"] == "the day we moved house"
    assert entry["rev"] >= 1
    assert entry["deleted_at"] is None


def test_create_entry_full_fields(client: TestClient, owned: Fixture) -> None:
    entry = _create(
        client,
        owned.journal.id,
        title="The orchard",
        body="apples every autumn",
        visibility="private",
        occurred_precision="range",
        occurred_start="1962-04-01",
        occurred_end="1968-09-30",
        era_label="the Willowbank years",
    )

    assert entry["title"] == "The orchard"
    assert entry["visibility"] == "private"
    assert entry["occurred_precision"] == "range"
    assert entry["occurred_start"] == "1962-04-01"
    assert entry["occurred_end"] == "1968-09-30"
    assert entry["era_label"] == "the Willowbank years"


def test_edit_then_publish_flow(client: TestClient, owned: Fixture) -> None:
    created = _create(client, owned.journal.id, body="first draft")

    patched = client.patch(f"/api/entries/{created['id']}", json={"body": "second draft"})
    assert patched.status_code == 200
    assert patched.json()["body"] == "second draft"
    assert patched.json()["rev"] > created["rev"]

    published = client.post(f"/api/entries/{created['id']}/publish")
    assert published.status_code == 200
    assert published.json()["status"] == "published"
    assert published.json()["rev"] > patched.json()["rev"]


def test_patch_only_touches_sent_fields(client: TestClient, owned: Fixture) -> None:
    """Editing the body must not blank a title the client never mentioned."""
    created = _create(client, owned.journal.id, title="Keep me", body="original")

    patched = client.patch(f"/api/entries/{created['id']}", json={"body": "edited"})

    assert patched.json()["title"] == "Keep me"
    assert patched.json()["body"] == "edited"


def test_publish_is_idempotent(client: TestClient, owned: Fixture) -> None:
    created = _create(client, owned.journal.id, body="x")
    first = client.post(f"/api/entries/{created['id']}/publish").json()

    second = client.post(f"/api/entries/{created['id']}/publish").json()

    assert second["status"] == "published"
    # A no-op publish must not burn a rev and push a phantom change to every client.
    assert second["rev"] == first["rev"]


def test_set_visibility_custom_with_audience_and_person(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    audience_member = make_person(app_db, name="audience_member")
    direct = make_person(app_db, name="direct")
    outsider = make_person(app_db, name="outsider")
    for person in (audience_member, direct, outsider):
        make_grant(app_db, owned.journal, person)
    close = make_audience(app_db, owned.journal, [audience_member], name="close")

    created = _create(client, owned.journal.id, body="a shared memory")
    client.post(f"/api/entries/{created['id']}/publish")
    response = client.put(
        f"/api/entries/{created['id']}/visibility",
        json={"visibility": "custom", "audience_ids": [close.id], "person_ids": [direct.id]},
    )
    assert response.status_code == 200
    assert response.json()["visibility"] == "custom"

    for person, expected in ((audience_member, 200), (direct, 200), (outsider, 404)):
        login_as(client, app_db, person)
        assert client.get(f"/api/entries/{created['id']}").status_code == expected


def test_set_visibility_replaces_shares(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    member_a = make_person(app_db, name="a")
    member_b = make_person(app_db, name="b")
    make_grant(app_db, owned.journal, member_a)
    make_grant(app_db, owned.journal, member_b)
    audience_a = make_audience(app_db, owned.journal, [member_a], name="A")
    audience_b = make_audience(app_db, owned.journal, [member_b], name="B")

    created = _create(client, owned.journal.id, body="x")
    client.post(f"/api/entries/{created['id']}/publish")
    client.put(
        f"/api/entries/{created['id']}/visibility",
        json={"visibility": "custom", "audience_ids": [audience_a.id]},
    )
    client.put(
        f"/api/entries/{created['id']}/visibility",
        json={"visibility": "custom", "audience_ids": [audience_b.id]},
    )

    login_as(client, app_db, member_a)
    assert client.get(f"/api/entries/{created['id']}").status_code == 404
    login_as(client, app_db, member_b)
    assert client.get(f"/api/entries/{created['id']}").status_code == 200


def test_visibility_back_to_standing_clears_shares(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    member = make_person(app_db, name="member")
    make_grant(app_db, owned.journal, member)
    audience = make_audience(app_db, owned.journal, [member], name="A")
    created = _create(client, owned.journal.id, body="x")
    client.put(
        f"/api/entries/{created['id']}/visibility",
        json={"visibility": "custom", "audience_ids": [audience.id]},
    )

    client.put(f"/api/entries/{created['id']}/visibility", json={"visibility": "standing"})

    share_count = app_db.execute(
        select(func.count()).select_from(EntryShare).where(EntryShare.entry_id == created["id"])
    ).scalar_one()
    assert share_count == 0


def test_trash_restore_cycle(client: TestClient, owned: Fixture) -> None:
    created = _create(client, owned.journal.id, body="x")
    client.post(f"/api/entries/{created['id']}/publish")

    trashed = client.post(f"/api/entries/{created['id']}/trash").json()
    assert trashed["deleted_at"] is not None
    listed = client.get(f"/api/journals/{owned.journal.id}/entries").json()
    assert [e["id"] for e in listed] == []

    restored = client.post(f"/api/entries/{created['id']}/restore").json()
    assert restored["deleted_at"] is None
    assert restored["status"] == "published"
    listed = client.get(f"/api/journals/{owned.journal.id}/entries").json()
    assert [e["id"] for e in listed] == [created["id"]]


def test_trash_is_idempotent(client: TestClient, owned: Fixture) -> None:
    created = _create(client, owned.journal.id, body="x")
    first = client.post(f"/api/entries/{created['id']}/trash").json()

    second = client.post(f"/api/entries/{created['id']}/trash")

    assert second.status_code == 200
    assert second.json()["rev"] == first["rev"]


def test_list_filters_status(client: TestClient, owned: Fixture) -> None:
    draft = _create(client, owned.journal.id, body="draft")
    published = _create(client, owned.journal.id, body="published")
    client.post(f"/api/entries/{published['id']}/publish")
    trashed = _create(client, owned.journal.id, body="trashed")
    client.post(f"/api/entries/{trashed['id']}/trash")

    base = f"/api/journals/{owned.journal.id}/entries"
    default_ids = {e["id"] for e in client.get(base).json()}
    assert default_ids == {draft["id"], published["id"]}
    assert [e["id"] for e in client.get(f"{base}?status=draft").json()] == [draft["id"]]
    assert [e["id"] for e in client.get(f"{base}?status=published").json()] == [published["id"]]
    assert [e["id"] for e in client.get(f"{base}?status=trashed").json()] == [trashed["id"]]


def test_list_filters_visibility_and_date(client: TestClient, owned: Fixture) -> None:
    old = _create(
        client, owned.journal.id, body="old", occurred_start="1960-01-01", visibility="standing"
    )
    mid = _create(
        client, owned.journal.id, body="mid", occurred_start="1975-06-15", visibility="private"
    )
    recent = _create(
        client, owned.journal.id, body="recent", occurred_start="1990-12-31", visibility="standing"
    )

    base = f"/api/journals/{owned.journal.id}/entries"
    assert [e["id"] for e in client.get(f"{base}?visibility=private").json()] == [mid["id"]]

    # Bounds are inclusive on both ends.
    windowed = client.get(f"{base}?occurred_from=1960-01-01&occurred_to=1975-06-15").json()
    assert {e["id"] for e in windowed} == {old["id"], mid["id"]}

    composed = client.get(f"{base}?visibility=standing&occurred_from=1980-01-01").json()
    assert [e["id"] for e in composed] == [recent["id"]]


def test_list_orders_by_when_it_happened(client: TestClient, owned: Fixture) -> None:
    """Newest memory first; undated entries sort last rather than jumping the queue."""
    undated = _create(client, owned.journal.id, body="undated")
    old = _create(client, owned.journal.id, body="old", occurred_start="1960-01-01")
    new = _create(client, owned.journal.id, body="new", occurred_start="1990-01-01")

    listed = client.get(f"/api/journals/{owned.journal.id}/entries").json()

    assert [e["id"] for e in listed] == [new["id"], old["id"], undated["id"]]


def test_list_entries_written_order(client: TestClient, owned: Fixture) -> None:
    """`order=written` lists newest-typed first, so the dated entry (typed first) sinks last."""
    dated = _create(client, owned.journal.id, body="dated", occurred_start="1980-01-01")
    mid = _create(client, owned.journal.id, body="mid")
    newest = _create(client, owned.journal.id, body="newest")

    listed = client.get(f"/api/journals/{owned.journal.id}/entries?order=written").json()

    assert [e["id"] for e in listed] == [newest["id"], mid["id"], dated["id"]]


def test_list_entries_default_order_unchanged(client: TestClient, owned: Fixture) -> None:
    """No `order` param keeps the memory timeline: the dated entry leads, undated trail."""
    dated = _create(client, owned.journal.id, body="dated", occurred_start="1980-01-01")
    mid = _create(client, owned.journal.id, body="mid")
    newest = _create(client, owned.journal.id, body="newest")

    listed = client.get(f"/api/journals/{owned.journal.id}/entries").json()

    assert listed[0]["id"] == dated["id"]
    assert {e["id"] for e in listed[1:]} == {mid["id"], newest["id"]}


def test_list_entries_rejects_unknown_order(client: TestClient, owned: Fixture) -> None:
    response = client.get(f"/api/journals/{owned.journal.id}/entries?order=sideways")

    assert response.status_code == 422


def test_list_entries_written_order_respects_status_filter(
    client: TestClient, owned: Fixture
) -> None:
    """`order=written` must compose with `status`, not just replace the default sort."""
    draft = _create(client, owned.journal.id, body="draft")
    published = _create(client, owned.journal.id, body="published")
    client.post(f"/api/entries/{published['id']}/publish")

    listed = client.get(
        f"/api/journals/{owned.journal.id}/entries?order=written&status=published"
    ).json()

    assert [e["id"] for e in listed] == [published["id"]]
    # Sanity: the draft is still there under the default status filter, just excluded above.
    default_ids = {e["id"] for e in client.get(f"/api/journals/{owned.journal.id}/entries").json()}
    assert draft["id"] in default_ids


def test_list_entries_written_order_respects_date_filters(
    client: TestClient, owned: Fixture
) -> None:
    """`order=written` must compose with `occurred_from`/`occurred_to`, which still
    filter on `occurred_start` regardless of which column decides the sort."""
    in_range = _create(
        client, owned.journal.id, body="in range", occurred_start="1970-01-01"
    )
    _create(client, owned.journal.id, body="out of range", occurred_start="2020-01-01")

    listed = client.get(
        f"/api/journals/{owned.journal.id}/entries"
        "?order=written&occurred_from=1960-01-01&occurred_to=1980-01-01"
    ).json()

    assert [e["id"] for e in listed] == [in_range["id"]]


def test_list_entries_written_order_hides_drafts_and_private_from_viewer(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Switching to written order must not bypass visibility scoping: a Viewer still
    sees only what the standing predicate allows, merely sorted differently."""
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="family", default=True)

    standing = _create(client, owned.journal.id, body="standing")
    client.post(f"/api/entries/{standing['id']}/publish")
    private = _create(client, owned.journal.id, body="private", visibility="private")
    client.post(f"/api/entries/{private['id']}/publish")
    _create(client, owned.journal.id, body="still a draft")

    login_as(client, app_db, viewer)
    listed = client.get(f"/api/journals/{owned.journal.id}/entries?order=written").json()

    assert [e["id"] for e in listed] == [standing["id"]]


def test_list_entries_written_order_ties_break_by_id_desc(
    app_db: Session, owned: Fixture
) -> None:
    """Two entries written in the same second must still sort deterministically:
    `Entry.id` (UUIDv7, time-ordered) is the tiebreak, not insertion order or created_at
    alone -- `created_at` is only second-resolution in the sort's intent."""
    first = make_entry(app_db, owned.journal, body="first")
    second = make_entry(app_db, owned.journal, body="second")
    # Force an identical created_at to simulate a same-second collision; real traffic
    # can produce this under load even though these two factory calls did not.
    tied_at = datetime(2020, 1, 1, tzinfo=UTC)
    first.created_at = tied_at
    second.created_at = tied_at
    app_db.commit()

    listed = service.list_entries(app_db, owned.journaler.id, owned.journal.id, order="written")

    # UUIDv7 ids are time-ordered, so `second` (created after `first`) has the larger id
    # and must sort first under `Entry.id.desc()`.
    assert [e.id for e in listed] == [second.id, first.id]


def test_list_as_viewer_hides_drafts_and_private(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="family", default=True)

    standing = _create(client, owned.journal.id, body="standing")
    client.post(f"/api/entries/{standing['id']}/publish")
    private = _create(client, owned.journal.id, body="private", visibility="private")
    client.post(f"/api/entries/{private['id']}/publish")
    _create(client, owned.journal.id, body="still a draft")

    login_as(client, app_db, viewer)
    listed = client.get(f"/api/journals/{owned.journal.id}/entries").json()

    assert [e["id"] for e in listed] == [standing["id"]]
