"""`GET/PATCH /api/me/notifications`: self-service email preferences."""

from factories import login_as, make_person
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.models import Person


def test_get_prefs_returns_defaults(client: TestClient, app_db: Session) -> None:
    person = make_person(app_db, name="Viewer")
    person.email = "viewer@example.com"
    app_db.commit()
    login_as(client, app_db, person)

    response = client.get("/api/me/notifications")

    assert response.status_code == 200
    assert response.json() == {
        "email": "viewer@example.com",
        "nudge": True,
        "digest": True,
        "answered": True,
        "asked": True,
    }


def test_patch_prefs_is_set_only(client: TestClient, app_db: Session) -> None:
    person = make_person(app_db, name="Viewer")
    person.email = "viewer@example.com"
    app_db.commit()
    login_as(client, app_db, person)

    response = client.patch("/api/me/notifications", json={"digest": False})

    assert response.status_code == 200
    body = response.json()
    assert body["digest"] is False
    assert body["nudge"] is True
    assert body["answered"] is True
    assert body["asked"] is True
    app_db.expire_all()
    stored = app_db.get(Person, person.id)
    assert stored.notify_digest is False
    assert stored.notify_nudges is True
    assert stored.notify_answers is True
    assert stored.notify_asked is True


def test_patch_prefs_requires_a_session(client: TestClient) -> None:
    response = client.patch("/api/me/notifications", json={"digest": False})

    assert response.status_code == 401


def test_get_prefs_requires_a_session(client: TestClient) -> None:
    response = client.get("/api/me/notifications")

    assert response.status_code == 401


def test_patch_prefs_with_an_empty_body_changes_nothing(
    client: TestClient, app_db: Session
) -> None:
    """`model_fields_set` is empty for `{}`, so `changed` stays False end to end — the
    set-only PATCH must be a true no-op rather than, say, treating omitted keys as False."""
    person = make_person(app_db, name="Viewer")
    person.email = "viewer@example.com"
    app_db.commit()
    login_as(client, app_db, person)

    response = client.patch("/api/me/notifications", json={})

    assert response.status_code == 200
    assert response.json() == {
        "email": "viewer@example.com",
        "nudge": True,
        "digest": True,
        "answered": True,
        "asked": True,
    }
    app_db.expire_all()
    stored = app_db.get(Person, person.id)
    assert stored.notify_nudges is True
    assert stored.notify_digest is True
    assert stored.notify_answers is True
    assert stored.notify_asked is True


def test_patch_prefs_can_set_every_toggle_in_one_request(
    client: TestClient, app_db: Session
) -> None:
    person = make_person(app_db, name="Viewer")
    person.email = "viewer@example.com"
    app_db.commit()
    login_as(client, app_db, person)

    response = client.patch(
        "/api/me/notifications",
        json={"nudge": False, "digest": False, "answered": False, "asked": False},
    )

    assert response.status_code == 200
    assert response.json() == {
        "email": "viewer@example.com",
        "nudge": False,
        "digest": False,
        "answered": False,
        "asked": False,
    }
    app_db.expire_all()
    stored = app_db.get(Person, person.id)
    assert stored.notify_nudges is False
    assert stored.notify_digest is False
    assert stored.notify_answers is False
    assert stored.notify_asked is False


def test_me_notifications_patch_sets_asked(client: TestClient, app_db: Session) -> None:
    person = make_person(app_db, name="Viewer")
    person.email = "viewer@example.com"
    app_db.commit()
    login_as(client, app_db, person)

    response = client.patch("/api/me/notifications", json={"asked": False})

    assert response.status_code == 200
    body = response.json()
    assert body["asked"] is False
    assert body["nudge"] is True
    app_db.expire_all()
    stored = app_db.get(Person, person.id)
    assert stored.notify_asked is False
    assert stored.notify_nudges is True


def test_patch_prefs_rejects_a_non_boolean_value(client: TestClient, app_db: Session) -> None:
    """Pydantic v2's lax bool coercion accepts strings like "yes"/"true"/"1", so this uses a
    list — a shape no lax-bool coercion rule accepts — to pin genuine invalid-type rejection."""
    person = make_person(app_db, name="Viewer")
    person.email = "viewer@example.com"
    app_db.commit()
    login_as(client, app_db, person)

    response = client.patch("/api/me/notifications", json={"digest": []})

    assert response.status_code == 422
    app_db.expire_all()
    assert app_db.get(Person, person.id).notify_digest is True
