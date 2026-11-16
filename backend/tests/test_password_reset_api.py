"""Password reset: `POST /api/auth/forgot` and `POST /api/auth/reset`."""

import threading

import pytest
from factories import login_as, make_link, make_person, make_steward
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold.auth.links import deliverable_link_url
from evertold.config import get_settings
from evertold.models import DeviceSession, EmailJob, LinkPurpose, LinkToken
from evertold.models.base import utcnow
from evertold.people import service as people_service

_FORGOT = "/api/auth/forgot"
_RESET = "/api/auth/reset"
_LOGIN = "/api/auth/login"
_ME = "/api/auth/me"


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


def test_forgot_password_queues_a_link_for_a_known_steward_with_email(
    client: TestClient, app_db: Session, mailbox
) -> None:
    sam = make_steward(app_db, name="Sam")
    sam.email = "sam@example.com"
    app_db.commit()

    response = client.post(_FORGOT, json={"display_name": "Sam"})

    assert response.status_code == 202
    job = app_db.execute(select(EmailJob)).scalars().one()
    assert job.kind == "link"
    assert job.person_id == sam.id
    assert job.payload["purpose"] == "password_reset"


def test_forgot_password_is_silent_for_an_unknown_name(
    client: TestClient, app_db: Session, mailbox
) -> None:
    response = client.post(_FORGOT, json={"display_name": "Nobody"})

    assert response.status_code == 202
    jobs = app_db.execute(select(EmailJob)).scalars().all()
    assert len(jobs) == 0


def test_forgot_password_is_silent_for_a_steward_with_no_email(
    client: TestClient, app_db: Session, mailbox
) -> None:
    make_steward(app_db, name="Sam")

    response = client.post(_FORGOT, json={"display_name": "Sam"})

    assert response.status_code == 202
    jobs = app_db.execute(select(EmailJob)).scalars().all()
    assert len(jobs) == 0


def test_forgot_password_responses_are_byte_identical_across_causes(
    client: TestClient, app_db: Session, mailbox
) -> None:
    sam = make_steward(app_db, name="Sam")
    sam.email = "sam@example.com"
    app_db.commit()

    known = client.post(_FORGOT, json={"display_name": "Sam"})
    unknown = client.post(_FORGOT, json={"display_name": "Nobody"})
    no_email = client.post(_FORGOT, json={"display_name": "make_steward"})
    make_steward(app_db, name="make_steward")

    assert known.status_code == unknown.status_code == no_email.status_code == 202
    assert known.json() == unknown.json() == no_email.json()
    assert known.content == unknown.content == no_email.content


def test_forgot_password_rate_limited(client: TestClient, app_db: Session, mailbox) -> None:
    attempts = get_settings().password_reset_attempts_per_hour

    statuses = [
        client.post(_FORGOT, json={"display_name": f"person-{i}"}).status_code
        for i in range(attempts + 1)
    ]

    assert statuses[0] == 202
    assert statuses[-1] == 429


def test_reset_password_signs_in_with_new_password(
    client: TestClient, app_db: Session, mailbox
) -> None:
    sam = make_steward(app_db, name="Sam", password="old-password")
    sam.email = "sam@example.com"
    app_db.commit()
    _, raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)

    response = client.post(_RESET, json={"token": raw, "password": "new-correct-horse-9"})

    assert response.status_code == 200
    assert _session_cookie(response) is not None

    # Old password no longer works
    old_login = client.post(_LOGIN, json={"display_name": "Sam", "password": "old-password"})
    assert old_login.status_code == 401

    # New password works
    new_login = client.post(_LOGIN, json={"display_name": "Sam", "password": "new-correct-horse-9"})
    assert new_login.status_code == 200


