"""Bootstrap, password login, and the sliding session window.

These drive the real `/api/auth/*` routes rather than a probe app, because the cookie
flags and the renewal `Set-Cookie` are part of what is being asserted.
"""

import logging
import threading
from datetime import timedelta

import pytest
from factories import SETUP_CODE, login_as, make_link, make_person, make_steward, steward_client
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from evertold import db
from evertold.auth import sessions as sessions_module
from evertold.auth.deps import CurrentPerson, get_current_steward, resolve_current_person
from evertold.auth.passwords import MIN_PASSWORD_LENGTH, hash_password
from evertold.auth.ratelimit import RateLimit, RateLimiter, client_bucket
from evertold.auth.sessions import (
    _adoptable_session,
    _well_formed_device_key,
    adopt_or_create_session,
    create_device_session,
    device_label,
    is_expired,
    new_device_key,
    revoke_session,
    should_touch,
)
from evertold.auth.tokens import hash_token
from evertold.config import get_settings
from evertold.models import DeviceSession, LinkPurpose, Person, RevokeReason
from evertold.models.base import utcnow

_PASSWORD = "correct-horse-battery"
_STATUS = "/api/auth/status"
_BOOTSTRAP = "/api/auth/bootstrap"
_LOGIN = "/api/auth/login"
_LOGOUT = "/api/auth/logout"
_ME = "/api/auth/me"


def _bootstrap(client: TestClient, *, name: str = "Sam", password: str = _PASSWORD):  # noqa: ANN202
    return client.post(
        _BOOTSTRAP, json={"display_name": name, "password": password, "setup_code": SETUP_CODE}
    )


def _session_cookie(response) -> str | None:  # noqa: ANN001 — httpx Response
    """The raw `Set-Cookie` header for the session cookie, if the response set one."""
    name = get_settings().session_cookie_name
    return next(
        (
            value
            for key, value in response.headers.multi_items()
            if key.lower() == "set-cookie" and value.startswith(f"{name}=")
        ),
        None,
    )


def _device_cookie(response) -> str | None:  # noqa: ANN001 — httpx Response
    """The raw `Set-Cookie` header for the device cookie, if the response set one."""
    name = get_settings().device_cookie_name
    return next(
        (
            value
            for key, value in response.headers.multi_items()
            if key.lower() == "set-cookie" and value.startswith(f"{name}=")
        ),
        None,
    )


# --- bootstrap ---------------------------------------------------------------------


def test_bootstrap_creates_steward_and_signs_in(client: TestClient) -> None:
    response = _bootstrap(client)

    assert response.status_code == 200
    assert response.json()["is_steward"] is True
    assert _session_cookie(response) is not None
    assert client.get(_ME).status_code == 200


def test_bootstrap_is_refused_once_a_steward_exists(client: TestClient, app_db: Session) -> None:
    assert _bootstrap(client).status_code == 200

    second = _bootstrap(client, name="Impostor")

    assert second.status_code == 409
    assert app_db.query(Person).count() == 1


def test_bootstrap_rejects_a_short_password(client: TestClient, app_db: Session) -> None:
    response = _bootstrap(client, password="short")

    assert response.status_code == 422
    assert app_db.query(Person).count() == 0


def test_password_hash_is_argon2_not_the_raw_password(client: TestClient, app_db: Session) -> None:
    _bootstrap(client)

    stored = app_db.query(Person).one().password_hash

    assert stored is not None
    assert stored.startswith("$argon2")
    assert _PASSWORD not in stored


def test_session_token_is_stored_hashed_only(client: TestClient, app_db: Session) -> None:
    response = _bootstrap(client)
    raw = response.cookies[get_settings().session_cookie_name]

    hashes = [row.token_hash for row in app_db.query(DeviceSession).all()]

    assert raw not in hashes
    assert hashes.count(hash_token(raw)) == 1


# --- login -------------------------------------------------------------------------


def test_login_succeeds_for_the_steward(client: TestClient, app_db: Session) -> None:
    make_steward(app_db, name="Sam", password=_PASSWORD)

    response = client.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})

    assert response.status_code == 200
    assert _session_cookie(response) is not None
    assert app_db.query(DeviceSession).count() == 1


def test_login_rejects_a_wrong_password_uniformly(client: TestClient, app_db: Session) -> None:
    make_steward(app_db, name="Sam", password=_PASSWORD)

    response = client.post(_LOGIN, json={"display_name": "Sam", "password": "wrong-wrong-wrong"})

    assert response.status_code == 401
    assert response.json()["detail"] == "That name and password don't match."


def test_login_rejects_an_unknown_name_with_the_same_message(
    client: TestClient, app_db: Session
) -> None:
    """No oracle: an attacker must not learn which Steward names exist."""
    make_steward(app_db, name="Sam", password=_PASSWORD)

    wrong_password = client.post(
        _LOGIN, json={"display_name": "Sam", "password": "wrong-wrong-wrong"}
    )
    unknown_name = client.post(
        _LOGIN, json={"display_name": "Nobody", "password": "wrong-wrong-wrong"}
    )

    assert wrong_password.status_code == unknown_name.status_code == 401
    assert wrong_password.json() == unknown_name.json()


def test_login_refuses_a_non_steward_person(client: TestClient, app_db: Session) -> None:
    """A Journaler can never password-login, even with a real hash on their row."""
    person = make_person(app_db, name="Grandma")
    person.password_hash = hash_password(_PASSWORD)
    app_db.commit()

    response = client.post(_LOGIN, json={"display_name": "Grandma", "password": _PASSWORD})

    assert response.status_code == 401
    assert app_db.query(DeviceSession).count() == 0


def test_login_is_rate_limited(client: TestClient, app_db: Session) -> None:
    make_steward(app_db, name="Sam", password=_PASSWORD)
    attempts = get_settings().login_attempts_per_hour

    statuses = [
        client.post(_LOGIN, json={"display_name": "Sam", "password": "nope-nope-nope"}).status_code
        for _ in range(attempts + 1)
    ]

    assert statuses[-1] == 429
    assert statuses[0] == 401


# --- PATCH /me: the viewer's optional email ------------------------------------------


def test_patch_me_saves_an_email(client: TestClient, app_db: Session) -> None:
    person = make_person(app_db, name="Uncle Ray")
    login_as(client, app_db, person)

    response = client.patch(_ME, json={"email": "ray@example.com"})

    assert response.status_code == 200
    assert response.json()["email"] == "ray@example.com"
    app_db.expire_all()
    assert app_db.get(Person, person.id).email == "ray@example.com"


def test_patch_me_clears_an_email_with_an_explicit_null(
    client: TestClient, app_db: Session
) -> None:
    """ "Actually, don't email me" has to be expressible."""
    person = make_person(app_db, name="Uncle Ray")
    person.email = "ray@example.com"
    app_db.commit()
    login_as(client, app_db, person)

    assert client.patch(_ME, json={"email": None}).json()["email"] is None


def test_patch_me_leaves_the_email_alone_when_omitted(client: TestClient, app_db: Session) -> None:
    person = make_person(app_db, name="Uncle Ray")
    person.email = "ray@example.com"
    app_db.commit()
    login_as(client, app_db, person)

    assert client.patch(_ME, json={}).json()["email"] == "ray@example.com"


