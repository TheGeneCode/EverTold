"""The self-service phone edit and the `GET /auth/help-contact` footer endpoint.

The footer must render for a Journaler, who has no admin scope — so the read is
signed-in, not Steward-only.
"""

from factories import login_as, make_person, make_steward
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session


def test_patch_me_sets_phone(client: TestClient, app_db: Session) -> None:
    steward = make_steward(app_db, name="Sam")
    login_as(client, app_db, steward)

    response = client.patch("/api/auth/me", json={"phone": "555-0134"})

    assert response.status_code == 200, response.text
    assert response.json()["phone"] == "555-0134"
    # Setting the phone must not disturb the email.
    assert response.json()["email"] is None


def test_patch_me_blank_phone_becomes_null(client: TestClient, app_db: Session) -> None:
    steward = make_steward(app_db, name="Sam")
    steward.phone = "555-0134"
    app_db.commit()
    login_as(client, app_db, steward)

    response = client.patch("/api/auth/me", json={"phone": "   "})

    assert response.status_code == 200, response.text
    assert response.json()["phone"] is None


def test_patch_me_omitting_phone_leaves_it(client: TestClient, app_db: Session) -> None:
    steward = make_steward(app_db, name="Sam")
    steward.phone = "555-0134"
    app_db.commit()
    login_as(client, app_db, steward)

    response = client.patch("/api/auth/me", json={"email": "a@b.c"})

    assert response.status_code == 200, response.text
    # Omission is not a clear: the phone is untouched.
    assert response.json()["phone"] == "555-0134"
    assert response.json()["email"] == "a@b.c"


def test_patch_me_explicit_null_clears_phone(client: TestClient, app_db: Session) -> None:
    steward = make_steward(app_db, name="Sam")
    steward.phone = "555-0134"
    app_db.commit()
    login_as(client, app_db, steward)

    response = client.patch("/api/auth/me", json={"phone": None})

    assert response.status_code == 200, response.text
    assert response.json()["phone"] is None


def test_help_contact_returns_steward_name_and_phone(
    client: TestClient, app_db: Session
) -> None:
    steward = make_steward(app_db, name="Sam")
    steward.phone = "555-0134"
    app_db.commit()
    login_as(client, app_db, steward)

    response = client.get("/api/auth/help-contact")

    assert response.status_code == 200, response.text
    assert response.json() == {"steward_name": "Sam", "phone": "555-0134"}


def test_help_contact_readable_by_a_journaler(client: TestClient, app_db: Session) -> None:
    steward = make_steward(app_db, name="Sam")
    steward.phone = "555-0134"
    app_db.commit()
    journaler = make_person(app_db, name="Mary")
    login_as(client, app_db, journaler)

    response = client.get("/api/auth/help-contact")

    # A Journaler has no admin scope; the footer must render for them, not 403.
    assert response.status_code == 200, response.text
    assert response.json() == {"steward_name": "Sam", "phone": "555-0134"}


def test_help_contact_requires_a_session(client: TestClient) -> None:
    response = client.get("/api/auth/help-contact")

    assert response.status_code == 401


def test_help_contact_phone_null_when_unset(client: TestClient, app_db: Session) -> None:
    steward = make_steward(app_db, name="Sam")
    login_as(client, app_db, steward)

    response = client.get("/api/auth/help-contact")

    assert response.status_code == 200, response.text
    assert response.json() == {"steward_name": "Sam", "phone": None}


def test_help_contact_uses_the_first_steward_by_created_at(
    client: TestClient, app_db: Session
) -> None:
    """Two Stewards can exist (e.g. a family adds a co-steward later); the footer must
    always point at the original one by `created_at`, not whichever row a query happens
    to return first."""
    first_steward = make_steward(app_db, name="Sam")
    first_steward.phone = "555-0001"
    second_steward = make_steward(app_db, name="Alex", password="another-correct-horse")
    second_steward.phone = "555-0002"
    app_db.commit()
    login_as(client, app_db, second_steward)

    response = client.get("/api/auth/help-contact")

    assert response.status_code == 200, response.text
    assert response.json() == {"steward_name": "Sam", "phone": "555-0001"}


def test_patch_me_phone_at_max_length_is_accepted(client: TestClient, app_db: Session) -> None:
    steward = make_steward(app_db, name="Sam")
    login_as(client, app_db, steward)
    phone = "5" * 64

    response = client.patch("/api/auth/me", json={"phone": phone})

    assert response.status_code == 200, response.text
    assert response.json()["phone"] == phone


def test_patch_me_phone_over_max_length_is_rejected(client: TestClient, app_db: Session) -> None:
    steward = make_steward(app_db, name="Sam")
    login_as(client, app_db, steward)

    response = client.patch("/api/auth/me", json={"phone": "5" * 65})

    assert response.status_code == 422


def test_patch_me_phone_blank_at_max_length_becomes_null(
    client: TestClient, app_db: Session
) -> None:
    """`max_length` is enforced against the raw value before the strip validator runs,
    so 64 spaces passes the Field constraint and only then collapses to null."""
    steward = make_steward(app_db, name="Sam")
    login_as(client, app_db, steward)

    response = client.patch("/api/auth/me", json={"phone": " " * 64})

    assert response.status_code == 200, response.text
    assert response.json()["phone"] is None


def test_patch_me_phone_strips_only_leading_and_trailing_whitespace(
    client: TestClient, app_db: Session
) -> None:
    steward = make_steward(app_db, name="Sam")
    login_as(client, app_db, steward)

    response = client.patch("/api/auth/me", json={"phone": "  555 0134  "})

    assert response.status_code == 200, response.text
    # Outer whitespace is trimmed; the interior space that separates the digits is not.
    assert response.json()["phone"] == "555 0134"


def test_patch_me_phone_accepts_unicode_and_symbols(client: TestClient, app_db: Session) -> None:
    """Phone is free text, never parsed -- international and non-ASCII notation must
    survive untouched."""
    steward = make_steward(app_db, name="Sam")
    login_as(client, app_db, steward)
    phone = "+44 7700 900123 ☎️"

    response = client.patch("/api/auth/me", json={"phone": phone})

    assert response.status_code == 200, response.text
    assert response.json()["phone"] == phone


def test_patch_me_phone_wrong_json_type_is_rejected(client: TestClient, app_db: Session) -> None:
    steward = make_steward(app_db, name="Sam")
    login_as(client, app_db, steward)

    response = client.patch("/api/auth/me", json={"phone": 5550134})

    assert response.status_code == 422


def test_patch_me_sets_email_and_phone_in_one_request(
    client: TestClient, app_db: Session
) -> None:
    steward = make_steward(app_db, name="Sam")
    login_as(client, app_db, steward)

    response = client.patch(
        "/api/auth/me", json={"email": "sam@example.com", "phone": "555-0134"}
    )

    assert response.status_code == 200, response.text
    assert response.json()["email"] == "sam@example.com"
    assert response.json()["phone"] == "555-0134"
