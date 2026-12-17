"""Reach-change resync: the per-person `resync_rev` marker, the `pull` opt-in, and journal_ids.

Pure `sync/reach.py` cells run on `db_session` alone; the endpoint cases keep one test per branch.
"""

from dataclasses import dataclass

import pytest
import sqlalchemy as sa
from factories import (
    login_as,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    share_entry,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.models import Entry, Journal, Person, Visibility
from evertold.models.base import utcnow
from evertold.people.service import (
    delete_audience,
    grant_viewer,
    restore_person,
    revoke_viewer,
    set_audience_members,
    set_default_audience,
)
from evertold.sync.reach import (
    audience_reaches_entries,
    mark_reach_changed,
    resync_rev_of,
)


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


def _pull(client: TestClient, **body: object) -> dict:
    response = client.post("/api/sync/pull", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _counter(session: Session) -> int:
    return session.execute(sa.text("SELECT value FROM rev_counter WHERE id = 1")).scalar_one()


def _marker(session: Session, person: Person) -> int:
    session.expire_all()
    return resync_rev_of(session, person.id)


def _viewer(session: Session, journal: Journal, name: str = "viewer") -> Person:
    person = make_person(session, name=name)
    make_grant(session, journal, person)
    return person


# --------------------------------------------------------------------------- pure reach.py


def test_mark_reach_changed_draws_one_rev_for_the_batch(db_session: Session) -> None:
    first = make_person(db_session, name="a")
    second = make_person(db_session, name="b")

    mark_reach_changed(db_session, [first.id, second.id, first.id])
    db_session.commit()

    assert _marker(db_session, first) == _marker(db_session, second) == _counter(db_session) > 0


def test_mark_reach_changed_with_no_people_draws_nothing(db_session: Session) -> None:
    before = _counter(db_session)

    mark_reach_changed(db_session, [])

    assert _counter(db_session) == before


def test_audience_reaches_entries_only_when_default_or_shared(db_session: Session) -> None:
    journaler = make_person(db_session, name="j")
    journal = make_journal(db_session, journaler)
    plain = make_audience(db_session, journal, [], name="plain")
    default = make_audience(db_session, journal, [], name="default", default=True)
    shared = make_audience(db_session, journal, [], name="shared")
    entry = make_entry(db_session, journal, visibility=Visibility.custom)
    share_entry(db_session, entry, audience=shared)

    assert audience_reaches_entries(db_session, plain) is False
    assert audience_reaches_entries(db_session, default) is True
    assert audience_reaches_entries(db_session, shared) is True


def test_set_members_on_an_unshared_group_marks_nobody(db_session: Session) -> None:
    journal = make_journal(db_session, make_person(db_session, name="j"))
    viewer = _viewer(db_session, journal)
    plain = make_audience(db_session, journal, [], name="plain")

    set_audience_members(db_session, audience_id=plain.id, person_ids=[viewer.id])

    assert _marker(db_session, viewer) == 0


def test_set_default_audience_marks_only_the_symmetric_difference(db_session: Session) -> None:
    journal = make_journal(db_session, make_person(db_session, name="j"))
    x, y, z = (_viewer(db_session, journal, name) for name in "xyz")
    make_audience(db_session, journal, [x, y], name="A", default=True)
    group_b = make_audience(db_session, journal, [y, z], name="B")

    set_default_audience(db_session, journal_id=journal.id, audience_id=group_b.id)

    assert _marker(db_session, x) > 0
    assert _marker(db_session, z) > 0
    assert _marker(db_session, y) == 0


def test_delete_shared_group_marks_its_members(db_session: Session) -> None:
    journal = make_journal(db_session, make_person(db_session, name="j"))
    member = _viewer(db_session, journal)
    group = make_audience(db_session, journal, [member], name="G")
    entry = make_entry(db_session, journal, visibility=Visibility.custom)
    share_entry(db_session, entry, audience=group)

    delete_audience(db_session, audience_id=group.id)

    assert _marker(db_session, member) > 0


def test_grant_top_up_that_creates_nothing_marks_nobody(db_session: Session) -> None:
    journal = make_journal(db_session, make_person(db_session, name="j"))
    group = make_audience(db_session, journal, [], name="G", default=True)
    person = make_person(db_session, name="p")

    grant_viewer(db_session, journal_id=journal.id, person_id=person.id, audience_ids=[group.id])
    db_session.commit()
    first = _marker(db_session, person)
    grant_viewer(db_session, journal_id=journal.id, person_id=person.id, audience_ids=[group.id])
    db_session.commit()

    assert first > 0
    assert _marker(db_session, person) == first


# --------------------------------------------------------------------------- pull endpoint


def test_viewer_removed_from_default_group_resyncs_and_loses_standing_entry(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = _viewer(app_db, owned.journal)
    group = make_audience(app_db, owned.journal, [viewer], default=True)
    entry = make_entry(app_db, owned.journal)
    login_as(client, app_db, viewer)
    seen = _pull(client, cursor=0, resync_ok=True)
    assert [e["id"] for e in seen["entries"]] == [entry.id]
    cursor = seen["new_cursor"]
    assert cursor > 0

    set_audience_members(app_db, audience_id=group.id, person_ids=[])
    floor = _marker(app_db, viewer)
    assert floor > seen["resync_rev"]

    page = _pull(client, cursor=cursor, resync_ok=True, resync_seen=seen["resync_rev"])
    assert page["resync"] is True
    assert page["new_cursor"] == 0
    assert page["entries"] == []
    assert page["has_more"] is False
    assert page["resync_rev"] == floor
    # A client that never echoes `resync_seen` is still resynced: omission only over-resyncs.
    assert _pull(client, cursor=cursor, resync_ok=True)["resync"] is True

    fresh = _pull(client, cursor=0, resync_ok=True, resync_seen=page["resync_rev"])
    assert [t["id"] for t in fresh["entry_tombstones"]] == [entry.id]
    assert fresh["new_cursor"] >= floor
    # The returned cursor must not trigger another resync.
    after = _pull(
        client, cursor=fresh["new_cursor"], resync_ok=True, resync_seen=fresh["resync_rev"]
    )
    assert after["resync"] is False


def test_viewer_added_to_default_group_receives_older_entries(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = _viewer(app_db, owned.journal)
    group = make_audience(app_db, owned.journal, [], default=True)
    hidden = make_entry(app_db, owned.journal)
    visible = make_entry(app_db, owned.journal, visibility=Visibility.custom)
    share_entry(app_db, visible, person=viewer)
    login_as(client, app_db, viewer)
    seen = _pull(client, cursor=0, resync_ok=True)
    assert [e["id"] for e in seen["entries"]] == [visible.id]

    set_audience_members(app_db, audience_id=group.id, person_ids=[viewer.id])

    page = _pull(client, cursor=seen["new_cursor"], resync_ok=True, resync_seen=seen["resync_rev"])
    assert page["resync"] is True
    fresh = _pull(client, cursor=0, resync_ok=True, resync_seen=page["resync_rev"])
    assert {e["id"] for e in fresh["entries"]} == {hidden.id, visible.id}


def test_pull_without_resync_ok_never_resyncs_nor_lifts_cursor(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = _viewer(app_db, owned.journal)
    group = make_audience(app_db, owned.journal, [viewer], default=True)
    make_entry(app_db, owned.journal)
    login_as(client, app_db, viewer)
    cursor = _pull(client, cursor=0)["new_cursor"]
    set_audience_members(app_db, audience_id=group.id, person_ids=[])
    floor = _marker(app_db, viewer)
    assert floor > cursor

    page = _pull(client, cursor=cursor)

    assert page["resync"] is False
    assert page["new_cursor"] < floor
    assert page["resync_rev"] == 0


def test_pull_reports_reachable_journal_ids_and_drops_revoked(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = _viewer(app_db, owned.journal)
    login_as(client, app_db, viewer)
    assert _pull(client, cursor=0)["journal_ids"] == [owned.journal.id]

    revoke_viewer(app_db, journal_id=owned.journal.id, person_id=viewer.id)
    app_db.commit()

    assert _pull(client, cursor=0)["journal_ids"] == []


def test_journaler_entry_rev_unchanged_by_group_edit(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = _viewer(app_db, owned.journal)
    group = make_audience(app_db, owned.journal, [], default=True)
    entry = make_entry(app_db, owned.journal)
    rev = entry.rev

    set_audience_members(app_db, audience_id=group.id, person_ids=[viewer.id])

    app_db.expire_all()
    fresh = app_db.get(Entry, entry.id)
    assert fresh is not None
    assert fresh.rev == rev


def test_multi_page_pull_from_zero_with_marker_finishes_without_resync(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = _viewer(app_db, owned.journal)
    group = make_audience(app_db, owned.journal, [], default=True)
    for _ in range(3):
        make_entry(app_db, owned.journal)
    set_audience_members(app_db, audience_id=group.id, person_ids=[viewer.id])
    login_as(client, app_db, viewer)
    floor = _marker(app_db, viewer)

    # A real client restarting from 0: it echoes the last `resync_rev` it was told, so pages
    # 2+ (whose cursors all sit below the marker) are not mistaken for a stale cursor.
    cursor = 0
    seen_rev = 0
    page: dict = {}
    pages = 0
    for _ in range(10):
        page = _pull(client, cursor=cursor, limit=1, resync_ok=True, resync_seen=seen_rev)
        pages += 1
        assert page["resync"] is False
        assert page["resync_rev"] == floor
        cursor = page["new_cursor"]
        seen_rev = page["resync_rev"]
        if not page["has_more"]:
            break

    assert pages > 1
    assert page["has_more"] is False
    assert cursor >= floor


def test_restore_person_marks_resync(db_session: Session) -> None:
    person = make_person(db_session, name="gone")
    person.removed_at = utcnow()
    db_session.commit()

    restore_person(db_session, person_id=person.id)
    db_session.commit()

    assert _marker(db_session, person) > 0
