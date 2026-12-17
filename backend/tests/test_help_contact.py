"""`/api/auth/help-contact`: the name is public, the phone only for a browser we have met."""

from factories import steward_client
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.requests import Request

from evertold.auth.deps import is_recognised_browser
from evertold.auth.sessions import revoke_session
from evertold.models import DeviceSession, Person
from evertold.models.people import RevokeReason

_URL = "/api/auth/help-contact"
_PHONE = "555-0100"


def _steward_with_phone(client: TestClient, db_session: Session) -> None:
    steward_client(client, name="Sam")
    person = db_session.execute(select(Person).where(Person.is_steward.is_(True))).scalar_one()
    person.phone = _PHONE
    db_session.commit()


def test_help_contact_hides_phone_from_a_stranger(client: TestClient, db_session: Session) -> None:
    _steward_with_phone(client, db_session)
    client.cookies.clear()
    body = client.get(_URL).json()

    assert body["steward_name"] == "Sam"
    assert body["phone"] is None


def test_help_contact_shows_phone_to_a_signed_in_browser(
    client: TestClient, db_session: Session
) -> None:
    _steward_with_phone(client, db_session)

    assert client.get(_URL).json()["phone"] == _PHONE


def test_help_contact_shows_phone_after_revoke(client: TestClient, db_session: Session) -> None:
    _steward_with_phone(client, db_session)
    for device in db_session.execute(select(DeviceSession)).scalars():
        revoke_session(db_session, device, reason=RevokeReason.steward)
    db_session.commit()

    assert client.get(_URL).json()["phone"] == _PHONE


def test_help_contact_shows_phone_after_logout_via_device_cookie(
    client: TestClient, db_session: Session
) -> None:
    _steward_with_phone(client, db_session)
    client.post("/api/auth/logout").raise_for_status()
    client.cookies.delete("evertold_session")

    assert client.get(_URL).json()["phone"] == _PHONE


def test_help_contact_forged_cookie_is_a_stranger(client: TestClient, db_session: Session) -> None:
    _steward_with_phone(client, db_session)
    client.cookies.clear()
    client.cookies.set("evertold_session", "forged-session-value")
    client.cookies.set("evertold_device", "forged-device-value")

    assert client.get(_URL).json()["phone"] is None


def test_is_recognised_browser_no_cookies_is_false(db_session: Session) -> None:
    request = Request({"type": "http", "headers": []})

    assert is_recognised_browser(request, db_session) is False