def test_patch_me_treats_blank_as_cleared(client: TestClient, app_db: Session) -> None:
    person = make_person(app_db, name="Uncle Ray")
    person.email = "ray@example.com"
    app_db.commit()
    login_as(client, app_db, person)

    assert client.patch(_ME, json={"email": "   "}).json()["email"] is None


def test_patch_me_rejects_something_that_is_not_an_address(
    client: TestClient, app_db: Session
) -> None:
    person = make_person(app_db, name="Uncle Ray")
    login_as(client, app_db, person)

    assert client.patch(_ME, json={"email": "not-an-address"}).status_code == 422


def test_patch_me_requires_a_session(client: TestClient) -> None:
    assert client.patch(_ME, json={"email": "ray@example.com"}).status_code == 401


def test_patch_me_only_ever_edits_the_callers_own_row(client: TestClient, app_db: Session) -> None:
    """The handler edits `current.person` straight from the session dependency; this pins
    that there is no path — no shared row, no id confusion — by which signing in as one
    person can touch another person's email."""
    person_a = make_person(app_db, name="Alice")
    person_a.email = "alice@example.com"
    person_b = make_person(app_db, name="Bob")
    person_b.email = "bob@example.com"
    app_db.commit()

    login_as(client, app_db, person_a)
    response_a = client.patch(_ME, json={"email": "alice-new@example.com"})

    assert response_a.status_code == 200
    assert response_a.json()["email"] == "alice-new@example.com"
    app_db.expire_all()
    assert app_db.get(Person, person_a.id).email == "alice-new@example.com"
    assert app_db.get(Person, person_b.id).email == "bob@example.com"

    login_as(client, app_db, person_b)
    response_b = client.patch(_ME, json={"email": None})

    assert response_b.status_code == 200
    assert response_b.json()["email"] is None
    app_db.expire_all()
    assert app_db.get(Person, person_b.id).email is None
    # B clearing their own email must not touch A's already-changed one.
    assert app_db.get(Person, person_a.id).email == "alice-new@example.com"


@pytest.mark.parametrize(
    ("email", "expected"),
    [
        pytest.param("a@b@c", "a@b@c", id="multiple-at-signs"),
        pytest.param("@", "@", id="lone-at-sign"),
        pytest.param("üñïçødé@example.com", "üñïçødé@example.com", id="unicode-local-part"),
        pytest.param("  ray@example.com  ", "ray@example.com", id="surrounding-whitespace-trims"),
        pytest.param(
            "a" * 10_000 + "@example.com",
            "a" * 10_000 + "@example.com",
            id="very-long-address-no-max-length",
        ),
    ],
)
def test_patch_me_email_shape_check_boundaries(
    client: TestClient, app_db: Session, email: str, expected: str
) -> None:
    """`normalize_optional_email` is a deliberate shape check, not real email validation —
    pin exactly what it accepts (multiple '@', a lone '@', unicode, and no length ceiling
    since `Person.email` is an unbounded SQLite TEXT column) so a future tightening of the
    validator is a decision, not an accident."""
    person = make_person(app_db, name="Uncle Ray")
    login_as(client, app_db, person)

    response = client.patch(_ME, json={"email": email})

    assert response.status_code == 200
    assert response.json()["email"] == expected
    app_db.expire_all()
    assert app_db.get(Person, person.id).email == expected


# --- session lifetime --------------------------------------------------------------


def _age_session(session: Session, *, days: float) -> DeviceSession:
    device_session = session.execute(select(DeviceSession)).scalars().one()
    device_session.last_seen_at = utcnow() - timedelta(days=days)
    session.commit()
    return device_session


def test_expired_session_is_rejected(client: TestClient, app_db: Session) -> None:
    person = make_person(app_db, name="Grandma")
    login_as(client, app_db, person)
    _age_session(app_db, days=400)

    response = client.get(_ME)

    assert response.status_code == 401
    assert response.json()["detail"] == "Not signed in"


def test_steward_session_expires_on_the_shorter_window(client: TestClient, app_db: Session) -> None:
    """31 days kills a Steward session while an elder's is good for ~13 months."""
    steward = make_steward(app_db, name="Sam")
    login_as(client, app_db, steward, token="steward-token")
    _age_session(app_db, days=31)

    assert client.get(_ME).status_code == 401

    elder = make_person(app_db, name="Grandma")
    login_as(client, app_db, elder, token="elder-token")
    elder_session = app_db.execute(
        select(DeviceSession).where(DeviceSession.token_hash == hash_token("elder-token"))
    ).scalar_one()
    elder_session.last_seen_at = utcnow() - timedelta(days=31)
    app_db.commit()

    assert client.get(_ME).status_code == 200


def test_session_is_touched_after_the_interval(client: TestClient, app_db: Session) -> None:
    person = make_person(app_db, name="Grandma")
    login_as(client, app_db, person)
    before = _age_session(app_db, days=2 / 24).last_seen_at

    response = client.get(_ME)

    assert response.status_code == 200
    assert _session_cookie(response) is not None
    app_db.expire_all()
    assert app_db.execute(select(DeviceSession)).scalars().one().last_seen_at > before


def test_session_is_not_touched_within_the_interval(client: TestClient, app_db: Session) -> None:
    """Renewal is throttled: a fresh session costs no write and sets no cookie."""
    person = make_person(app_db, name="Grandma")
    login_as(client, app_db, person)
    before = app_db.execute(select(DeviceSession)).scalars().one().last_seen_at

    response = client.get(_ME)

    assert response.status_code == 200
    assert _session_cookie(response) is None
    app_db.expire_all()
    assert app_db.execute(select(DeviceSession)).scalars().one().last_seen_at == before


def test_revoked_session_is_rejected(client: TestClient, app_db: Session) -> None:
    person = make_person(app_db, name="Grandma")
    login_as(client, app_db, person)
    revoke_session(
        app_db, app_db.execute(select(DeviceSession)).scalars().one(), reason=RevokeReason.steward
    )

    response = client.get(_ME)

    assert response.status_code == 401
    assert response.json()["detail"] == "Not signed in"


def test_logout_revokes_and_clears_the_cookie(client: TestClient, app_db: Session) -> None:
    _bootstrap(client)

    response = client.post(_LOGOUT)

    assert response.status_code == 204
    app_db.expire_all()
    device = app_db.execute(select(DeviceSession)).scalars().one()
    assert device.revoked_at is not None
    assert device.revoked_reason is RevokeReason.signed_out
    assert client.get(_ME).status_code == 401


# --- revoke_session reason provenance -----------------------------------------------