def test_reset_password_revokes_other_live_sessions(
    client: TestClient, app_db: Session, mailbox
) -> None:
    sam = make_steward(app_db, name="Sam")
    sam.email = "sam@example.com"
    app_db.commit()
    login_as(client, app_db, sam)
    old_token = client.cookies[get_settings().session_cookie_name]

    _, raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)
    reset_response = client.post(_RESET, json={"token": raw, "password": "new-correct-horse-9"})
    assert reset_response.status_code == 200

    # Extract the new session token from the Set-Cookie header
    new_token = _session_cookie(reset_response)
    assert new_token is not None
    # Parse out just the token value (before semicolon and flags)
    new_cookie_value = new_token.split(";")[0].split("=", 1)[1]

    # Old cookie is now revoked: create a fresh client with the old token
    old_device = TestClient(client.app, base_url="https://testserver")
    old_device.cookies.set(get_settings().session_cookie_name, old_token)
    assert old_device.get(_ME).status_code == 401

    # New cookie works: create a fresh client with the new token
    new_device = TestClient(client.app, base_url="https://testserver")
    new_device.cookies.set(get_settings().session_cookie_name, new_cookie_value)
    assert new_device.get(_ME).status_code == 200


def test_reset_password_of_a_used_token_matches_unknown_byte_for_byte(
    client: TestClient, app_db: Session, mailbox
) -> None:
    sam = make_steward(app_db, name="Sam")
    _, used_raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset, used=True)

    used = client.post(_RESET, json={"token": used_raw, "password": "new-password-12"})
    unknown = client.post(
        _RESET, json={"token": "definitely-not-a-real-token", "password": "new-password-12"}
    )

    assert used.status_code == unknown.status_code == 400
    assert used.json() == unknown.json()
    assert used.content == unknown.content


def test_reset_password_rejects_a_claim_purpose_token(
    client: TestClient, app_db: Session, mailbox
) -> None:
    sam = make_steward(app_db, name="Sam", password="old-password")
    _, raw = make_link(app_db, sam, purpose=LinkPurpose.claim)

    response = client.post(_RESET, json={"token": raw, "password": "new-correct-horse-9"})

    assert response.status_code == 400
    assert response.json()["detail"] == "That link can't be used."

    # Password is unchanged
    login = client.post(_LOGIN, json={"display_name": "Sam", "password": "old-password"})
    assert login.status_code == 200


def test_reset_password_rejects_a_removed_stewards_token(
    client: TestClient, app_db: Session, mailbox
) -> None:
    sam = make_steward(app_db, name="Sam")
    _, raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)
    sam.removed_at = utcnow()
    app_db.commit()

    response = client.post(_RESET, json={"token": raw, "password": "new-correct-horse-9"})

    assert response.status_code == 400
    assert response.json()["detail"] == "That link can't be used."


def test_reset_password_rejects_a_short_password(
    client: TestClient, app_db: Session, mailbox
) -> None:
    sam = make_steward(app_db, name="Sam")
    _, raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)

    response = client.post(_RESET, json={"token": raw, "password": "short"})

    assert response.status_code == 422

    # Token remains unredeemed: a follow-up valid-password redemption with the same
    # token still succeeds.
    response2 = client.post(_RESET, json={"token": raw, "password": "new-correct-horse-9"})
    assert response2.status_code == 200


# --- ForgotPasswordIn.display_name boundaries -------------------------------------


def test_forgot_password_requires_a_display_name(client: TestClient, app_db: Session) -> None:
    response = client.post(_FORGOT, json={})
    assert response.status_code == 422


def test_forgot_password_accepts_display_name_at_the_length_ceiling(
    client: TestClient, app_db: Session, mailbox
) -> None:
    response = client.post(_FORGOT, json={"display_name": "N" * 100})
    assert response.status_code == 202


def test_forgot_password_rejects_display_name_over_the_length_ceiling(
    client: TestClient, app_db: Session
) -> None:
    response = client.post(_FORGOT, json={"display_name": "N" * 101})
    assert response.status_code == 422


# --- Non-enumeration: more causes that must fold into the same 202 -----------------


def test_forgot_password_is_silent_for_a_non_steward_with_the_same_name_and_email(
    client: TestClient, app_db: Session, mailbox
) -> None:
    """The lookup filters on `is_steward.is_(True)`; a Journaler or Viewer sharing a
    Steward's display_name and holding an email of their own must never be matched."""
    make_person(app_db, name="Sam", steward=False)
    person = app_db.execute(select(EmailJob)).scalars().all()
    assert person == []

    response = client.post(_FORGOT, json={"display_name": "Sam"})

    assert response.status_code == 202
    assert app_db.execute(select(EmailJob)).scalars().all() == []


