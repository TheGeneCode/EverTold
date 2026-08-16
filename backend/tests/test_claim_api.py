"""`POST /api/auth/claim`: the public, unauthenticated route an elder actually walks.

One open of a texted link has to turn into a durable session with no password typed, and
every failure has to look identical from outside.
"""

import logging

import pytest
from factories import make_audience, make_journal, make_link, make_person
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.models import AudienceMember, DeviceSession, Grant, GrantRole, LinkPurpose
from evertold.models.base import utcnow

_CLAIM = "/api/auth/claim"
_ME = "/api/auth/me"


def _claim(client: TestClient, token: str):  # noqa: ANN202 — httpx Response
    return client.post(_CLAIM, json={"token": token})


def test_claim_signs_the_person_in(client: TestClient, app_db: Session) -> None:
    make_person(app_db, name="Sam", steward=True)
    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma, title="Grandma's journal")
    _, raw = make_link(app_db, grandma)

    response = _claim(client, raw)

    assert response.status_code == 200
    body = response.json()
    assert body["role"] == "journaler"
    assert body["person_name"] == "Grandma"
    assert body["journal_title"] == "Grandma's journal"
    assert body["steward_name"] == "Sam"
    assert client.get(_ME).json()["id"] == grandma.id


def test_claim_marks_the_token_used(client: TestClient, app_db: Session) -> None:
    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma)
    _, raw = make_link(app_db, grandma)

    assert _claim(client, raw).status_code == 200
    second = _claim(client, raw)

    assert second.status_code == 400
    assert set(second.json()) == {"steward_name"}


def test_claim_of_an_expired_link_matches_an_unknown_one_byte_for_byte(
    client: TestClient, app_db: Session
) -> None:
    """Unknown, used, and expired must be one indistinguishable outcome."""
    make_person(app_db, name="Sam", steward=True)
    grandma = make_person(app_db, name="Grandma")
    _, expired_raw = make_link(app_db, grandma, expires_in_days=-1)

    expired = _claim(client, expired_raw)
    unknown = _claim(client, "definitely-not-a-real-token")

    assert expired.status_code == unknown.status_code == 400
    assert expired.json() == unknown.json()


def test_claim_of_a_used_link_matches_too(client: TestClient, app_db: Session) -> None:
    grandma = make_person(app_db, name="Grandma")
    _, used_raw = make_link(app_db, grandma, used=True)

    used = _claim(client, used_raw)
    unknown = _claim(client, "definitely-not-a-real-token")

    assert used.status_code == unknown.status_code == 400
    assert used.json() == unknown.json()


def test_claim_of_a_viewer_link_reports_the_journalers_name(
    client: TestClient, app_db: Session
) -> None:
    make_person(app_db, name="Sam", steward=True)
    grandma = make_person(app_db, name="Grandma")
    journal = make_journal(app_db, grandma, title="Grandma's journal")
    audience = make_audience(app_db, journal, [], name="Family")
    uncle = make_person(app_db, name="Uncle Ray")
    _, raw = make_link(
        app_db,
        uncle,
        purpose=LinkPurpose.invite,
        grant_payload={"journal_id": journal.id, "audience_ids": [audience.id]},
    )

    response = _claim(client, raw)

    assert response.status_code == 200
    body = response.json()
    assert body["role"] == "viewer"
    assert body["journaler_name"] == "Grandma"
    assert body["journal_title"] == "Grandma's journal"

    app_db.expire_all()
    grant = app_db.get(Grant, {"journal_id": journal.id, "person_id": uncle.id})
    assert grant is not None
    assert grant.role is GrantRole.viewer
    assert (
        app_db.get(AudienceMember, {"audience_id": audience.id, "person_id": uncle.id}) is not None
    )


def test_claim_is_rate_limited(client: TestClient, app_db: Session) -> None:
    make_person(app_db, name="Sam", steward=True)
    attempts = get_settings().claim_attempts_per_hour

    statuses = [_claim(client, f"bogus-{index}").status_code for index in range(attempts + 1)]

    assert statuses[0] == 400
    assert statuses[-1] == 429


