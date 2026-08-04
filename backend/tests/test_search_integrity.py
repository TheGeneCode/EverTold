"""The FTS triggers, exercised the way a family exercises them.

Deliberately no direct SQL anywhere in this file. `entry_fts_au` fires on
`UPDATE OF title, body ON entry`, which means a write path that updates by any other route —
a bulk `session.execute(update(...))`, a future column rename — silently stops maintaining
the index. A test that issues its own UPDATE proves the trigger works for tests. These drive
the endpoints and the sync push instead, so a regression in a *write path* fails here.
"""

from dataclasses import dataclass
from datetime import timedelta

import pytest
import sqlalchemy as sa
from factories import login_as, make_audience, make_grant, make_journal, make_person
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.jobs.purge import purge_expired_trash
from evertold.models import Entry, Journal, Person, utcnow
from evertold.models.base import new_id
from evertold.search import service as search_service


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


@pytest.fixture
def purge_on(monkeypatch: pytest.MonkeyPatch):
    """Enable the purge flag for the duration of one test."""
    monkeypatch.setenv("EVERTOLD_PURGE_ENABLED", "1")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _create(client: TestClient, journal_id: str, **body: object) -> dict:
    response = client.post(f"/api/journals/{journal_id}/entries", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _op(action: str, entity_id: str, **extra: object) -> dict:
    return {"op_id": new_id(), "entity": "entry", "action": action, "entity_id": entity_id, **extra}


def _push(client: TestClient, *ops: dict) -> list[dict]:
    response = client.post("/api/sync/push", json={"ops": list(ops)})
    assert response.status_code == 200, response.text
    return response.json()["results"]


def _search_ids(session: Session, person_id: str, term: str) -> set[str]:
    """Every entry id `person_id` can see through the real search service for `term`.

    `session.rollback()` first: the API's writes landed on a different session bound to the
    same engine, and this one must drop any snapshot it is still holding to see them.
    """
    session.rollback()
    results = search_service.search(session, person_id, term)
    return {hit.entry.id for group in results.groups for hit in group.hits}


def test_created_entry_is_immediately_searchable(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    entry = _create(client, owned.journal.id, body="a beautiful wedding by the lake")
    client.post(f"/api/entries/{entry['id']}/publish")

    assert entry["id"] in _search_ids(app_db, owned.journaler.id, "wedding")


def test_edited_body_is_searchable_by_the_new_words_only(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    entry = _create(client, owned.journal.id, body="a beautiful wedding by the lake")
    client.post(f"/api/entries/{entry['id']}/publish")

    client.patch(f"/api/entries/{entry['id']}", json={"body": "the autumn harvest festival"})

    assert entry["id"] in _search_ids(app_db, owned.journaler.id, "harvest")
    assert entry["id"] not in _search_ids(app_db, owned.journaler.id, "wedding")


def test_edited_title_is_searchable(client: TestClient, app_db: Session, owned: Fixture) -> None:
    entry = _create(client, owned.journal.id, body="an ordinary afternoon")

    client.patch(f"/api/entries/{entry['id']}", json={"title": "Zanzibar honeymoon"})

    ids = _search_ids(app_db, owned.journaler.id, "Zanzibar")
    assert entry["id"] in ids
    app_db.rollback()
    [hit] = [
        hit
        for group in search_service.search(app_db, owned.journaler.id, "Zanzibar").groups
        for hit in group.hits
    ]
    assert hit.title_marks != ()


def test_trashed_entry_leaves_results_and_restore_returns_it(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Proves the service's own trash rule, not a trigger — trash is withheld from
    everybody, the Journaler included (ARCHITECTURE.md §Search)."""
    entry = _create(client, owned.journal.id, body="a lighthouse keeper's diary")
    client.post(f"/api/entries/{entry['id']}/publish")
    assert entry["id"] in _search_ids(app_db, owned.journaler.id, "lighthouse")

    client.post(f"/api/entries/{entry['id']}/trash")
    assert entry["id"] not in _search_ids(app_db, owned.journaler.id, "lighthouse")

    client.post(f"/api/entries/{entry['id']}/restore")
    assert entry["id"] in _search_ids(app_db, owned.journaler.id, "lighthouse")


@pytest.mark.usefixtures("purge_on")
def test_purged_entry_leaves_the_index(client: TestClient, app_db: Session, owned: Fixture) -> None:
    """Miss, and no orphan: a fresh entry must not inherit a purged row's freed rowid and its
    stale FTS tokens (`entry_fts_ad`)."""
    entry = _create(client, owned.journal.id, body="a Kilimanjaro expedition")
    client.post(f"/api/entries/{entry['id']}/trash")
    app_db.rollback()
    row = app_db.get(Entry, entry["id"])
    assert row is not None
    row.deleted_at = utcnow() - timedelta(days=40)
    app_db.commit()

    assert purge_expired_trash(app_db) == 1

    fresh = _create(client, owned.journal.id, body="a brand new memory entirely")
    client.post(f"/api/entries/{fresh['id']}/publish")

    ids = _search_ids(app_db, owned.journaler.id, "Kilimanjaro")
    assert ids == set()
    assert _search_ids(app_db, owned.journaler.id, "brand new memory") == {fresh["id"]}


@pytest.mark.usefixtures("purge_on")
def test_purged_entry_rowid_reuse_has_no_cross_contamination(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """A direct companion to `test_purged_entry_leaves_the_index`: that test proves no
    orphan by word choice alone (two distinctive phrases), which is weaker proof than
    actually forcing the reused-rowid condition, the way
    `test_migrations.py::test_fts_rowid_reuse_after_delete_has_no_cross_contamination` does.
    Here the purged entry is the only row in `entry`, so SQLite is guaranteed to hand its
    freed rowid to the very next insert — the case where a naive `entry_fts` maintenance
    scheme (keyed on rowid without also matching on content) would leak the old tokens."""
    entry = _create(client, owned.journal.id, body="a Patagonia glacier trek")
    app_db.rollback()
    first_rowid = app_db.execute(
        sa.text("SELECT rowid FROM entry WHERE id = :id"), {"id": entry["id"]}
    ).scalar_one()

    client.post(f"/api/entries/{entry['id']}/trash")
    app_db.rollback()
    row = app_db.get(Entry, entry["id"])
    assert row is not None
    row.deleted_at = utcnow() - timedelta(days=40)
    app_db.commit()
    assert purge_expired_trash(app_db) == 1

    fresh = _create(client, owned.journal.id, body="a Patagonia glacier trek, retold")
    client.post(f"/api/entries/{fresh['id']}/publish")
    app_db.rollback()
    second_rowid = app_db.execute(
        sa.text("SELECT rowid FROM entry WHERE id = :id"), {"id": fresh["id"]}
    ).scalar_one()

    # The reused rowid is what makes this test meaningful — without it, the assertions
    # below would hold trivially even if the old row's FTS tokens leaked onto a new rowid.
    assert second_rowid == first_rowid
    assert _search_ids(app_db, owned.journaler.id, "Patagonia") == {fresh["id"]}


def test_entry_written_through_sync_push_is_searchable(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    entry_id = new_id()
    payload = {"journal_id": owned.journal.id, "body": "a carousel painter's summer"}
    [created] = _push(client, _op("create", entry_id, payload=payload))
    assert created["status"] == "applied"
    [published] = _push(client, _op("publish", entry_id))
    assert published["status"] == "applied"

    assert entry_id in _search_ids(app_db, owned.journaler.id, "carousel")


def test_entry_edited_through_sync_push_is_searchable(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    entry = _create(client, owned.journal.id, body="a carousel painter's summer")
    published = client.post(f"/api/entries/{entry['id']}/publish").json()

    [result] = _push(
        client,
        _op(
            "update",
            entry["id"],
            payload={"body": "a lighthouse keeper's winter"},
            base_rev=published["rev"],
        ),
    )
    assert result["status"] == "applied"

    assert entry["id"] in _search_ids(app_db, owned.journaler.id, "lighthouse")
    assert entry["id"] not in _search_ids(app_db, owned.journaler.id, "carousel")


def test_conflict_copy_is_searchable_by_its_own_words(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="family", default=True)
    entry = _create(client, owned.journal.id, body="draft")
    client.post(f"/api/entries/{entry['id']}/publish")
    client.patch(f"/api/entries/{entry['id']}", json={"body": "the server's own version"})

    [result] = _push(
        client,
        _op(
            "update",
            entry["id"],
            payload={"body": "a half-finished tale about a shipwreck"},
            base_rev=entry["rev"],
        ),
    )
    assert result["status"] == "conflict"
    copy_id = result["conflict_entry"]["id"]

    assert copy_id in _search_ids(app_db, owned.journaler.id, "shipwreck")

    login_as(client, app_db, viewer)
    assert copy_id not in _search_ids(app_db, viewer.id, "shipwreck")