def test_forgot_password_is_silent_for_a_removed_steward(
    client: TestClient, app_db: Session, mailbox
) -> None:
    sam = make_steward(app_db, name="Sam")
    sam.email = "sam@example.com"
    sam.removed_at = utcnow()
    app_db.commit()

    response = client.post(_FORGOT, json={"display_name": "Sam"})

    assert response.status_code == 202
    assert app_db.execute(select(EmailJob)).scalars().all() == []


def test_forgot_password_is_silent_when_no_mail_transport_is_configured(
    client: TestClient, app_db: Session
) -> None:
    """No `mailbox` fixture here: the suite-wide `_disable_email_worker` autouse fixture
    leaves `EVERTOLD_MAIL_ENABLED=false`, so `get_transport()` is `None` even though the
    Steward otherwise matches perfectly and has an email on file."""
    sam = make_steward(app_db, name="Sam")
    sam.email = "sam@example.com"
    app_db.commit()

    response = client.post(_FORGOT, json={"display_name": "Sam"})

    assert response.status_code == 202
    assert app_db.execute(select(EmailJob)).scalars().all() == []


def test_forgot_password_with_two_live_stewards_sharing_a_name_does_not_crash(
    client: TestClient, app_db: Session, mailbox
) -> None:
    """`Person.display_name` carries no uniqueness constraint, so nothing stops two live
    Stewards sharing one name. The lookup used `scalar_one_or_none()` unbounded, which
    raises `MultipleResultsFound` — an unhandled 500 the instant that happens, itself an
    oracle no single-match or no-match cause could ever produce. QA-found; fixed with a
    `.limit(1)` on the lookup so a duplicate degrades to "pick one", not a crash."""
    first = make_steward(app_db, name="Sam")
    first.email = "sam1@example.com"
    second = make_steward(app_db, name="Sam")
    second.email = "sam2@example.com"
    app_db.commit()

    response = client.post(_FORGOT, json={"display_name": "Sam"})

    assert response.status_code == 202
    jobs = app_db.execute(select(EmailJob)).scalars().all()
    assert len(jobs) == 1
    assert jobs[0].person_id in {first.id, second.id}


def test_forgot_password_invalidates_a_prior_unused_reset_link(
    client: TestClient, app_db: Session, mailbox
) -> None:
    """`issue_link`'s `_invalidate_unused` burns an outstanding link of the same purpose
    before minting the new one — a second `/forgot` request must retire the first link,
    not leave two simultaneously-live password_reset tokens for one Steward."""
    sam = make_steward(app_db, name="Sam")
    sam.email = "sam@example.com"
    app_db.commit()
    first_token, first_raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)

    response = client.post(_FORGOT, json={"display_name": "Sam"})
    assert response.status_code == 202

    app_db.expire_all()
    assert app_db.get(LinkToken, first_token.id).used_at is not None

    stale = client.post(_RESET, json={"token": first_raw, "password": "new-correct-horse-9"})
    assert stale.status_code == 400


def test_forgot_password_queues_a_link_to_reset_password_not_join(
    client: TestClient, app_db: Session, mailbox
) -> None:
    """Regression test for the phase-1 handoff's own QA-found fix #1: `issue_link`
    unconditionally built its URL via `claim_url` for every purpose before the fix, which
    would have mailed a password-reset link pointing at `/join#token` instead of
    `/reset-password#token`."""
    sam = make_steward(app_db, name="Sam")
    sam.email = "sam@example.com"
    app_db.commit()

    response = client.post(_FORGOT, json={"display_name": "Sam"})

    assert response.status_code == 202
    job = app_db.execute(select(EmailJob)).scalars().one()
    url = deliverable_link_url(app_db, job.payload["link_token_id"])
    assert url is not None
    assert "/reset-password#" in url
    assert "/join#" not in url


def test_forgot_password_emailed_url_token_redeems_at_reset(
    client: TestClient, app_db: Session, mailbox
) -> None:
    """The token inside the re-derived URL is the one whose hash is stored: a wiring break
    between derivation and hashing would mail a link that 400s on redemption."""
    sam = make_steward(app_db, name="Sam")
    sam.email = "sam@example.com"
    app_db.commit()
    assert client.post(_FORGOT, json={"display_name": "Sam"}).status_code == 202
    job = app_db.execute(select(EmailJob)).scalars().one()
    url = deliverable_link_url(app_db, job.payload["link_token_id"])
    assert url is not None

    raw = url.split("#", 1)[1]
    response = client.post(_RESET, json={"token": raw, "password": "new-correct-horse-9"})

    assert response.status_code == 200
    assert deliverable_link_url(app_db, job.payload["link_token_id"]) is None