def test_claim_rolls_back_the_token_when_the_session_cannot_be_created(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure after redemption must not burn the link — it may be the only one."""
    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma)
    token, raw = make_link(app_db, grandma)

    def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("no session for you")

    monkeypatch.setattr("evertold.api.auth.create_device_session", boom)

    with pytest.raises(RuntimeError):
        _claim(client, raw)

    app_db.expire_all()
    assert app_db.get(type(token), token.id).used_at is None


def test_claim_does_not_sign_in_on_a_bad_token(client: TestClient, app_db: Session) -> None:
    make_person(app_db, name="Sam", steward=True)

    assert _claim(client, "nope").status_code == 400
    assert client.get(_ME).status_code == 401
    assert app_db.execute(select(DeviceSession)).scalars().all() == []


def test_claim_without_a_steward_still_answers_kindly(client: TestClient, app_db: Session) -> None:
    """A family with no Steward is unreachable in practice, but must not 500."""
    response = _claim(client, "nope")

    assert response.status_code == 400
    assert response.json() == {"steward_name": "the person who set this up"}


def test_no_token_value_appears_in_logs(
    client: TestClient, app_db: Session, caplog: pytest.LogCaptureFixture
) -> None:
    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma)
    _, raw = make_link(app_db, grandma)

    with caplog.at_level(logging.DEBUG, logger="evertold"):
        _claim(client, raw)
        _claim(client, raw)
        _claim(client, "some-other-token")

    assert caplog.records, "expected the claim path to log something"
    assert all(raw not in record.getMessage() for record in caplog.records)


def test_claim_session_expiry_uses_the_elder_window(client: TestClient, app_db: Session) -> None:
    """An elder's claimed session must get the long window, not the Steward's short one."""
    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma)
    _, raw = make_link(app_db, grandma)

    _claim(client, raw)

    device = app_db.execute(select(DeviceSession)).scalars().one()
    device.last_seen_at = utcnow() - get_settings().session_window(is_steward=True)
    app_db.commit()

    assert client.get(_ME).status_code == 200


def test_claim_of_an_invite_with_empty_grant_payload_degrades_kindly(
    client: TestClient, app_db: Session
) -> None:
    """An invite link is normally minted with a `grant_payload` naming a journal, but
    a Steward can reissue "invite" for someone who never had one (see
    test_reissue_an_invite_for_someone_with_no_prior_invite_does_not_crash in
    test_admin_api.py), producing an empty payload. Claiming it must degrade to a
    generic response, not crash."""
    make_person(app_db, name="Sam", steward=True)
    uncle = make_person(app_db, name="Uncle Ray")
    _, raw = make_link(app_db, uncle, purpose=LinkPurpose.invite, grant_payload={})

    response = _claim(client, raw)

    assert response.status_code == 200
    body = response.json()
    assert body["role"] == "viewer"
    assert body["journal_title"] == "your journal"
    assert body["journaler_name"] is None


def test_claim_of_an_invite_naming_a_nonexistent_journal_does_not_crash(
    client: TestClient, app_db: Session
) -> None:
    """`grant_payload["journal_id"]` could name a journal that no longer resolves.
    There is no delete-journal path in v1, but the payload is just JSON on the
    token row — nothing stops it from going stale. `_journal_for_claim` must treat
    that as "no journal", not raise."""
    make_person(app_db, name="Sam", steward=True)
    uncle = make_person(app_db, name="Uncle Ray")
    _, raw = make_link(
        app_db,
        uncle,
        purpose=LinkPurpose.invite,
        grant_payload={"journal_id": "does-not-exist", "audience_ids": []},
    )

    response = _claim(client, raw)

    assert response.status_code == 200
    assert response.json()["journal_title"] == "your journal"
    assert response.json()["journaler_name"] is None


def test_claiming_a_second_link_while_already_signed_in_switches_identity(
    client: TestClient, app_db: Session
) -> None:
    """`claim` never checks for an existing session — it mints a new one and
    overwrites the cookie unconditionally. Documenting current behaviour: claiming a
    second link on the same browser switches who the browser is signed in as, rather
    than erroring or merging identities."""
    make_person(app_db, name="Sam", steward=True)
    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma)
    _, first_raw = make_link(app_db, grandma)
    _claim(client, first_raw)
    assert client.get(_ME).json()["id"] == grandma.id

    grandpa = make_person(app_db, name="Grandpa")
    make_journal(app_db, grandpa)
    _, second_raw = make_link(app_db, grandpa)

    response = _claim(client, second_raw)

    assert response.status_code == 200
    assert client.get(_ME).json()["id"] == grandpa.id


def test_claim_role_reflects_the_tokens_purpose_not_the_persons_actual_standing(
    client: TestClient, app_db: Session
) -> None:
    """`ClaimOut.role` is derived from the redeemed token's `purpose` alone, not from
    whether the person actually owns a journal. Nothing stops a Steward from
    reissuing a claim-purpose link for an existing Viewer through the admin API, and
    claiming it then reports "journaler" even though the person owns no journal.
    Documented as a real, surprising-but-not-crashing behaviour."""
    make_person(app_db, name="Sam", steward=True)
    journaler = make_person(app_db, name="Grandma")
    make_journal(app_db, journaler)
    viewer = make_person(app_db, name="Uncle Ray")
    _, raw = make_link(app_db, viewer, purpose=LinkPurpose.claim)

    response = _claim(client, raw)

    assert response.status_code == 200
    body = response.json()
    assert body["role"] == "journaler"
    assert body["journal_title"] == "your journal"


def test_claim_of_a_stewards_own_link_reports_steward_not_journaler(
    client: TestClient, app_db: Session
) -> None:
    """Nothing in `issue_link`/`reissue_link` refuses a Steward as the target person.
    Claiming such a link must not crash — and it does authenticate the Steward,
    bypassing their password entirely. `role` must reflect that the person actually
    is a Steward regardless of the token's purpose, so `/join` can greet them as one
    instead of showing the Journaler's "Start writing" screen."""
    steward = make_person(app_db, name="Sam", steward=True)
    _, raw = make_link(app_db, steward, purpose=LinkPurpose.claim, created_by=steward)

    response = _claim(client, raw)

    assert response.status_code == 200
    assert response.json()["role"] == "steward"
    me = client.get(_ME).json()
    assert me["id"] == steward.id
    assert me["is_steward"] is True


def test_claim_greets_a_steward_who_writes_as_a_journaler(
    client: TestClient, app_db: Session
) -> None:
    """A `claim` link exists because somebody is about to write — a Steward who also writes
    must not be greeted as an administrator on the first screen they ever see."""
    steward = make_person(app_db, name="Sam", steward=True)
    make_journal(app_db, steward, title="Sam's journal")
    _, raw = make_link(app_db, steward, purpose=LinkPurpose.claim, created_by=steward)

    response = _claim(client, raw)

    assert response.status_code == 200
    assert response.json()["role"] == "journaler"


def test_claim_greets_a_bare_steward_as_a_steward(client: TestClient, app_db: Session) -> None:
    """A claim link with no journal behind it is the Steward's own device link."""
    steward = make_person(app_db, name="Sam", steward=True)
    _, raw = make_link(app_db, steward, purpose=LinkPurpose.claim, created_by=steward)

    response = _claim(client, raw)

    assert response.status_code == 200
    assert response.json()["role"] == "steward"


def test_claim_greets_an_ordinary_journaler_unchanged(
    client: TestClient, app_db: Session
) -> None:
    make_person(app_db, name="Sam", steward=True)
    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma)
    _, raw = make_link(app_db, grandma, purpose=LinkPurpose.claim)

    response = _claim(client, raw)

    assert response.status_code == 200
    assert response.json()["role"] == "journaler"


def test_claim_greets_an_invite_as_a_viewer(client: TestClient, app_db: Session) -> None:
    """Being a Steward must not hijack an invite's greeting."""
    steward = make_person(app_db, name="Sam", steward=True)
    grandma = make_person(app_db, name="Grandma")
    journal = make_journal(app_db, grandma, title="Grandma's journal")
    audience = make_audience(app_db, journal, [], name="Family")
    _, raw = make_link(
        app_db,
        steward,
        purpose=LinkPurpose.invite,
        grant_payload={"journal_id": journal.id, "audience_ids": [audience.id]},
    )

    response = _claim(client, raw)

    assert response.status_code == 200
    assert response.json()["role"] == "viewer"


def test_claim_journal_title_for_a_steward_who_writes(
    client: TestClient, app_db: Session
) -> None:
    steward = make_person(app_db, name="Sam", steward=True)
    make_journal(app_db, steward, title="Sam's journal")
    _, raw = make_link(app_db, steward, purpose=LinkPurpose.claim, created_by=steward)

    response = _claim(client, raw)

    assert response.status_code == 200
    assert response.json()["journal_title"] == "Sam's journal"