def test_password_reset_records_password_reset_reason(client: TestClient, app_db: Session) -> None:
    sam = make_steward(app_db, name="Sam", password=_PASSWORD)
    login_as(client, app_db, sam, token="device-a")
    other_device = TestClient(client.app, base_url="https://testserver")
    login_as(other_device, app_db, sam, token="device-b")
    _, raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)

    response = client.post(
        "/api/auth/reset", json={"token": raw, "password": "new-correct-horse-9"}
    )

    assert response.status_code == 200
    app_db.expire_all()
    sessions = (
        app_db.execute(select(DeviceSession).where(DeviceSession.person_id == sam.id))
        .scalars()
        .all()
    )
    revoked = [s for s in sessions if s.revoked_at is not None]
    live = [s for s in sessions if s.revoked_at is None]
    assert len(revoked) == 2
    assert all(s.revoked_reason is RevokeReason.password_reset for s in revoked)
    # The browser doing the reset gets a fresh live row, as today.
    assert len(live) == 1
    assert live[0].revoked_reason is None


def test_remove_person_records_person_removed_reason(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    created = client.post("/api/admin/people/journaler", json={"display_name": "Grandma"})
    assert created.status_code == 201
    person_id = created.json()["person"]["id"]
    grandma = app_db.get(Person, person_id)
    login_as(TestClient(client.app, base_url="https://testserver"), app_db, grandma)

    response = client.delete(f"/api/admin/people/{person_id}")

    assert response.status_code == 200
    app_db.expire_all()
    device = (
        app_db.execute(select(DeviceSession).where(DeviceSession.person_id == person_id))
        .scalars()
        .one()
    )
    assert device.revoked_reason is RevokeReason.person_removed


def test_re_revoking_keeps_the_first_reason(app_db: Session) -> None:
    person = make_person(app_db, name="Grandma")
    device = DeviceSession(person_id=person.id, token_hash=hash_token("t"), label="test device")
    app_db.add(device)
    app_db.commit()

    revoke_session(app_db, device, reason=RevokeReason.steward)
    first_revoked_at = device.revoked_at

    revoke_session(app_db, device, reason=RevokeReason.person_removed)

    assert device.revoked_reason is RevokeReason.steward
    assert device.revoked_at == first_revoked_at


def test_live_session_has_no_revoke_reason(client: TestClient, app_db: Session) -> None:
    _bootstrap(client)

    device = app_db.execute(select(DeviceSession)).scalars().one()

    assert device.revoked_at is None
    assert device.revoked_reason is None


def test_device_key_hash_defaults_to_null_for_a_keyless_session(app_db: Session) -> None:
    """`create_device_session` is the minting primitive seeders call directly, with no
    browser and so no device key — Phase 3's `device_key_hash` kwarg must default to null
    rather than requiring every caller to pass one. A real sign-in through `/bootstrap`
    always carries a device key now (`test_the_device_key_is_stored_hashed_only`)."""
    person = make_person(app_db, name="Grandma")

    device, _raw_token = create_device_session(app_db, person, label="test device")

    assert device.device_key_hash is None


def test_revoked_reason_check_rejects_an_unknown_value(client: TestClient, app_db: Session) -> None:
    """Proves the enum CHECK actually reached the database, not just Python."""
    _bootstrap(client)
    device = app_db.execute(select(DeviceSession)).scalars().one()

    with pytest.raises(IntegrityError):
        app_db.execute(
            text("UPDATE device_session SET revoked_reason = 'whatever' WHERE id = :id"),
            {"id": device.id},
        )
        app_db.commit()


# --- device reuse ---------------------------------------------------------------------


def test_signing_out_and_back_in_reuses_one_row(client: TestClient, app_db: Session) -> None:
    make_steward(app_db, name="Sam", password=_PASSWORD)
    client.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})

    client.post(_LOGOUT)
    response = client.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})

    assert response.status_code == 200
    app_db.expire_all()
    devices = app_db.execute(select(DeviceSession)).scalars().all()
    assert len(devices) == 1
    assert devices[0].revoked_at is None
    assert devices[0].revoked_reason is None


def test_reuse_keeps_a_stewards_rename(client: TestClient, app_db: Session) -> None:
    steward = steward_client(client)
    device_id = app_db.execute(select(DeviceSession)).scalars().one().id
    rename = client.patch(f"/api/admin/devices/{device_id}", json={"label": "Sam's laptop"})
    assert rename.status_code == 200

    client.post(_LOGOUT)
    client.post(_LOGIN, json={"display_name": steward["display_name"], "password": _PASSWORD})

    app_db.expire_all()
    device = app_db.execute(select(DeviceSession)).scalars().one()
    assert device.label == "Sam's laptop"


def test_reuse_keeps_the_row_id(client: TestClient, app_db: Session) -> None:
    make_steward(app_db, name="Sam", password=_PASSWORD)
    client.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})
    app_db.expire_all()
    original = app_db.execute(select(DeviceSession)).scalars().one()
    original_id = original.id
    original_created_at = original.created_at
    original_last_seen_at = original.last_seen_at

    client.post(_LOGOUT)
    client.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})

    app_db.expire_all()
    device = app_db.execute(select(DeviceSession)).scalars().one()
    assert device.id == original_id
    assert device.created_at == original_created_at
    assert device.last_seen_at > original_last_seen_at


def test_reuse_issues_a_fresh_session_token(client: TestClient, app_db: Session) -> None:
    make_steward(app_db, name="Sam", password=_PASSWORD)
    first = client.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})
    first_token = first.cookies[get_settings().session_cookie_name]

    client.post(_LOGOUT)
    second = client.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})
    second_token = second.cookies[get_settings().session_cookie_name]

    assert first_token != second_token
    stale_client = TestClient(client.app, base_url="https://testserver")
    stale_client.cookies.set(get_settings().session_cookie_name, first_token)
    assert stale_client.get(_ME).status_code == 401


def test_a_different_browser_gets_its_own_row(client: TestClient, app_db: Session) -> None:
    make_steward(app_db, name="Sam", password=_PASSWORD)
    client.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})

    other_browser = TestClient(client.app, base_url="https://testserver")
    other_browser.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})

    app_db.expire_all()
    devices = app_db.execute(select(DeviceSession)).scalars().all()
    assert len(devices) == 2
    assert all(device.revoked_at is None for device in devices)


def test_a_second_person_on_one_browser_gets_their_own_row(
    client: TestClient, app_db: Session
) -> None:
    steward = steward_client(client)
    steward_device = app_db.execute(select(DeviceSession)).scalars().one()

    created = client.post("/api/admin/people/journaler", json={"display_name": "Grandma"})
    assert created.status_code == 201
    grandma_id = created.json()["person"]["id"]
    token = created.json()["link"]["url"].split("#")[-1]

    claim_response = client.post("/api/auth/claim", json={"token": token})

    assert claim_response.status_code == 200
    app_db.expire_all()
    devices = app_db.execute(select(DeviceSession)).scalars().all()
    assert len(devices) == 2
    assert {device.person_id for device in devices} == {steward["id"], grandma_id}
    refreshed_steward_device = app_db.get(DeviceSession, steward_device.id)
    assert refreshed_steward_device.revoked_at is None
    assert refreshed_steward_device.label == steward_device.label