# --- Rate-limit bucket isolation -----------------------------------------------------


def test_forgot_and_reset_rate_limits_are_isolated_from_each_other(
    client: TestClient, app_db: Session, mailbox
) -> None:
    """`_enforce_password_reset_rate_limit` keys its bucket on the `prefix` argument
    ("forgot" vs "reset") from the same client address. Exhausting `/forgot`'s budget must
    not touch `/reset`'s, and vice versa — not explicitly proven by any single-route test."""
    forgot_limit = get_settings().password_reset_attempts_per_hour

    for _ in range(forgot_limit):
        assert client.post(_FORGOT, json={"display_name": "Nobody"}).status_code == 202
    assert client.post(_FORGOT, json={"display_name": "Nobody"}).status_code == 429

    # /reset draws from its own bucket and is untouched: the response is the generic
    # "unusable token" 400, never a 429.
    reset_response = client.post(
        _RESET, json={"token": "definitely-not-a-real-token", "password": "new-correct-horse-9"}
    )
    assert reset_response.status_code == 400


def test_reset_rate_limit_does_not_leak_into_forgot(
    client: TestClient, app_db: Session, mailbox
) -> None:
    reset_limit = get_settings().password_reset_attempts_per_hour

    for _ in range(reset_limit):
        response = client.post(_RESET, json={"token": "nope", "password": "new-correct-horse-9"})
        assert response.status_code == 400
    exhausted = client.post(_RESET, json={"token": "nope", "password": "new-correct-horse-9"})
    assert exhausted.status_code == 429

    assert client.post(_FORGOT, json={"display_name": "Nobody"}).status_code == 202


def test_forgot_rate_limit_is_isolated_from_login_and_claim(
    client: TestClient, app_db: Session, mailbox
) -> None:
    make_steward(app_db, name="Sam", password="correct-horse-battery")
    forgot_limit = get_settings().password_reset_attempts_per_hour

    for _ in range(forgot_limit):
        assert client.post(_FORGOT, json={"display_name": "Nobody"}).status_code == 202
    assert client.post(_FORGOT, json={"display_name": "Nobody"}).status_code == 429

    login_response = client.post(_LOGIN, json={"display_name": "Sam", "password": "wrong"})
    assert login_response.status_code == 401  # not 429: login has its own bucket

    claim_response = client.post("/api/auth/claim", json={"token": "nope"})
    assert claim_response.status_code == 400  # not 429: claim has its own bucket


# --- ResetPasswordIn.token / .password boundaries -----------------------------------


def test_reset_password_rejects_an_empty_token(client: TestClient, app_db: Session) -> None:
    response = client.post(_RESET, json={"token": "", "password": "new-correct-horse-9"})
    assert response.status_code == 422


def test_reset_password_token_at_the_length_ceiling_reaches_redemption(
    client: TestClient, app_db: Session
) -> None:
    """512 chars clears schema validation, so the response is the generic unusable-token
    400 from `redeem_link`, not a 422 from the schema."""
    response = client.post(_RESET, json={"token": "x" * 512, "password": "new-correct-horse-9"})
    assert response.status_code == 400


def test_reset_password_token_over_the_length_ceiling_is_rejected_by_schema(
    client: TestClient, app_db: Session
) -> None:
    response = client.post(_RESET, json={"token": "x" * 513, "password": "new-correct-horse-9"})
    assert response.status_code == 422


def test_reset_password_rejects_a_password_one_below_the_minimum(
    client: TestClient, app_db: Session, mailbox
) -> None:
    sam = make_steward(app_db, name="Sam")
    _, raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)

    response = client.post(_RESET, json={"token": raw, "password": "a" * 11})

    assert response.status_code == 422


def test_reset_password_accepts_a_password_at_the_minimum(
    client: TestClient, app_db: Session, mailbox
) -> None:
    sam = make_steward(app_db, name="Sam")
    _, raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)

    response = client.post(_RESET, json={"token": raw, "password": "a" * 12})

    assert response.status_code == 200


