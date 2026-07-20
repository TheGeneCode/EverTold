"""The session-cookie dependency: every failure mode must be an indistinguishable 401.

Real endpoints arrive in phase 5, so these tests mount a minimal app over the same
dependency rather than waiting for a route to exist.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import run_migrations
from factories import login_as, make_person
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from evertold import db
from evertold.auth.deps import CurrentPersonDep
from evertold.auth.tokens import hash_token
from evertold.config import get_settings
from evertold.models import DeviceSession, Person, utcnow

_WHOAMI_PATH = "/whoami"


def _build_probe_app() -> FastAPI:
    """A one-route app exercising `get_current_person` and nothing else."""
    app = FastAPI()

    @app.get(_WHOAMI_PATH)
    def whoami(current: CurrentPersonDep) -> dict[str, str]:
        return {"display_name": current.person.display_name, "person_id": current.person.id}

    return app


@pytest.fixture
def probe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[TestClient, Session]]:
    """A client for the probe app plus a session on the same migrated database."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.reset_engine()
    try:
        run_migrations()
        with TestClient(_build_probe_app()) as test_client, db.session_scope() as session:
            yield test_client, session
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_dependency_no_cookie_401(probe: tuple[TestClient, Session]) -> None:
    client, _ = probe

    response = client.get(_WHOAMI_PATH)

    assert response.status_code == 401
    assert response.json()["detail"] == "Not signed in"


def test_dependency_unknown_token_401(probe: tuple[TestClient, Session]) -> None:
    client, _ = probe
    client.cookies.set(get_settings().session_cookie_name, "nope")

    response = client.get(_WHOAMI_PATH)

    assert response.status_code == 401


def test_dependency_revoked_session_401(probe: tuple[TestClient, Session]) -> None:
    client, session = probe
    person = make_person(session, name="Mary")
    login_as(client, session, person)

    device_session = session.query(DeviceSession).one()
    device_session.revoked_at = utcnow()
    session.commit()

    response = client.get(_WHOAMI_PATH)

    assert response.status_code == 401


def test_failure_modes_are_indistinguishable(probe: tuple[TestClient, Session]) -> None:
    """No oracle: an attacker must not learn whether a token exists or was revoked."""
    client, session = probe
    no_cookie = client.get(_WHOAMI_PATH)

    client.cookies.set(get_settings().session_cookie_name, "nope")
    unknown = client.get(_WHOAMI_PATH)

    person = make_person(session, name="Mary")
    login_as(client, session, person)
    session.query(DeviceSession).one().revoked_at = utcnow()
    session.commit()
    revoked = client.get(_WHOAMI_PATH)

    assert no_cookie.status_code == unknown.status_code == revoked.status_code == 401
    assert no_cookie.json() == unknown.json() == revoked.json()


def test_dependency_happy_path(probe: tuple[TestClient, Session]) -> None:
    client, session = probe
    person = make_person(session, name="Mary")
    login_as(client, session, person)

    response = client.get(_WHOAMI_PATH)

    assert response.status_code == 200
    assert response.json() == {"display_name": "Mary", "person_id": person.id}


def test_dependency_does_not_touch_last_seen_at(probe: tuple[TestClient, Session]) -> None:
    """Session renewal is MVP phase 3; lookup must stay read-only for now."""
    client, session = probe
    person = make_person(session, name="Mary")
    login_as(client, session, person)
    before = session.query(DeviceSession).one().last_seen_at

    assert client.get(_WHOAMI_PATH).status_code == 200

    session.expire_all()
    assert session.query(DeviceSession).one().last_seen_at == before


def test_dependency_empty_string_cookie_401(probe: tuple[TestClient, Session]) -> None:
    """An empty cookie value is falsy exactly like a missing cookie — no hash-and-lookup."""
    client, _ = probe
    client.cookies.set(get_settings().session_cookie_name, "")

    response = client.get(_WHOAMI_PATH)

    assert response.status_code == 401
    assert response.json()["detail"] == "Not signed in"


def test_dependency_whitespace_only_cookie_401(probe: tuple[TestClient, Session]) -> None:
    """Whitespace is truthy, so it must hash-and-miss cleanly rather than crash."""
    client, _ = probe
    client.cookies.set(get_settings().session_cookie_name, "   ")

    response = client.get(_WHOAMI_PATH)

    assert response.status_code == 401
    assert response.json()["detail"] == "Not signed in"


