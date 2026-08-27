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
from evertold.models import EntryShare, GrantRole, Journal, Person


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
    listed = client.get(f"/api/journals/{owned.journal.id}/entries").json()["items"]
    assert [e["id"] for e in listed] == []

    restored = client.post(f"/api/entries/{created['id']}/restore").json()
    assert restored["deleted_at"] is None
    assert restored["status"] == "published"
    listed = client.get(f"/api/journals/{owned.journal.id}/entries").json()["items"]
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
    default_ids = {e["id"] for e in client.get(base).json()["items"]}
    assert default_ids == {draft["id"], published["id"]}
    assert [e["id"] for e in client.get(f"{base}?status=draft").json()["items"]] == [draft["id"]]
    assert [e["id"] for e in client.get(f"{base}?status=published").json()["items"]] == [
        published["id"]
    ]
    assert [e["id"] for e in client.get(f"{base}?status=trashed").json()["items"]] == [
        trashed["id"]
    ]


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
    assert [e["id"] for e in client.get(f"{base}?visibility=private").json()["items"]] == [
        mid["id"]
    ]

    # Bounds are inclusive on both ends.
    windowed = client.get(f"{base}?occurred_from=1960-01-01&occurred_to=1975-06-15").json()["items"]
    assert {e["id"] for e in windowed} == {old["id"], mid["id"]}

    composed = client.get(f"{base}?visibility=standing&occurred_from=1980-01-01").json()["items"]
    assert [e["id"] for e in composed] == [recent["id"]]


def test_list_orders_by_when_it_happened(client: TestClient, owned: Fixture) -> None:
    """Newest memory first; undated entries sort last rather than jumping the queue."""
    undated = _create(client, owned.journal.id, body="undated")
    old = _create(client, owned.journal.id, body="old", occurred_start="1960-01-01")
    new = _create(client, owned.journal.id, body="new", occurred_start="1990-01-01")

    listed = client.get(f"/api/journals/{owned.journal.id}/entries").json()["items"]

    assert [e["id"] for e in listed] == [new["id"], old["id"], undated["id"]]


def test_list_entries_written_order(client: TestClient, owned: Fixture) -> None:
    """`order=written` lists newest-typed first, so the dated entry (typed first) sinks last."""
    dated = _create(client, owned.journal.id, body="dated", occurred_start="1980-01-01")
    mid = _create(client, owned.journal.id, body="mid")
    newest = _create(client, owned.journal.id, body="newest")

    listed = client.get(f"/api/journals/{owned.journal.id}/entries?order=written").json()["items"]

    assert [e["id"] for e in listed] == [newest["id"], mid["id"], dated["id"]]


def test_list_entries_default_order_unchanged(client: TestClient, owned: Fixture) -> None:
    """No `order` param keeps the memory timeline: the dated entry leads, undated trail."""
    dated = _create(client, owned.journal.id, body="dated", occurred_start="1980-01-01")
    mid = _create(client, owned.journal.id, body="mid")
    newest = _create(client, owned.journal.id, body="newest")

    listed = client.get(f"/api/journals/{owned.journal.id}/entries").json()["items"]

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
    ).json()["items"]

    assert [e["id"] for e in listed] == [published["id"]]
    # Sanity: the draft is still there under the default status filter, just excluded above.
    default_ids = {
        e["id"] for e in client.get(f"/api/journals/{owned.journal.id}/entries").json()["items"]
    }
    assert draft["id"] in default_ids


def test_list_entries_written_order_respects_date_filters(
    client: TestClient, owned: Fixture
) -> None:
    """`order=written` must compose with `occurred_from`/`occurred_to`, which still
    filter on `occurred_start` regardless of which column decides the sort."""
    in_range = _create(client, owned.journal.id, body="in range", occurred_start="1970-01-01")
    _create(client, owned.journal.id, body="out of range", occurred_start="2020-01-01")

    listed = client.get(
        f"/api/journals/{owned.journal.id}/entries"
        "?order=written&occurred_from=1960-01-01&occurred_to=1980-01-01"
    ).json()["items"]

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
    listed = client.get(f"/api/journals/{owned.journal.id}/entries?order=written").json()["items"]

    assert [e["id"] for e in listed] == [standing["id"]]


def test_list_entries_written_order_ties_break_by_id_desc(app_db: Session, owned: Fixture) -> None:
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

    page = service.list_entries(app_db, owned.journaler.id, owned.journal.id, order="written")

    # UUIDv7 ids are time-ordered, so `second` (created after `first`) has the larger id
    # and must sort first under `Entry.id.desc()`.
    assert [e.id for e in page.items] == [second.id, first.id]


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
    listed = client.get(f"/api/journals/{owned.journal.id}/entries").json()["items"]

    assert [e["id"] for e in listed] == [standing["id"]]