def test_a_steward_revoked_device_is_not_resurrected(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    device_id = app_db.execute(select(DeviceSession)).scalars().one().id

    revoke = client.delete(f"/api/admin/devices/{device_id}")
    assert revoke.status_code == 200

    login = client.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})
    assert login.status_code == 200

    app_db.expire_all()
    devices = app_db.execute(select(DeviceSession)).scalars().all()
    assert len(devices) == 2
    revoked = next(device for device in devices if device.id == device_id)
    assert revoked.revoked_at is not None
    assert revoked.revoked_reason is RevokeReason.steward
    live = next(device for device in devices if device.id != device_id)
    assert live.revoked_at is None


def test_password_reset_leaves_the_resetting_browser_one_row(
    client: TestClient, app_db: Session
) -> None:
    """Distinct from `test_password_reset_records_password_reset_reason`: this pins that the
    resetting browser's row is *adopted back* (same id), not merely re-created."""
    make_steward(app_db, name="Sam", password=_PASSWORD)
    client.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})
    app_db.expire_all()
    resetting_device_id = app_db.execute(select(DeviceSession)).scalars().one().id

    other_browser = TestClient(client.app, base_url="https://testserver")
    other_browser.cookies.set(get_settings().device_cookie_name, "other-browsers-key")
    other_browser.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})

    sam = app_db.execute(select(Person).where(Person.display_name == "Sam")).scalar_one()
    _, raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)

    response = client.post(
        "/api/auth/reset", json={"token": raw, "password": "new-correct-horse-9"}
    )

    assert response.status_code == 200
    app_db.expire_all()
    resetting_device = app_db.get(DeviceSession, resetting_device_id)
    assert resetting_device.revoked_at is None
    assert resetting_device.revoked_reason is None

    other_row = (
        app_db.execute(
            select(DeviceSession).where(
                DeviceSession.person_id == sam.id, DeviceSession.id != resetting_device_id
            )
        )
        .scalars()
        .one()
    )
    assert other_row.revoked_at is not None
    assert other_row.revoked_reason is RevokeReason.password_reset


def test_logout_does_not_clear_the_device_cookie(client: TestClient) -> None:
    _bootstrap(client)

    response = client.post(_LOGOUT)

    assert response.status_code == 204
    assert _device_cookie(response) is None


def test_the_device_cookie_is_not_a_credential(client: TestClient, app_db: Session) -> None:
    response = _bootstrap(client)
    raw_device_key = response.cookies[get_settings().device_cookie_name]

    stranger = TestClient(client.app, base_url="https://testserver")
    stranger.cookies.set(get_settings().device_cookie_name, raw_device_key)

    assert stranger.get(_ME).status_code == 401
    app_db.expire_all()
    assert app_db.query(DeviceSession).count() == 1


def test_a_device_cookie_cannot_attach_to_another_persons_row(
    client: TestClient, app_db: Session
) -> None:
    make_steward(app_db, name="Alice", password=_PASSWORD)
    make_steward(app_db, name="Bob", password=_PASSWORD)

    login_a = client.post(_LOGIN, json={"display_name": "Alice", "password": _PASSWORD})
    device_key = login_a.cookies[get_settings().device_cookie_name]
    app_db.expire_all()
    row_a = app_db.execute(select(DeviceSession)).scalars().one()
    row_a_id, row_a_label = row_a.id, row_a.label

    forged = TestClient(client.app, base_url="https://testserver")
    forged.cookies.set(get_settings().device_cookie_name, device_key)
    login_b = forged.post(_LOGIN, json={"display_name": "Bob", "password": _PASSWORD})

    assert login_b.status_code == 200
    app_db.expire_all()
    devices = app_db.execute(select(DeviceSession)).scalars().all()
    assert len(devices) == 2
    row_a_after = app_db.get(DeviceSession, row_a_id)
    assert row_a_after.revoked_at is None
    assert row_a_after.label == row_a_label


def test_a_garbage_device_cookie_is_replaced(client: TestClient, app_db: Session) -> None:
    """Sign-in still works, and the browser's junk value is neither echoed back nor stored."""
    make_steward(app_db, name="Sam", password=_PASSWORD)
    client.cookies.set(get_settings().device_cookie_name, "not-a-real-key")

    response = client.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})

    assert response.status_code == 200
    app_db.expire_all()
    device = app_db.execute(select(DeviceSession)).scalars().one()
    issued = response.cookies[get_settings().device_cookie_name]
    assert _well_formed_device_key(issued) == issued
    assert device.device_key_hash == hash_token(issued)


def test_a_freshly_minted_device_key_is_well_formed() -> None:
    """If the minting size ever changes without the pattern, no browser is recognised again."""
    key = new_device_key()
    assert _well_formed_device_key(key) == key


def test_a_device_key_using_both_url_safe_symbols_is_well_formed() -> None:
    """A random key lacks "-" or "_" about half the time, so the test above alone would let a
    pattern that dropped either one pass on a lucky draw."""
    key = "-_" + "a" * 41
    assert _well_formed_device_key(key) == key


@pytest.mark.parametrize(
    "candidate",
    [
        None,
        "",
        "a" * 42,
        "a" * 44,
        "a" * 43 + "\n",
        "a" * 42 + ";",
        "a" * 42 + "=",
        "a" * 42 + "\u00e9",
        " " + "a" * 42,
    ],
)
def test_a_misshapen_device_key_counts_as_none(candidate: str | None) -> None:
    assert _well_formed_device_key(candidate) is None