def test_dependency_very_long_cookie_401(probe: tuple[TestClient, Session]) -> None:
    """A pathological cookie length must not crash the hash or the SQL lookup."""
    client, _ = probe
    client.cookies.set(get_settings().session_cookie_name, "x" * 50_000)

    response = client.get(_WHOAMI_PATH)

    assert response.status_code == 401
    assert response.json()["detail"] == "Not signed in"


def test_two_active_sessions_both_authenticate_independently(
    probe: tuple[TestClient, Session],
) -> None:
    """One person with two device sessions: both active tokens must work independently."""
    client, session = probe
    person = make_person(session, name="Mary")
    token_a = login_as(client, session, person, token="token-a")

    response_a = client.get(_WHOAMI_PATH)
    assert response_a.status_code == 200

    login_as(client, session, person, token="token-b")
    response_b = client.get(_WHOAMI_PATH)
    assert response_b.status_code == 200

    client.cookies.set(get_settings().session_cookie_name, token_a)
    response_a_again = client.get(_WHOAMI_PATH)
    assert response_a_again.status_code == 200


def test_revoked_session_does_not_affect_active_sibling(
    probe: tuple[TestClient, Session],
) -> None:
    """Revoking one of a person's device sessions must not affect their other sessions."""
    client, session = probe
    person = make_person(session, name="Mary")
    token_a = login_as(client, session, person, token="token-revoked")
    revoked = session.query(DeviceSession).filter_by(token_hash=hash_token(token_a)).one()
    revoked.revoked_at = utcnow()
    session.commit()

    login_as(client, session, person, token="token-active")
    response_active = client.get(_WHOAMI_PATH)
    assert response_active.status_code == 200

    client.cookies.set(get_settings().session_cookie_name, token_a)
    response_revoked = client.get(_WHOAMI_PATH)
    assert response_revoked.status_code == 401


def test_dangling_device_session_401(probe: tuple[TestClient, Session]) -> None:
    """A device session surviving its person's deletion must not authenticate anyone.

    The real FK makes this unreachable through any app write path, so we manufacture it
    directly: disable FK enforcement on this connection only, delete the person out from
    under the session, then re-enable it. The lookup request itself always runs with FK
    enforcement on (a fresh connection from the pool) — only the setup bypasses it.
    """
    client, session = probe
    person = make_person(session, name="Mary")
    login_as(client, session, person)

    session.execute(text("PRAGMA foreign_keys=OFF"))
    session.query(Person).filter(Person.id == person.id).delete()
    session.commit()
    session.execute(text("PRAGMA foreign_keys=ON"))
    session.commit()

    response = client.get(_WHOAMI_PATH)

    assert response.status_code == 401
    assert response.json()["detail"] == "Not signed in"


def test_two_clients_do_not_cross_authenticate(probe: tuple[TestClient, Session]) -> None:
    """Two people in two separate cookie jars must never see each other's identity."""
    client_a, session = probe
    person_a = make_person(session, name="Alice")
    person_b = make_person(session, name="Bob")
    login_as(client_a, session, person_a)

    client_b = TestClient(_build_probe_app())
    login_as(client_b, session, person_b)

    response_a = client_a.get(_WHOAMI_PATH)
    response_b = client_b.get(_WHOAMI_PATH)

    assert response_a.json() == {"display_name": "Alice", "person_id": person_a.id}
    assert response_b.json() == {"display_name": "Bob", "person_id": person_b.id}


def test_dev_seed_token_authenticates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The seeded dev session must work through the real auth path, not a shortcut."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_DEV_SEED", "1")
    get_settings.cache_clear()
    db.reset_engine()
    try:
        run_migrations()
        from evertold.dev_seed import ensure_dev_fixture

        with db.session_scope() as session:
            ensure_dev_fixture(session)

        with TestClient(_build_probe_app()) as client:
            client.cookies.set(get_settings().session_cookie_name, "dev-steward-token")
            response = client.get(_WHOAMI_PATH)
    finally:
        db.reset_engine()
        get_settings.cache_clear()

    assert response.status_code == 200
    assert response.json()["display_name"] == "Dev Steward"
