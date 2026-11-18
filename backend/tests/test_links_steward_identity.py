"""Link purpose and Steward identity hardening (BACKLOG #33, #34).

`/claim` redeems only claim/invite links, a password reset burns every unused link, and a
Steward's email changes only with their password.
"""

import pytest
from factories import STEWARD_PASSWORD, login_as, make_link, make_person, steward_client
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.auth.links import invalidate_unused_links
from evertold.config import get_settings
from evertold.models import LinkPurpose, LinkToken, Person

_CLAIM = "/api/auth/claim"
_RESET = "/api/auth/reset"
_ME = "/api/auth/me"
_PEOPLE = "/api/admin/people"


def _fresh(client: TestClient) -> TestClient:
    return TestClient(client.app)


def _steward(app_db: Session, steward: dict) -> Person:
    person = app_db.get(Person, steward["id"])
    assert person is not None
    return person


def test_claim_refuses_password_reset_link(client: TestClient, app_db: Session) -> None:
    sam = _steward(app_db, steward_client(client))
    _, raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)
    other = _fresh(client)

    response = other.post(_CLAIM, json={"token": raw})

    assert response.status_code == 400
    assert get_settings().session_cookie_name not in other.cookies
    reset = other.post(_RESET, json={"token": raw, "password": "brand-new-password-1"})
    assert reset.status_code == 200


def test_claim_still_accepts_steward_device_claim_link(client: TestClient, app_db: Session) -> None:
    sam = _steward(app_db, steward_client(client))
    _, raw = make_link(app_db, sam, purpose=LinkPurpose.claim)

    response = _fresh(client).post(_CLAIM, json={"token": raw})

    assert response.status_code == 200
    assert response.json()["role"] == "steward"


def test_reset_burns_outstanding_claim_and_invite_links(
    client: TestClient, app_db: Session
) -> None:
    sam = _steward(app_db, steward_client(client))
    _, claim_raw = make_link(app_db, sam, purpose=LinkPurpose.claim)
    _, invite_raw = make_link(app_db, sam, purpose=LinkPurpose.invite)
    _, reset_raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)

    reset = _fresh(client).post(
        _RESET, json={"token": reset_raw, "password": "brand-new-password-1"}
    )

    assert reset.status_code == 200
    assert _fresh(client).post(_CLAIM, json={"token": claim_raw}).status_code == 400
    assert _fresh(client).post(_CLAIM, json={"token": invite_raw}).status_code == 400


def test_invalidate_unused_links_defaults_to_every_purpose(db_session: Session) -> None:
    person = make_person(db_session, name="Grandma")
    tokens = [make_link(db_session, person, purpose=purpose)[0] for purpose in LinkPurpose]
    assert len(tokens) == 3

    burned = invalidate_unused_links(db_session, person_id=person.id)
    db_session.commit()

    assert burned == 3
    db_session.expire_all()
    assert all(db_session.get(LinkToken, token.id).used_at is not None for token in tokens)


def test_invalidate_unused_links_respects_purposes(db_session: Session) -> None:
    person = make_person(db_session, name="Grandma")
    claim, _ = make_link(db_session, person, purpose=LinkPurpose.claim)
    reset, _ = make_link(db_session, person, purpose=LinkPurpose.password_reset)

    burned = invalidate_unused_links(db_session, person_id=person.id, purposes=(LinkPurpose.claim,))
    db_session.commit()

    assert burned == 1
    db_session.expire_all()
    assert db_session.get(LinkToken, claim.id).used_at is not None
    assert db_session.get(LinkToken, reset.id).used_at is None


def test_reissue_link_rejects_password_reset_purpose(client: TestClient) -> None:
    sam = steward_client(client)

    response = client.post(f"{_PEOPLE}/{sam['id']}/links", json={"purpose": "password_reset"})

    assert response.status_code == 422


def test_patch_me_steward_email_requires_password(client: TestClient, app_db: Session) -> None:
    sam = _steward(app_db, steward_client(client))

    response = client.patch(_ME, json={"email": "new@example.com"})

    assert response.status_code == 403
    app_db.expire_all()
    assert sam.email is None


