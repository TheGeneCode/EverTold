"""GET /api/journals — who sees which journals."""

from factories import login_as, make_grant, make_journal, make_person
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session


def test_list_journals_requires_auth(client: TestClient) -> None:
    response = client.get("/api/journals")

    assert response.status_code == 401


def test_list_journals_mine_and_granted(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="journaler")
    viewer = make_person(app_db, name="viewer")
    stranger = make_person(app_db, name="stranger")
    journal = make_journal(app_db, journaler, title="Nan's journal")
    make_grant(app_db, journal, viewer)

    login_as(client, app_db, journaler)
    assert [j["id"] for j in client.get("/api/journals").json()] == [journal.id]

    login_as(client, app_db, viewer)
    assert [j["id"] for j in client.get("/api/journals").json()] == [journal.id]

    login_as(client, app_db, stranger)
    assert client.get("/api/journals").json() == []


def test_journal_out_shape(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="journaler")
    journal = make_journal(app_db, journaler)
    login_as(client, app_db, journaler)

    payload = client.get("/api/journals").json()[0]

    assert payload["id"] == journal.id
    assert payload["journaler_person_id"] == journaler.id
    assert payload["title"] == journal.title
    assert payload["default_audience_id"] is None
    assert payload["cadence"] == "off"
    assert payload["cadence_n"] is None
    assert payload["timezone"] == "UTC"
    assert "created_at" in payload