def test_a_claim_on_a_signed_in_same_person_browser_stays_at_one_row(
    client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    created = client.post("/api/admin/people/journaler", json={"display_name": "Grandma"})
    assert created.status_code == 201
    person_id = created.json()["person"]["id"]
    first_token = created.json()["link"]["url"].split("#")[-1]

    elder_client = TestClient(client.app, base_url="https://testserver")
    assert elder_client.post("/api/auth/claim", json={"token": first_token}).status_code == 200

    grandma = app_db.get(Person, person_id)
    _, second_token = make_link(app_db, grandma, purpose=LinkPurpose.claim)

    second = elder_client.post("/api/auth/claim", json={"token": second_token})

    assert second.status_code == 200
    app_db.expire_all()
    devices = (
        app_db.execute(select(DeviceSession).where(DeviceSession.person_id == person_id))
        .scalars()
        .all()
    )
    assert len(devices) == 1
    assert elder_client.get(_ME).status_code == 200


def test_the_device_key_is_stored_hashed_only(client: TestClient, app_db: Session) -> None:
    response = _bootstrap(client)
    raw_device_key = response.cookies[get_settings().device_cookie_name]

    app_db.expire_all()
    device = app_db.execute(select(DeviceSession)).scalars().one()

    assert device.device_key_hash == hash_token(raw_device_key)
    assert raw_device_key not in (
        device.token_hash,
        device.device_key_hash,
        device.id,
        device.label,
    )


# --- status, cookie flags, Steward dependency --------------------------------------


def test_status_reports_setup_state_without_auth(client: TestClient) -> None:
    response = client.get(_STATUS)

    assert response.status_code == 200
    assert response.json() == {"setup_complete": False, "signed_in": False}


def test_status_reports_setup_and_signed_in_after_bootstrap(client: TestClient) -> None:
    _bootstrap(client)

    assert client.get(_STATUS).json() == {"setup_complete": True, "signed_in": True}


def test_session_cookie_flags(client: TestClient) -> None:
    header = _session_cookie(_bootstrap(client))

    assert header is not None
    assert "HttpOnly" in header
    assert "SameSite=lax" in header
    assert "Secure" in header
    assert "Path=/" in header
    window = get_settings().session_window(is_steward=True)
    assert f"Max-Age={int(window.total_seconds())}" in header


def test_steward_dep_rejects_a_non_steward(db_session: Session) -> None:
    person = make_person(db_session, name="Grandma")
    device_session = DeviceSession(
        person_id=person.id, token_hash=hash_token("t"), label="test device"
    )
    db_session.add(device_session)
    db_session.commit()

    with pytest.raises(HTTPException) as raised:
        get_current_steward(CurrentPerson(person=person, session=device_session))

    assert raised.value.status_code == 403


def test_steward_dep_admits_a_steward(db_session: Session) -> None:
    steward = make_steward(db_session)
    device_session = DeviceSession(
        person_id=steward.id, token_hash=hash_token("t"), label="test device"
    )
    db_session.add(device_session)
    db_session.commit()

    current = CurrentPerson(person=steward, session=device_session)

    assert get_current_steward(current) is current


# --- the rate limiter itself -------------------------------------------------------


def test_rate_limiter_window_resets() -> None:
    limiter = RateLimiter()
    limit = RateLimit(max_attempts=2, window=timedelta(hours=1))
    start = utcnow()

    assert limiter.check("b", limit, now=start) is True
    assert limiter.check("b", limit, now=start) is True
    assert limiter.check("b", limit, now=start) is False

    assert limiter.check("b", limit, now=start + timedelta(hours=1, seconds=1)) is True


def test_rate_limiter_buckets_are_independent() -> None:
    limiter = RateLimiter()
    limit = RateLimit(max_attempts=1, window=timedelta(hours=1))
    now = utcnow()

    assert limiter.check("a", limit, now=now) is True
    assert limiter.check("a", limit, now=now) is False
    assert limiter.check("b", limit, now=now) is True


def test_rate_limiter_check_is_thread_safe_under_concurrent_access() -> None:
    """200 threads hammer one bucket with a limit of 50; the lock must make every
    increment count exactly once, so exactly 50 (never more, never fewer) succeed."""
    limiter = RateLimiter()
    limit = RateLimit(max_attempts=50, window=timedelta(hours=1))
    now = utcnow()
    results: list[bool] = []
    results_lock = threading.Lock()

    def _hit() -> None:
        allowed = limiter.check("stress", limit, now=now)
        with results_lock:
            results.append(allowed)

    threads = [threading.Thread(target=_hit) for _ in range(200)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(results) == 200
    assert results.count(True) == 50


def test_rate_limiter_prunes_expired_buckets_above_the_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Above `_PRUNE_THRESHOLD` live buckets, `check()` sweeps expired ones before
    inserting a new bucket, so a hostile client cycling addresses cannot grow the dict
    without bound. Lowering the threshold makes this reachable without 10,000 buckets."""
    monkeypatch.setattr("evertold.auth.ratelimit._PRUNE_THRESHOLD", 3)
    limiter = RateLimiter()
    limit = RateLimit(max_attempts=5, window=timedelta(seconds=60))
    start = utcnow()

    limiter.check("old-1", limit, now=start)
    limiter.check("old-2", limit, now=start)
    limiter.check("still-live", limit, now=start + timedelta(seconds=50))

    limiter.check("new-bucket", limit, now=start + timedelta(seconds=70))

    assert set(limiter._buckets.keys()) == {"still-live", "new-bucket"}


# --- client_bucket -------------------------------------------------------------------


def _make_request(client: tuple[str, int] | None) -> Request:
    """A bare Request with a constructed `client`, since TestClient always populates it —
    the None/empty-host branches of `client_bucket()` can only be reached like this."""
    return Request({"type": "http", "client": client, "headers": []})


def test_client_bucket_falls_back_to_unknown_when_request_client_is_none() -> None:
    assert client_bucket(_make_request(None), "login") == "login:unknown"


def test_client_bucket_falls_back_to_unknown_when_host_is_empty() -> None:
    assert client_bucket(_make_request(("", 12345)), "login") == "login:unknown"


def test_client_bucket_uses_the_real_host_when_present() -> None:
    assert client_bucket(_make_request(("203.0.113.5", 12345)), "login") == "login:203.0.113.5"


# --- bootstrap payload boundaries ----------------------------------------------------


def test_bootstrap_rejects_an_empty_display_name(client: TestClient, app_db: Session) -> None:
    response = _bootstrap(client, name="")

    assert response.status_code == 422
    assert app_db.query(Person).count() == 0


def test_bootstrap_accepts_a_single_character_display_name(
    client: TestClient, app_db: Session
) -> None:
    assert _bootstrap(client, name="A").status_code == 200


def test_bootstrap_accepts_a_display_name_at_the_maximum_length(
    client: TestClient, app_db: Session
) -> None:
    assert _bootstrap(client, name="A" * 100).status_code == 200


def test_bootstrap_rejects_a_display_name_over_the_maximum_length(
    client: TestClient, app_db: Session
) -> None:
    response = _bootstrap(client, name="A" * 101)

    assert response.status_code == 422
    assert app_db.query(Person).count() == 0


def test_bootstrap_rejects_a_password_one_below_the_minimum_length(
    client: TestClient, app_db: Session
) -> None:
    response = _bootstrap(client, password="a" * (MIN_PASSWORD_LENGTH - 1))

    assert response.status_code == 422
    assert app_db.query(Person).count() == 0


def test_bootstrap_accepts_a_password_at_the_minimum_length(
    client: TestClient, app_db: Session
) -> None:
    assert _bootstrap(client, password="a" * MIN_PASSWORD_LENGTH).status_code == 200


def test_bootstrap_accepts_a_password_at_the_maximum_length(
    client: TestClient, app_db: Session
) -> None:
    assert _bootstrap(client, password="a" * 1024).status_code == 200


def test_bootstrap_rejects_a_password_over_the_maximum_length(
    client: TestClient, app_db: Session
) -> None:
    response = _bootstrap(client, password="a" * 1025)

    assert response.status_code == 422
    assert app_db.query(Person).count() == 0


@pytest.mark.parametrize(
    ("email", "expected"),
    [
        pytest.param(None, None, id="omitted"),
        pytest.param("", None, id="empty-string"),
        pytest.param("   ", None, id="whitespace-only"),
        pytest.param("me@example.com", "me@example.com", id="valid"),
        pytest.param(
            "  me@example.com  ", "me@example.com", id="valid-with-surrounding-whitespace"
        ),
    ],
)
def test_bootstrap_email_accepts_blank_and_valid_shapes(
    client: TestClient, app_db: Session, email: str | None, expected: str | None
) -> None:
    payload = {"display_name": "Sam", "password": _PASSWORD, "setup_code": SETUP_CODE}
    if email is not None:
        payload["email"] = email

    response = client.post(_BOOTSTRAP, json=payload)

    assert response.status_code == 200
    assert response.json()["email"] == expected


def test_bootstrap_rejects_an_email_with_no_at_sign(client: TestClient, app_db: Session) -> None:
    response = client.post(
        _BOOTSTRAP,
        json={
            "display_name": "Sam",
            "password": _PASSWORD,
            "setup_code": SETUP_CODE,
            "email": "not-an-email",
        },
    )

    assert response.status_code == 422
    assert app_db.query(Person).count() == 0


# --- concurrent bootstrap ------------------------------------------------------------


def test_bootstrap_race_recount_rolls_back_the_second_flushed_steward(app_db: Session) -> None:
    """Exercises the exact 'flush, then recount, then roll back the loser' sequence
    `bootstrap()` runs to survive two simultaneous setup requests (see the comment above
    the recount in `api/auth.py`). Driving two genuinely concurrent HTTP requests through
    this is inherently timing-dependent and SQLite only ever admits one writer at a time —
    so this reproduces the state the *losing* request's own post-flush recount would see
    (a second Steward already committed) directly in one session, and confirms the
    recount-then-rollback discards only the just-flushed loser, not the winner."""
    winner = Person(display_name="Winner", is_steward=True, password_hash=hash_password("x" * 12))
    app_db.add(winner)
    app_db.commit()

    loser = Person(display_name="Loser", is_steward=True, password_hash=hash_password("y" * 12))
    app_db.add(loser)
    app_db.flush()

    stewards = app_db.execute(
        select(func.count()).select_from(Person).where(Person.is_steward.is_(True))
    ).scalar_one()
    assert stewards == 2

    if stewards > 1:
        app_db.rollback()

    remaining = app_db.query(Person).all()
    assert [person.display_name for person in remaining] == ["Winner"]


# --- corrupt password hash ------------------------------------------------------------


def test_login_with_a_corrupt_password_hash_returns_401_not_500(
    client: TestClient, app_db: Session
) -> None:
    """A row with a non-argon2 `password_hash` (foreign import, hand edit, bit rot) must
    reject the login, not raise `InvalidHashError` through the endpoint."""
    steward = make_steward(app_db, name="Sam", password=_PASSWORD)
    steward.password_hash = "not-a-real-argon2-hash"
    app_db.commit()

    response = client.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})

    assert response.status_code == 401
    assert response.json()["detail"] == "That name and password don't match."


# --- LoginIn is bounded like BootstrapIn ---------------------------------------------


def test_login_rejects_an_oversized_password_before_hashing(
    client: TestClient, app_db: Session
) -> None:
    """`LoginIn` bounds `password` at 1024 like `BootstrapIn`.

    No credential that long can ever match, so rejecting it at the validation layer caps
    what one rate-limited attempt can cost in argon2 work.
    """
    make_steward(app_db, name="Sam", password=_PASSWORD)

    response = client.post(_LOGIN, json={"display_name": "Sam", "password": "x" * 100_000})

    assert response.status_code == 422


def test_login_still_accepts_a_password_at_the_upper_bound(
    client: TestClient, app_db: Session
) -> None:
    make_steward(app_db, name="Sam", password=_PASSWORD)

    response = client.post(_LOGIN, json={"display_name": "Sam", "password": "x" * 1024})

    assert response.status_code == 401


# --- session expiry / touch: exact boundary ------------------------------------------


def test_is_expired_at_the_exact_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    """`last_seen_at + window == now` is expired: `is_expired` deliberately uses `<=`."""
    frozen_now = utcnow()
    monkeypatch.setattr("evertold.auth.sessions.utcnow", lambda: frozen_now)
    window = get_settings().session_window(is_steward=False)

    at_boundary = DeviceSession(
        person_id="p", token_hash="h-boundary", label="l", last_seen_at=frozen_now - window
    )
    one_tick_alive = DeviceSession(
        person_id="p",
        token_hash="h-alive",
        label="l",
        last_seen_at=frozen_now - window + timedelta(microseconds=1),
    )
    one_tick_expired = DeviceSession(
        person_id="p",
        token_hash="h-expired",
        label="l",
        last_seen_at=frozen_now - window - timedelta(microseconds=1),
    )

    assert is_expired(at_boundary, is_steward=False) is True
    assert is_expired(one_tick_alive, is_steward=False) is False
    assert is_expired(one_tick_expired, is_steward=False) is True


def test_should_touch_at_the_exact_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    """`last_seen_at + touch_interval == now` should touch: `should_touch` also uses `<=`."""
    frozen_now = utcnow()
    monkeypatch.setattr("evertold.auth.sessions.utcnow", lambda: frozen_now)
    interval = timedelta(minutes=get_settings().session_touch_interval_minutes)

    at_boundary = DeviceSession(
        person_id="p", token_hash="t-boundary", label="l", last_seen_at=frozen_now - interval
    )
    one_tick_within = DeviceSession(
        person_id="p",
        token_hash="t-within",
        label="l",
        last_seen_at=frozen_now - interval + timedelta(microseconds=1),
    )
    one_tick_over = DeviceSession(
        person_id="p",
        token_hash="t-over",
        label="l",
        last_seen_at=frozen_now - interval - timedelta(microseconds=1),
    )

    assert should_touch(at_boundary) is True
    assert should_touch(one_tick_within) is False
    assert should_touch(one_tick_over) is True


# --- bootstrap and login hold separate rate-limit buckets ----------------------------


def test_bootstrap_attempts_do_not_burn_the_login_budget(
    client: TestClient, app_db: Session
) -> None:
    """Bootstrap and login must not share a bucket.

    An already-set-up instance answers every bootstrap POST with 409, and something will
    keep sending them — a stale bookmark, a scanner. If those counted against the login
    budget they would lock the real Steward out of a *correct-password* login without an
    attacker ever guessing a password.
    """
    make_steward(app_db, name="Sam", password=_PASSWORD)
    attempts = get_settings().login_attempts_per_hour

    statuses = [_bootstrap(client, name="Whoever").status_code for _ in range(attempts)]
    assert 409 in statuses

    response = client.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})

    assert response.status_code == 200


def test_bootstrap_is_itself_rate_limited(client: TestClient, app_db: Session) -> None:
    make_steward(app_db, name="Sam", password=_PASSWORD)
    attempts = get_settings().login_attempts_per_hour

    statuses = [_bootstrap(client, name="Whoever").status_code for _ in range(attempts + 1)]

    assert statuses[0] == 409
    assert statuses[-1] == 429


# --- device_label ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("user_agent", "expected_label"),
    [
        pytest.param(None, "This device", id="none"),
        pytest.param("", "This device", id="empty-string"),
        pytest.param("   ", "This device", id="whitespace-only"),
        pytest.param("curl/8.0", "This device", id="no-substring-match"),
        pytest.param(
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15",
            "iPhone",
            id="iphone-ua-also-contains-mac-substring",
        ),
        pytest.param(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15) AppleWebKit/537.36",
            "Mac",
            id="mac-only",
        ),
    ],
)
def test_device_label_resolves_by_first_matching_substring(
    user_agent: str | None, expected_label: str
) -> None:
    assert device_label(user_agent) == expected_label


# --- resolve_current_person: rejection log levels -------------------------------------
# The two anonymous-visitor rejections (no cookie, unknown/revoked cookie) were demoted
# from INFO to DEBUG; the three that name a specific session (dangling person, removed
# person, expired session) were deliberately left alone. Nothing pinned the actual
# severity of any of the five branches before this, so a future edit nudging one the
# wrong way (or the demotion silently spreading to a branch it shouldn't have) would pass
# every existing test — these assert `levelno` directly, not just that a 401 came back.

_DEPS_LOGGER = "evertold.auth.deps"


def test_no_cookie_rejection_logs_at_debug_not_info(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG, logger=_DEPS_LOGGER):
        response = client.get(_ME)

    assert response.status_code == 401
    records = [r for r in caplog.records if r.name == _DEPS_LOGGER]
    assert len(records) == 1
    assert records[0].levelno == logging.DEBUG
    assert "no session cookie" in records[0].getMessage()


def test_unknown_or_revoked_cookie_rejection_logs_at_debug_not_info(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    client.cookies.set(get_settings().session_cookie_name, "not-a-real-token")

    with caplog.at_level(logging.DEBUG, logger=_DEPS_LOGGER):
        response = client.get(_ME)

    assert response.status_code == 401
    records = [r for r in caplog.records if r.name == _DEPS_LOGGER]
    assert len(records) == 1
    assert records[0].levelno == logging.DEBUG
    assert "unknown or revoked session cookie" in records[0].getMessage()


def test_removed_person_rejection_still_logs_at_info(
    client: TestClient, app_db: Session, caplog: pytest.LogCaptureFixture
) -> None:
    """Regression guard: the demotion above must not also have nudged this branch, which
    names a specific person a Steward removed — an operator should still see it by
    default."""
    person = make_person(app_db, name="Grandma")
    login_as(client, app_db, person)
    person.removed_at = utcnow()
    app_db.commit()

    with caplog.at_level(logging.DEBUG, logger=_DEPS_LOGGER):
        response = client.get(_ME)

    assert response.status_code == 401
    records = [r for r in caplog.records if r.name == _DEPS_LOGGER]
    assert len(records) == 1
    assert records[0].levelno == logging.INFO
    assert "removed person" in records[0].getMessage()


def test_expired_session_rejection_still_logs_at_info(
    client: TestClient, app_db: Session, caplog: pytest.LogCaptureFixture
) -> None:
    person = make_person(app_db, name="Grandma")
    login_as(client, app_db, person)
    _age_session(app_db, days=400)

    with caplog.at_level(logging.DEBUG, logger=_DEPS_LOGGER):
        response = client.get(_ME)

    assert response.status_code == 401
    records = [r for r in caplog.records if r.name == _DEPS_LOGGER]
    assert len(records) == 1
    assert records[0].levelno == logging.INFO
    assert "expired" in records[0].getMessage()


def test_dangling_person_rejection_still_logs_at_error(
    client: TestClient, app_db: Session, caplog: pytest.LogCaptureFixture
) -> None:
    """`Person` deleted out from under a live `DeviceSession`, bypassing the FK the same
    way `test_admin_grants.py::test_grant_list_skips_dangling_journal_without_500` does —
    the only way to reach the branch `resolve_current_person`'s own comment calls
    'unreachable short of manual surgery'."""
    person = make_person(app_db, name="Grandma")
    login_as(client, app_db, person)

    app_db.execute(text("PRAGMA foreign_keys=OFF"))
    app_db.query(Person).filter(Person.id == person.id).delete()
    app_db.commit()
    app_db.execute(text("PRAGMA foreign_keys=ON"))
    app_db.commit()

    with caplog.at_level(logging.DEBUG, logger=_DEPS_LOGGER):
        response = client.get(_ME)

    assert response.status_code == 401
    records = [r for r in caplog.records if r.name == _DEPS_LOGGER]
    assert len(records) == 1
    assert records[0].levelno == logging.ERROR
    assert "missing person" in records[0].getMessage()


def test_empty_string_cookie_value_is_treated_as_no_cookie(
    client: TestClient, app_db: Session, caplog: pytest.LogCaptureFixture
) -> None:
    """`raw = request.cookies.get(name)` then `if not raw: return None` — an empty string
    is falsy just like `None`, so a client sending `Cookie: evertold_session=` (as opposed
    to omitting the header entirely) must take the same debug-logged, no-DB-lookup path
    rather than querying with an empty token hash. Constructs the request by hand (rather
    than through `client`) since httpx's cookie jar does not let a test set an empty
    cookie value on an outgoing request."""
    name = get_settings().session_cookie_name
    request = Request(
        {
            "type": "http",
            "client": ("203.0.113.5", 12345),
            "headers": [(b"cookie", f"{name}=".encode())],
        }
    )

    with caplog.at_level(logging.DEBUG, logger=_DEPS_LOGGER):
        result = resolve_current_person(request, app_db)

    assert result is None
    records = [r for r in caplog.records if r.name == _DEPS_LOGGER]
    assert len(records) == 1
    assert records[0].levelno == logging.DEBUG
    assert "no session cookie" in records[0].getMessage()


# --- device-session-per-browser phase 3: QA follow-up ---------------------------------
# The handoff's own "Highest-risk areas for QA" list, worked through directly.


def test_device_cookie_flags(client: TestClient) -> None:
    """Mirrors `test_session_cookie_flags`, not repeated for the device cookie by the
    phase's own tests (handoff risk area 4)."""
    header = _device_cookie(_bootstrap(client))

    assert header is not None
    assert "HttpOnly" in header
    assert "SameSite=lax" in header
    assert "Secure" in header
    assert "Path=/" in header
    ttl = get_settings().device_key_ttl_days
    assert f"Max-Age={int(timedelta(days=ttl).total_seconds())}" in header


def test_adoptable_session_picks_the_newest_row_under_the_same_key(app_db: Session) -> None:
    """Two adoptable rows can coexist under one device key: a Steward's revoke leaves its
    row in place and a later sign-in mints a successor beside it under the same key
    (`_adoptable_session`'s own docstring). It must return the successor — the newest
    `created_at` — not the older, already-superseded row."""
    person = make_person(app_db, name="Grandma")
    key_hash = hash_token("shared-key")
    older = DeviceSession(
        person_id=person.id,
        token_hash=hash_token("old-token"),
        label="old",
        device_key_hash=key_hash,
        created_at=utcnow() - timedelta(days=1),
    )
    newer = DeviceSession(
        person_id=person.id,
        token_hash=hash_token("new-token"),
        label="new",
        device_key_hash=key_hash,
        created_at=utcnow(),
    )
    app_db.add_all([older, newer])
    app_db.commit()
    revoke_session(app_db, older, reason=RevokeReason.signed_out)
    revoke_session(app_db, newer, reason=RevokeReason.signed_out)

    found = _adoptable_session(app_db, person_id=person.id, key_hash=key_hash)

    assert found is not None
    assert found.id == newer.id


def test_person_removed_revoked_row_is_not_adopted(app_db: Session) -> None:
    """Handoff risk area 1: a row revoked for a *non*-adoptable reason racing a fresh
    sign-in. `person_removed` is the other reason `ADOPTABLE_REASONS` deliberately
    excludes alongside `steward`; only the HTTP-level test covers `steward`
    (`test_a_steward_revoked_device_is_not_resurrected`) — this exercises
    `adopt_or_create_session` directly for `person_removed`."""
    person = make_person(app_db, name="Grandma")
    shared_key = new_device_key()
    device = DeviceSession(
        person_id=person.id,
        token_hash=hash_token("old-token"),
        label="old device",
        device_key_hash=hash_token(shared_key),
    )
    app_db.add(device)
    app_db.commit()
    revoke_session(app_db, device, reason=RevokeReason.person_removed)

    row, _raw_token, raw_device_key = adopt_or_create_session(
        app_db, person, label="new device", device_key=shared_key
    )

    assert row.id != device.id
    assert raw_device_key == shared_key
    app_db.expire_all()
    old = app_db.get(DeviceSession, device.id)
    assert old.revoked_at is not None
    assert old.revoked_reason is RevokeReason.person_removed


def test_adopt_or_create_session_treats_an_empty_device_key_as_none(app_db: Session) -> None:
    """`api/auth.py` reads the device cookie via `request.cookies.get(name)`, which returns
    `""` (not `None`) for a client sending an explicit empty cookie value — the same
    falsy-but-not-`None` shape `auth/deps.py::resolve_current_person` already treats as "no
    cookie" for the session cookie (`test_empty_string_cookie_value_is_treated_as_no_cookie`
    above). `_well_formed_device_key` must fold `""` the same way, not hash an empty
    string into a real `device_key_hash`."""
    person = make_person(app_db, name="Grandma")

    row, _raw_token, raw_device_key = adopt_or_create_session(
        app_db, person, label="test device", device_key=""
    )

    assert raw_device_key != ""
    assert row.device_key_hash == hash_token(raw_device_key)
    assert row.device_key_hash != hash_token("")


def test_a_truncated_device_cookie_is_harmless(client: TestClient, app_db: Session) -> None:
    """A cookie value cut short (proxy truncation, manual tampering, a copy-paste that
    dropped characters) hashes to something that matches no row — same harmless-but-untested
    shape as `test_a_garbage_device_cookie_is_replaced`, called out by name in the QA
    request ("a forged or truncated cookie")."""
    make_steward(app_db, name="Sam", password=_PASSWORD)
    bootstrap_response = client.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})
    full_key = bootstrap_response.cookies[get_settings().device_cookie_name]
    truncated = full_key[: len(full_key) // 2]

    forged = TestClient(client.app, base_url="https://testserver")
    forged.cookies.set(get_settings().device_cookie_name, truncated)
    login = forged.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})

    assert login.status_code == 200
    app_db.expire_all()
    devices = app_db.execute(select(DeviceSession)).scalars().all()
    assert len(devices) == 2
    assert all(device.revoked_at is None for device in devices)


