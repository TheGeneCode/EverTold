"""Writer-only share targets on `EntryOut`, and re-saves that keep inert person shares."""

from dataclasses import dataclass
from typing import Any

import pytest
import sqlalchemy as sa
from factories import (
    login_as,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    make_prompt,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.journals.service import ShareTargets, share_targets_for
from evertold.models import EntryShare, Journal, Person, Visibility
from evertold.models.base import new_id
from evertold.people.service import revoke_viewer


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


def _share(client: TestClient, entry_id: str, **body: object) -> Any:  # noqa: ANN401 - httpx is not a direct dependency
    return client.put(f"/api/entries/{entry_id}/visibility", json={"visibility": "custom", **body})


def _published(client: TestClient, journal_id: str) -> str:
    entry_id = _create(client, journal_id, body="a memory")["id"]
    assert client.post(f"/api/entries/{entry_id}/publish").status_code == 200
    return entry_id


def _share_rows(session: Session, entry_id: str) -> list[tuple[str | None, str | None]]:
    session.rollback()
    rows = session.execute(
        sa.select(EntryShare.audience_id, EntryShare.person_id).where(
            EntryShare.entry_id == entry_id
        )
    ).all()
    return sorted(((a, p) for a, p in rows), key=str)


# ------------------------------------------------------------ share_targets_for (pure)


def test_share_targets_for_empty_ids_returns_empty_dict(db_session: Session) -> None:
    assert share_targets_for(db_session, []) == {}


def test_share_targets_for_entry_without_rows_maps_to_empty(db_session: Session) -> None:
    journal = make_journal(db_session, make_person(db_session))
    entry = make_entry(db_session, journal)

    assert share_targets_for(db_session, [entry.id]) == {entry.id: ShareTargets((), ())}


def test_share_targets_for_splits_and_sorts(db_session: Session) -> None:
    owner = make_person(db_session)
    journal = make_journal(db_session, owner)
    entry = make_entry(db_session, journal, visibility=Visibility.custom)
    people = sorted([make_person(db_session).id for _ in range(2)])
    audiences = sorted(make_audience(db_session, journal, [], name=f"a{n}").id for n in range(2))
    db_session.add_all(
        [EntryShare(entry_id=entry.id, person_id=pid) for pid in reversed(people)]
        + [EntryShare(entry_id=entry.id, audience_id=aid) for aid in reversed(audiences)]
    )
    db_session.commit()

    result = share_targets_for(db_session, [entry.id])

    assert result == {entry.id: ShareTargets(tuple(audiences), tuple(people))}


# ------------------------------------------------------------------ endpoints


def test_writer_get_custom_entry_sees_targets(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    direct = make_person(app_db, name="direct")
    make_grant(app_db, owned.journal, direct)
    close = make_audience(app_db, owned.journal, [], name="close")
    entry_id = _published(client, owned.journal.id)
    shared = _share(client, entry_id, audience_ids=[close.id], person_ids=[direct.id])
    assert shared.status_code == 200

    body = client.get(f"/api/entries/{entry_id}").json()

    assert body["audience_ids"] == [close.id]
    assert body["person_ids"] == [direct.id]


def test_set_visibility_response_reflects_new_targets_not_stale(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    direct = make_person(app_db, name="direct")
    other = make_person(app_db, name="other")
    make_grant(app_db, owned.journal, direct)
    make_grant(app_db, owned.journal, other)
    close = make_audience(app_db, owned.journal, [], name="close")
    entry_id = _published(client, owned.journal.id)
    _share(client, entry_id, audience_ids=[close.id], person_ids=[direct.id])

    response = _share(client, entry_id, person_ids=[other.id])

    assert response.status_code == 200
    body = response.json()
    assert body["person_ids"] == [other.id]
    assert body["audience_ids"] == []


def test_standing_entry_writer_sees_empty_lists(client: TestClient, owned: Fixture) -> None:
    entry_id = _published(client, owned.journal.id)

    body = client.get(f"/api/entries/{entry_id}").json()

    assert body["audience_ids"] == []
    assert body["person_ids"] == []


def test_viewer_get_shared_entry_gets_null_targets(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    direct = make_person(app_db, name="direct")
    make_grant(app_db, owned.journal, direct)
    entry_id = _published(client, owned.journal.id)
    _share(client, entry_id, person_ids=[direct.id])

    login_as(client, app_db, direct)
    response = client.get(f"/api/entries/{entry_id}")

    assert response.status_code == 200
    assert response.json()["audience_ids"] is None
    assert response.json()["person_ids"] is None


def test_list_entries_writer_lists_viewer_null(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    direct = make_person(app_db, name="direct")
    make_grant(app_db, owned.journal, direct)
    entry_id = _published(client, owned.journal.id)
    _share(client, entry_id, person_ids=[direct.id])
    url = f"/api/journals/{owned.journal.id}/entries"

    [writer_item] = client.get(url).json()["items"]
    login_as(client, app_db, direct)
    [viewer_item] = client.get(url).json()["items"]

    assert writer_item["person_ids"] == [direct.id]
    assert writer_item["audience_ids"] == []
    assert viewer_item["person_ids"] is None
    assert viewer_item["audience_ids"] is None


def test_sync_pull_writer_sees_targets_viewer_null(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    direct = make_person(app_db, name="direct")
    make_grant(app_db, owned.journal, direct)
    entry_id = _published(client, owned.journal.id)
    _share(client, entry_id, person_ids=[direct.id])

    [writer_entry] = client.post("/api/sync/pull", json={"cursor": 0}).json()["entries"]
    login_as(client, app_db, direct)
    [viewer_entry] = client.post("/api/sync/pull", json={"cursor": 0}).json()["entries"]

    assert writer_entry["person_ids"] == [direct.id]
    assert writer_entry["audience_ids"] == []
    assert viewer_entry["person_ids"] is None
    assert viewer_entry["audience_ids"] is None


def test_sync_push_set_visibility_result_carries_targets(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    direct = make_person(app_db, name="direct")
    make_grant(app_db, owned.journal, direct)
    entry_id = _published(client, owned.journal.id)
    op = {
        "op_id": new_id(),
        "entity": "entry",
        "action": "set_visibility",
        "entity_id": entry_id,
        "payload": {"visibility": "custom", "audience_ids": [], "person_ids": [direct.id]},
    }

    response = client.post("/api/sync/push", json={"ops": [op]})

    assert response.status_code == 200, response.text
    [result] = response.json()["results"]
    assert result["status"] == "applied"
    assert result["entry"]["person_ids"] == [direct.id]


def test_narrowed_answer_create_reports_asker(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    asker = make_person(app_db, name="asker")
    make_grant(app_db, owned.journal, asker)
    prompt = make_prompt(app_db, owned.journal, author_person_id=asker.id)

    entry = _create(client, owned.journal.id, body="answer", answered_prompt_id=prompt.id)

    assert entry["visibility"] == "custom"
    assert entry["person_ids"] == [asker.id]


def test_sync_push_conflict_results_carry_targets_for_original_and_copy(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    direct = make_person(app_db, name="direct")
    make_grant(app_db, owned.journal, direct)
    entry_id = _published(client, owned.journal.id)
    _share(client, entry_id, person_ids=[direct.id])
    op = {
        "op_id": new_id(),
        "entity": "entry",
        "action": "update",
        "entity_id": entry_id,
        "payload": {"body": "offline edit"},
        "base_rev": 1,
    }

    response = client.post("/api/sync/push", json={"ops": [op]})

    assert response.status_code == 200, response.text
    [result] = response.json()["results"]
    assert result["status"] == "conflict"
    assert result["entry"]["person_ids"] == [direct.id]
    assert result["conflict_entry"]["person_ids"] == []
    assert result["conflict_entry"]["audience_ids"] == []


def test_sync_push_set_visibility_replay_keeps_targets(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    direct = make_person(app_db, name="direct")
    make_grant(app_db, owned.journal, direct)
    entry_id = _published(client, owned.journal.id)
    op = {
        "op_id": new_id(),
        "entity": "entry",
        "action": "set_visibility",
        "entity_id": entry_id,
        "payload": {"visibility": "custom", "audience_ids": [], "person_ids": [direct.id]},
    }
    client.post("/api/sync/push", json={"ops": [op]})

    response = client.post("/api/sync/push", json={"ops": [op]})

    assert response.status_code == 200, response.text
    [result] = response.json()["results"]
    assert result["entry"]["person_ids"] == [direct.id]
    assert _share_rows(app_db, entry_id) == [(None, direct.id)]


# ------------------------------------------------- re-save of inert (revoked) shares


def test_resave_keeps_share_for_revoked_person(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    direct = make_person(app_db, name="direct")
    kept = make_person(app_db, name="kept")
    newcomer = make_person(app_db, name="newcomer")
    for person in (direct, kept, newcomer):
        make_grant(app_db, owned.journal, person)
    entry_id = _published(client, owned.journal.id)
    _share(client, entry_id, person_ids=[direct.id, kept.id])
    revoke_viewer(app_db, journal_id=owned.journal.id, person_id=direct.id)

    response = _share(client, entry_id, person_ids=[direct.id, kept.id, newcomer.id])

    assert response.status_code == 200, response.text
    assert _share_rows(app_db, entry_id) == sorted(
        [(None, direct.id), (None, kept.id), (None, newcomer.id)], key=str
    )
    login_as(client, app_db, direct)
    assert client.get(f"/api/entries/{entry_id}").status_code == 404


def test_new_ungranted_person_still_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    kept = make_person(app_db, name="kept")
    stranger = make_person(app_db, name="stranger")
    make_grant(app_db, owned.journal, kept)
    entry_id = _published(client, owned.journal.id)
    _share(client, entry_id, person_ids=[kept.id])

    response = _share(client, entry_id, person_ids=[kept.id, stranger.id])

    assert response.status_code == 400
    assert _share_rows(app_db, entry_id) == [(None, kept.id)]