# --- draft -> publish -> visibility -> trash transitions -------------------------------
# These lock the state machine the journaler screens drive. Each screen assumes one of
# these outcomes, so a regression here breaks the writing experience, not just a route.


def test_publish_moves_draft_to_published(client: TestClient, owned: Fixture) -> None:
    draft = _create(client, owned.journal.id, body="the barn fire")

    response = client.post(f"/api/entries/{draft['id']}/publish")

    assert response.status_code == 200, response.text
    published = response.json()
    assert published["status"] == "published"
    # Publishing shares to the standing audience; it never silently changes who can read.
    assert published["visibility"] == "standing"


def test_publish_rejects_a_trashed_entry(client: TestClient, owned: Fixture) -> None:
    draft = _create(client, owned.journal.id, body="in the trash")
    client.post(f"/api/entries/{draft['id']}/trash")

    response = client.post(f"/api/entries/{draft['id']}/publish")

    assert response.status_code == 409


def test_visibility_override_to_private_after_publish(client: TestClient, owned: Fixture) -> None:
    draft = _create(client, owned.journal.id, body="second thoughts")
    client.post(f"/api/entries/{draft['id']}/publish")

    response = client.put(
        f"/api/entries/{draft['id']}/visibility",
        json={"visibility": "private", "audience_ids": [], "person_ids": []},
    )

    assert response.status_code == 200, response.text
    entry = response.json()
    # Changing the audience is not un-publishing: it stays published, merely unshared.
    assert entry["status"] == "published"
    assert entry["visibility"] == "private"


def test_visibility_non_custom_rejects_targets(client: TestClient, owned: Fixture) -> None:
    entry = _create(client, owned.journal.id, body="mismatched")

    response = client.put(
        f"/api/entries/{entry['id']}/visibility",
        json={"visibility": "private", "audience_ids": ["some-audience"], "person_ids": []},
    )

    assert response.status_code == 422


def test_trash_round_trip_preserves_the_body(client: TestClient, owned: Fixture) -> None:
    """`test_trash_restore_cycle` covers the lifecycle flags; this covers the text itself.

    Memories are sacred (CLAUDE.md): a trash round-trip must not touch a character, and
    the trash view is the only place the writer can get an entry back.
    """
    body = "the orchard in 1962\n\nwe picked apples until it got dark"
    entry = _create(client, owned.journal.id, title="The orchard", body=body)
    client.post(f"/api/entries/{entry['id']}/publish")

    client.post(f"/api/entries/{entry['id']}/trash")
    trashed = client.get(f"/api/journals/{owned.journal.id}/entries?status=trashed").json()["items"]
    assert [item["id"] for item in trashed] == [entry["id"]]

    restored = client.post(f"/api/entries/{entry['id']}/restore").json()

    assert restored["body"] == body
    assert restored["title"] == "The orchard"


def test_journal_audiences_visible_to_the_journaler(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """The visibility picker's data source. The Steward-only `/admin` listing 403s for a
    Journaler, so this non-privileged route is what the elder's picker actually reads."""
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="close family")

    response = client.get(f"/api/journals/{owned.journal.id}/audiences")

    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()] == ["close family"]
    # Names only: this route must not become a way to enumerate who is in a group.
    assert "member_ids" not in response.json()[0]