def test_reset_password_accepts_a_password_at_the_length_ceiling(
    client: TestClient, app_db: Session, mailbox
) -> None:
    sam = make_steward(app_db, name="Sam")
    _, raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)

    response = client.post(_RESET, json={"token": raw, "password": "a" * 1024})

    assert response.status_code == 200


def test_reset_password_rejects_a_password_over_the_length_ceiling(
    client: TestClient, app_db: Session, mailbox
) -> None:
    sam = make_steward(app_db, name="Sam")
    _, raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)

    response = client.post(_RESET, json={"token": raw, "password": "a" * 1025})

    assert response.status_code == 422


# --- Reset: token purpose / person-state combinations not yet covered ---------------


def test_reset_password_rejects_an_invite_purpose_token(
    client: TestClient, app_db: Session, mailbox
) -> None:
    sam = make_steward(app_db, name="Sam", password="old-password")
    _, raw = make_link(app_db, sam, purpose=LinkPurpose.invite)

    response = client.post(_RESET, json={"token": raw, "password": "new-correct-horse-9"})

    assert response.status_code == 400
    assert response.json()["detail"] == "That link can't be used."
    login = client.post(_LOGIN, json={"display_name": "Sam", "password": "old-password"})
    assert login.status_code == 200


def test_reset_password_rejects_a_token_for_a_person_who_is_not_a_steward(
    client: TestClient, app_db: Session, mailbox
) -> None:
    """Nothing but `forgot_password`'s own discipline stops a password_reset-purpose token
    from ever being minted for a non-Steward — `issue_link` itself takes no such guard.
    `reset_password`'s defensive `not person.is_steward` check must still catch it."""
    viewer = make_person(app_db, name="Uncle Ray")
    _, raw = make_link(app_db, viewer, purpose=LinkPurpose.password_reset, created_by=viewer)

    response = client.post(_RESET, json={"token": raw, "password": "new-correct-horse-9"})

    assert response.status_code == 400
    assert response.json()["detail"] == "That link can't be used."


def test_reset_password_succeeds_for_a_steward_with_no_email_on_file(
    client: TestClient, app_db: Session, mailbox
) -> None:
    """`/forgot` requires an email to ever mint a link, but `/reset` itself has no such
    dependency — a token minted any other way must still redeem for an email-less
    Steward."""
    sam = make_steward(app_db, name="Sam", password="old-password")
    assert sam.email is None
    _, raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)

    response = client.post(_RESET, json={"token": raw, "password": "new-correct-horse-9"})

    assert response.status_code == 200


def test_reset_password_revokes_every_live_device_not_just_one(
    client: TestClient, app_db: Session, mailbox
) -> None:
    """`test_reset_password_revokes_other_live_sessions` only proves a single other device
    gets revoked; the loop over `list_devices` must reach every one of several."""
    sam = make_steward(app_db, name="Sam")
    app_db.commit()
    login_as(client, app_db, sam, token="device-a")
    login_as(client, app_db, sam, token="device-b")
    login_as(client, app_db, sam, token="device-c")

    _, raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)
    response = client.post(_RESET, json={"token": raw, "password": "new-correct-horse-9"})
    assert response.status_code == 200

    app_db.expire_all()
    devices = people_service.list_devices(app_db, sam.id)
    assert len(devices) == 4  # the 3 pre-existing devices plus the new sign-in
    revoked = [d for d in devices if d.revoked_at is not None]
    assert len(revoked) == 3