def test_patch_me_steward_email_with_wrong_password(client: TestClient, app_db: Session) -> None:
    sam = _steward(app_db, steward_client(client))

    response = client.patch(_ME, json={"email": "new@example.com", "current_password": "nope"})

    assert response.status_code == 403
    app_db.expire_all()
    assert sam.email is None


def test_patch_me_steward_email_with_password(client: TestClient, app_db: Session) -> None:
    sam = _steward(app_db, steward_client(client))

    response = client.patch(
        _ME, json={"email": "new@example.com", "current_password": STEWARD_PASSWORD}
    )

    assert response.status_code == 200
    app_db.expire_all()
    assert sam.email == "new@example.com"


def test_patch_me_steward_clearing_email_requires_password(
    client: TestClient, app_db: Session
) -> None:
    sam = _steward(app_db, steward_client(client))
    client.patch(_ME, json={"email": "sam@example.com", "current_password": STEWARD_PASSWORD})

    response = client.patch(_ME, json={"email": None})

    assert response.status_code == 403
    app_db.expire_all()
    assert sam.email == "sam@example.com"


def test_patch_me_steward_same_email_needs_no_password(client: TestClient, app_db: Session) -> None:
    _steward(app_db, steward_client(client))
    client.patch(_ME, json={"email": "sam@example.com", "current_password": STEWARD_PASSWORD})

    response = client.patch(_ME, json={"email": "sam@example.com"})

    assert response.status_code == 200


def test_patch_me_steward_phone_needs_no_password(client: TestClient) -> None:
    steward_client(client)

    assert client.patch(_ME, json={"phone": "555-0100"}).status_code == 200


def test_patch_me_reauth_is_rate_limited(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    steward_client(client)
    monkeypatch.setenv("EVERTOLD_LOGIN_ATTEMPTS_PER_HOUR", "2")
    get_settings.cache_clear()
    body = {"email": "new@example.com", "current_password": "wrong"}

    statuses = [client.patch(_ME, json=body).status_code for _ in range(3)]

    assert statuses == [403, 403, 429]
    login = _fresh(client).post(
        "/api/auth/login", json={"display_name": "Sam", "password": STEWARD_PASSWORD}
    )
    assert login.status_code == 200


def test_patch_me_viewer_email_unchanged_behaviour(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    viewer = make_person(app_db, name="Vi")
    viewer_client = _fresh(client)
    login_as(viewer_client, app_db, viewer)

    response = viewer_client.patch(_ME, json={"email": "vi@example.com"})

    assert response.status_code == 200


def test_admin_contact_refuses_steward_email_change(client: TestClient, app_db: Session) -> None:
    sam = _steward(app_db, steward_client(client))
    path = f"{_PEOPLE}/{sam.id}/contact"

    refused = client.patch(path, json={"email": "x@example.com"})
    toggle = client.patch(path, json={"nudge": True})

    assert refused.status_code == 409
    app_db.expire_all()
    assert sam.email is None
    assert toggle.status_code == 200


def _login(client: TestClient, ip: str, password: str) -> int:
    return client.post(
        "/api/auth/login",
        json={"display_name": "Sam", "password": password},
        headers={"CF-Connecting-IP": ip},
    ).status_code


def test_login_account_ceiling_spans_addresses(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    steward_client(client)
    monkeypatch.setenv("EVERTOLD_LOGIN_FAILURES_PER_ACCOUNT_PER_HOUR", "2")
    monkeypatch.setenv("EVERTOLD_TRUSTED_PROXY", "1")
    get_settings.cache_clear()
    other = _fresh(client)

    wrong = [_login(other, f"203.0.113.{n}", "wrong-password-xx") for n in (1, 2)]
    third = _login(other, "203.0.113.3", STEWARD_PASSWORD)

    assert wrong == [401, 401]
    assert third == 429


def test_login_correct_password_does_not_count(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    steward_client(client)
    monkeypatch.setenv("EVERTOLD_LOGIN_FAILURES_PER_ACCOUNT_PER_HOUR", "2")
    get_settings.cache_clear()

    statuses = [_login(_fresh(client), "127.0.0.1", STEWARD_PASSWORD) for _ in range(3)]

    assert statuses == [200, 200, 200]