def test_journal_readers_lists_viewers_only(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """A Steward holds a grant to administer the journal, not to read it — offering them
    as a share target would misrepresent what the Steward is for."""
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    steward = make_person(app_db, name="steward")
    make_grant(app_db, owned.journal, steward, role=GrantRole.steward)

    response = client.get(f"/api/journals/{owned.journal.id}/readers")

    assert response.status_code == 200, response.text
    assert [item["display_name"] for item in response.json()] == ["viewer"]


def test_journal_audiences_hidden_from_a_viewer(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """A Viewer can read the journal but never sets visibility, so the picker's data is
    not theirs. They hold a grant, so the guard tells them it is not their journal."""
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    login_as(client, app_db, viewer)

    response = client.get(f"/api/journals/{owned.journal.id}/audiences")

    assert response.status_code == 403


def test_journal_audiences_of_a_foreign_journal_are_not_found(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """No existence oracle: a journal the caller has no grant on is indistinguishable
    from one that does not exist."""
    stranger = make_person(app_db, name="stranger")
    other = make_journal(app_db, stranger)

    response = client.get(f"/api/journals/{other.id}/audiences")

    assert response.status_code == 404


def test_journal_audiences_of_a_nonexistent_journal_are_not_found(
    client: TestClient, owned: Fixture
) -> None:
    """A different branch of `_require_journaler` than the foreign-journal case above:
    `session.get` returns None outright rather than finding a journal with no grant."""
    response = client.get("/api/journals/does-not-exist/audiences")

    assert response.status_code == 404


def test_journal_readers_hidden_from_a_viewer(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Same guard as the audiences route: a Viewer holds a grant, so they are told this
    is not their journal rather than getting a no-oracle 404."""
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    login_as(client, app_db, viewer)

    response = client.get(f"/api/journals/{owned.journal.id}/readers")

    assert response.status_code == 403


def test_journal_readers_of_a_foreign_journal_are_not_found(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    stranger = make_person(app_db, name="stranger")
    other = make_journal(app_db, stranger)

    response = client.get(f"/api/journals/{other.id}/readers")

    assert response.status_code == 404


def test_journal_readers_of_a_nonexistent_journal_are_not_found(
    client: TestClient, owned: Fixture
) -> None:
    response = client.get("/api/journals/does-not-exist/readers")

    assert response.status_code == 404


def test_journal_readers_empty_when_only_a_steward_holds_a_grant(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """A Steward's grant is administrative, not a reading grant — it must never surface
    as a share target, and an all-Steward journal must return an empty list, not 404 or
    a crash."""
    steward = make_person(app_db, name="steward")
    make_grant(app_db, owned.journal, steward, role=GrantRole.steward)

    response = client.get(f"/api/journals/{owned.journal.id}/readers")

    assert response.status_code == 200, response.text
    assert response.json() == []


def test_journal_audiences_empty_when_none_exist(client: TestClient, owned: Fixture) -> None:
    """A fresh journal with no groups yet must return an empty list, not 404 or a crash —
    the picker's "no groups yet" copy depends on getting `[]` back, not an error."""
    response = client.get(f"/api/journals/{owned.journal.id}/audiences")

    assert response.status_code == 200, response.text
    assert response.json() == []


def test_journal_audiences_ordered_by_name_not_creation_order(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """The service sorts by `Audience.name`; creating them out of alphabetical order is
    the only way a creation-order regression (e.g. sorting by `created_at` instead) would
    show up in a test."""
    make_audience(app_db, owned.journal, [], name="Zebras")
    make_audience(app_db, owned.journal, [], name="Alpacas")
    make_audience(app_db, owned.journal, [], name="Marmots")

    response = client.get(f"/api/journals/{owned.journal.id}/audiences")

    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()] == ["Alpacas", "Marmots", "Zebras"]


def test_journal_audiences_of_one_journal_never_include_another_journals(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """The lone-audience fixture in `test_journal_audiences_visible_to_the_journaler` can't
    tell a correct `journal_id` filter from a missing one — there is only ever one row to
    return either way. A second journal's audience makes that filter's absence visible."""
    make_audience(app_db, owned.journal, [], name="mine")
    other_journal = make_journal(app_db, owned.journaler, title="second journal")
    make_audience(app_db, other_journal, [], name="not mine")

    response = client.get(f"/api/journals/{owned.journal.id}/audiences")

    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()] == ["mine"]


def test_journal_audiences_hidden_from_a_steward_grant_caller(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """The journaler guard cares about ownership, not grant role: a Steward's grant is no
    more a pass to the picker's data than a Viewer's is."""
    steward = make_person(app_db, name="steward")
    make_grant(app_db, owned.journal, steward, role=GrantRole.steward)
    login_as(client, app_db, steward)

    response = client.get(f"/api/journals/{owned.journal.id}/audiences")

    assert response.status_code == 403


def test_journal_readers_ordered_by_display_name_not_creation_order(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    zed = make_person(app_db, name="Zed")
    amy = make_person(app_db, name="Amy")
    moe = make_person(app_db, name="Moe")
    for person in (zed, amy, moe):
        make_grant(app_db, owned.journal, person)

    response = client.get(f"/api/journals/{owned.journal.id}/readers")

    assert response.status_code == 200, response.text
    assert [item["display_name"] for item in response.json()] == ["Amy", "Moe", "Zed"]


def test_journal_readers_of_one_journal_never_include_another_journals(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Same isolation concern as the audiences test above: a viewer granted on a second
    journal must never leak into this journal's reader list."""
    mine = make_person(app_db, name="mine")
    make_grant(app_db, owned.journal, mine)
    other_journal = make_journal(app_db, owned.journaler, title="second journal")
    elsewhere = make_person(app_db, name="elsewhere")
    make_grant(app_db, other_journal, elsewhere)

    response = client.get(f"/api/journals/{owned.journal.id}/readers")

    assert response.status_code == 200, response.text
    assert [item["display_name"] for item in response.json()] == ["mine"]


def test_journal_readers_hidden_from_a_steward_grant_caller(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    steward = make_person(app_db, name="steward")
    make_grant(app_db, owned.journal, steward, role=GrantRole.steward)
    login_as(client, app_db, steward)

    response = client.get(f"/api/journals/{owned.journal.id}/readers")

    assert response.status_code == 403