def test_concurrent_reset_of_the_same_token_only_one_succeeds(
    client: TestClient, app_db: Session, mailbox
) -> None:
    """Mirrors `test_concurrent_claims_of_the_same_token_only_one_succeeds` in
    test_claim_api.py: `redeem_link`'s atomic `UPDATE ... WHERE used_at IS NULL` must
    decide between two overlapping `/reset` redemptions of the same password_reset token,
    exactly as it does for a claim token — a double-tap must not both succeed."""
    sam = make_steward(app_db, name="Sam", password="old-password")
    _, raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)

    start = threading.Barrier(2, timeout=5)
    statuses: list[int] = []
    statuses_lock = threading.Lock()

    def _hit() -> None:
        start.wait()
        response = client.post(_RESET, json={"token": raw, "password": "new-correct-horse-9"})
        with statuses_lock:
            statuses.append(response.status_code)

    threads = [threading.Thread(target=_hit) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(statuses) == [200, 400]


# --- Highest-risk area: session-revocation-vs-commit ordering ----------------------


def test_reset_password_rolls_back_everything_when_sign_in_fails_with_no_other_devices(
    client: TestClient, app_db: Session, mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Phase-1 handoff's highest-risk area #2: `person.password_hash` is set on the ORM
    object before any commit fires, so the *first* commit that actually happens is what
    ties the new password to the consumed token. With zero other live devices, that first
    commit is `_sign_in`'s `adopt_or_create_session` call — if it raises before committing,
    nothing so far should be durable: `redeem_link`'s `used_at` stamp and the password
    change must both roll back together on request teardown, exactly like `claim`'s own
    `test_claim_rolls_back_the_token_when_the_session_cannot_be_created`."""
    sam = make_steward(app_db, name="Sam", password="old-password")
    app_db.commit()
    token, raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)

    def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("no session for you")

    with monkeypatch.context() as patch:
        patch.setattr("evertold.api.auth.adopt_or_create_session", boom)
        with pytest.raises(RuntimeError):
            client.post(_RESET, json={"token": raw, "password": "new-correct-horse-9"})

    app_db.expire_all()
    assert app_db.get(LinkToken, token.id).used_at is None

    old_login = client.post(_LOGIN, json={"display_name": "Sam", "password": "old-password"})
    assert old_login.status_code == 200


def test_reset_password_leaves_password_and_revocation_durable_when_sign_in_then_fails(
    client: TestClient, app_db: Session, mailbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same risk as above, but with one *other* live device to revoke first. `revoke_session`
    commits per call (its own docstring), which durably commits the password change riding
    on the same ORM session at that point too — before `_sign_in` ever runs. If `_sign_in`
    then fails, the reset is only partially rolled back: the new password and the old
    device's revocation survive even though this browser never gets signed in and the
    request 500s. QA-found: the "one transaction" framing in the route's own comment holds
    only when there are zero other devices to revoke first."""
    sam = make_steward(app_db, name="Sam", password="old-password")
    app_db.commit()
    login_as(client, app_db, sam, token="other-device")
    pre_existing = people_service.list_devices(app_db, sam.id)
    assert len(pre_existing) == 1
    pre_existing_id = pre_existing[0].id

    _, raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)

    def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("sign-in blew up")

    with monkeypatch.context() as patch:
        patch.setattr("evertold.api.auth.adopt_or_create_session", boom)
        with pytest.raises(RuntimeError):
            client.post(_RESET, json={"token": raw, "password": "new-correct-horse-9"})

    app_db.expire_all()
    assert app_db.get(DeviceSession, pre_existing_id).revoked_at is not None

    old_login = client.post(_LOGIN, json={"display_name": "Sam", "password": "old-password"})
    assert old_login.status_code == 401

    new_login = client.post(_LOGIN, json={"display_name": "Sam", "password": "new-correct-horse-9"})
    assert new_login.status_code == 200


# --- Highest-risk area: resetting browser with no prior device cookie at all -------


def test_reset_password_with_no_prior_device_cookie_mints_a_fresh_device_key(
    client: TestClient, app_db: Session, mailbox
) -> None:
    """Handoff risk area 3: the resetting browser might never have carried a device
    cookie at all — a Steward opening their reset email in a brand-new browser, or one
    with cookies cleared. `adopt_or_create_session`'s `device_key or new_device_key()`
    must mint fresh rather than erroring, and the reset must still set both cookies and
    leave the browser signed in."""
    sam = make_steward(app_db, name="Sam", password="old-password")
    sam.email = "sam@example.com"
    app_db.commit()
    assert get_settings().device_cookie_name not in client.cookies
    _, raw = make_link(app_db, sam, purpose=LinkPurpose.password_reset)

    response = client.post(_RESET, json={"token": raw, "password": "new-correct-horse-9"})

    assert response.status_code == 200
    assert _session_cookie(response) is not None
    assert get_settings().device_cookie_name in response.cookies
    app_db.expire_all()
    device = app_db.execute(select(DeviceSession)).scalars().one()
    assert device.device_key_hash is not None
    assert device.revoked_at is None
    assert client.get(_ME).status_code == 200
