"""`POST /api/unsubscribe`: the only unauthenticated write in the app."""

import pytest
from factories import make_person
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.mail.prefs import ensure_unsubscribe_token
from evertold.models import Person

_URL = "/api/unsubscribe"


def _person_with_token(app_db: Session, **kwargs: object) -> tuple[Person, str]:
    person = make_person(app_db, **kwargs)
    person.email = "sam@example.com"
    app_db.commit()
    token = ensure_unsubscribe_token(app_db, person)
    return person, token


def test_unsubscribe_flips_one_toggle(client: TestClient, app_db: Session) -> None:
    person, token = _person_with_token(app_db)

    response = client.post(_URL, json={"token": token, "kind": "digest"})

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    app_db.expire_all()
    stored = app_db.get(Person, person.id)
    assert stored.notify_digest is False
    assert stored.notify_nudges is True
    assert stored.notify_answers is True


def test_unsubscribe_all_flips_every_toggle(client: TestClient, app_db: Session) -> None:
    person, token = _person_with_token(app_db)

    response = client.post(_URL, json={"token": token, "kind": "all"})

    assert response.status_code == 200
    app_db.expire_all()
    stored = app_db.get(Person, person.id)
    assert stored.notify_digest is False
    assert stored.notify_nudges is False
    assert stored.notify_answers is False
    assert stored.notify_asked is False


def test_unsubscribe_asked_flips_only_that_toggle(client: TestClient, app_db: Session) -> None:
    person, token = _person_with_token(app_db)

    response = client.post(_URL, json={"token": token, "kind": "asked"})

    assert response.status_code == 200
    app_db.expire_all()
    stored = app_db.get(Person, person.id)
    assert stored.notify_asked is False
    assert stored.notify_digest is True
    assert stored.notify_nudges is True
    assert stored.notify_answers is True


def test_unsubscribe_all_covers_asked(client: TestClient, app_db: Session) -> None:
    person, token = _person_with_token(app_db)

    response = client.post(_URL, json={"token": token, "kind": "all"})

    assert response.status_code == 200
    app_db.expire_all()
    assert app_db.get(Person, person.id).notify_asked is False


def test_unsubscribe_is_idempotent(client: TestClient, app_db: Session) -> None:
    person, token = _person_with_token(app_db)

    first = client.post(_URL, json={"token": token, "kind": "digest"})
    second = client.post(_URL, json={"token": token, "kind": "digest"})

    assert first.status_code == 200
    assert second.status_code == 200
    app_db.expire_all()
    assert app_db.get(Person, person.id).notify_digest is False


def test_unsubscribe_needs_no_session(client: TestClient, app_db: Session) -> None:
    _, token = _person_with_token(app_db)

    response = client.post(_URL, json={"token": token, "kind": "digest"})

    assert response.status_code == 200
    assert "session" not in client.cookies


def test_unsubscribe_hides_an_unknown_token(client: TestClient, app_db: Session) -> None:
    person, _ = _person_with_token(app_db)
    known_success = client.post(_URL, json={"token": "some-other-token", "kind": "digest"})

    response = client.post(_URL, json={"token": "nope", "kind": "digest"})

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert response.json() == known_success.json()
    app_db.expire_all()
    assert app_db.get(Person, person.id).notify_digest is True


def test_unsubscribe_rejects_a_bad_kind(client: TestClient, app_db: Session) -> None:
    _, token = _person_with_token(app_db)

    response = client.post(_URL, json={"token": token, "kind": "everything"})

    assert response.status_code == 422


def test_unsubscribe_is_rate_limited(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_UNSUBSCRIBE_ATTEMPTS_PER_HOUR", "2")
    get_settings.cache_clear()
    _, token = _person_with_token(app_db)

    statuses = [
        client.post(_URL, json={"token": token, "kind": "digest"}).status_code for _ in range(3)
    ]

    assert statuses[-1] == 429


def test_unsubscribe_cannot_turn_anything_on(client: TestClient, app_db: Session) -> None:
    person, token = _person_with_token(app_db)
    person.notify_digest = False
    app_db.commit()

    response = client.post(_URL, json={"token": token, "kind": "digest"})

    assert response.status_code == 200
    app_db.expire_all()
    assert app_db.get(Person, person.id).notify_digest is False


def test_unsubscribe_allows_exactly_the_configured_limit_then_blocks(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The existing rate-limit test only checks that the 3rd of 3 requests under a limit
    of 2 is blocked. This pins the other half of the fixed-window boundary: attempts
    1..max_attempts must all succeed, and only max_attempts+1 trips the limiter — an
    off-by-one here would either block a legitimate last attempt or let one extra
    through."""
    monkeypatch.setenv("EVERTOLD_UNSUBSCRIBE_ATTEMPTS_PER_HOUR", "3")
    get_settings.cache_clear()
    _, token = _person_with_token(app_db)

    statuses = [
        client.post(_URL, json={"token": token, "kind": "digest"}).status_code for _ in range(4)
    ]

    assert statuses == [200, 200, 200, 429]


def test_unsubscribe_rejects_a_missing_token(client: TestClient, app_db: Session) -> None:
    _person_with_token(app_db)

    response = client.post(_URL, json={"kind": "digest"})

    assert response.status_code == 422


def test_unsubscribe_rejects_a_missing_kind(client: TestClient, app_db: Session) -> None:
    _, token = _person_with_token(app_db)

    response = client.post(_URL, json={"token": token})

    assert response.status_code == 422


def test_unsubscribe_handles_an_extremely_long_token_without_crashing(
    client: TestClient, app_db: Session
) -> None:
    """A token far longer than any real 32-byte-urlsafe token must still resolve to the
    same non-oracle 200, not a 500 from a database-layer length limit."""
    huge_token = "a" * 100_000

    response = client.post(_URL, json={"token": huge_token, "kind": "digest"})

    assert response.status_code == 200
    assert response.json() == {"ok": True}