def test_a_concurrent_steward_revoke_is_not_clobbered_by_a_racing_login(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Handoff risk area 1, the race case: a Steward-revoked row racing a fresh login.

    `adopt_or_create_session` used to read `_adoptable_session` (a SELECT), then rotate
    the row it found via plain ORM attribute assignment and commit — a read-then-write. A
    Steward's revoke committing in the gap between that read and the login's write would
    have been silently overwritten (or, depending on SQLAlchemy's change-tracking, left
    the revoke's *fields* intact but still rotated `token_hash`, handing the browser a
    "successful" login for a row that was actually dead — QA-found).

    The rotation is now a single conditional `UPDATE ... WHERE <still adoptable>` (same
    idiom as `auth/links.py::redeem_link`), so a concurrent revoke that commits first
    makes this `UPDATE` affect zero rows, and `adopt_or_create_session` falls through to
    minting a fresh row instead. Reproduced deterministically (no thread-timing gamble) by
    making the concurrent revoke a side effect of the read itself, in a genuinely separate
    `db.session_scope()` — the same interleaving a login request that started microseconds
    before the admin revoke committed would see."""
    make_steward(app_db, name="Sam", password=_PASSWORD)
    client.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})
    app_db.expire_all()
    device_id = app_db.execute(select(DeviceSession)).scalars().one().id

    real_adoptable_session = sessions_module._adoptable_session

    def _read_then_race_a_steward_revoke(
        session: Session, **kwargs: object
    ) -> DeviceSession | None:
        result = real_adoptable_session(session, **kwargs)
        with db.session_scope() as other_session:
            row = other_session.get(DeviceSession, device_id)
            assert row is not None
            revoke_session(other_session, row, reason=RevokeReason.steward)
        return result

    monkeypatch.setattr(sessions_module, "_adoptable_session", _read_then_race_a_steward_revoke)

    response = client.post(_LOGIN, json={"display_name": "Sam", "password": _PASSWORD})

    # The login still succeeds overall...
    assert response.status_code == 200
    new_token = response.cookies[get_settings().session_cookie_name]

    app_db.expire_all()
    old_device = app_db.get(DeviceSession, device_id)
    # ...but the Steward's revoke of the original row survives untouched...
    assert old_device.revoked_at is not None
    assert old_device.revoked_reason is RevokeReason.steward

    # ...because the login minted a genuinely NEW row rather than reusing the dead one.
    all_devices = (
        app_db.execute(select(DeviceSession).where(DeviceSession.person_id == old_device.person_id))
        .scalars()
        .all()
    )
    assert len(all_devices) == 2
    new_device = next(d for d in all_devices if d.id != device_id)
    assert new_device.revoked_at is None

    # ...so the cookie the successful login handed the browser genuinely authenticates.
    fresh_client = TestClient(client.app, base_url="https://testserver")
    fresh_client.cookies.set(get_settings().session_cookie_name, new_token)
    assert fresh_client.get(_ME).status_code == 200


def test_bootstrap_rejects_wrong_setup_code(client: TestClient, app_db: Session) -> None:
    response = client.post(
        _BOOTSTRAP, json={"display_name": "Sam", "password": _PASSWORD, "setup_code": "WRONG"}
    )

    assert response.status_code == 403
    assert client.get("/api/auth/status").json()["setup_complete"] is False


def test_bootstrap_accepts_code_case_and_hyphen_insensitive(
    client: TestClient, app_db: Session
) -> None:
    response = client.post(
        _BOOTSTRAP,
        json={"display_name": "Sam", "password": _PASSWORD, "setup_code": "test setup code"},
    )

    assert response.status_code == 200


def test_bootstrap_missing_code_is_422(client: TestClient, app_db: Session) -> None:
    response = client.post(_BOOTSTRAP, json={"display_name": "Sam", "password": _PASSWORD})

    assert response.status_code == 422


def test_bootstrap_after_setup_is_409_regardless_of_code(
    client: TestClient, app_db: Session
) -> None:
    steward_client(client)

    response = client.post(
        _BOOTSTRAP, json={"display_name": "Eve", "password": _PASSWORD, "setup_code": "WRONG"}
    )

    assert response.status_code == 409
