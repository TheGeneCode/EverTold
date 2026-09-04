"""`POST /api/auth/claim`: the public, unauthenticated route an elder actually walks.

One open of a texted link has to turn into a durable session with no password typed, and
every failure has to look identical from outside.
"""

import logging
import threading

import pytest
from factories import login_as, make_audience, make_grant, make_journal, make_link, make_person
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold import db
from evertold.api import auth as auth_module
from evertold.config import get_settings
from evertold.models import (
    AudienceMember,
    DeviceSession,
    Grant,
    GrantRole,
    LinkPurpose,
    RevokeReason,
)
from evertold.models.base import utcnow
from evertold.people import service as people_service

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

    monkeypatch.setattr("evertold.api.auth.adopt_or_create_session", boom)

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


def test_claim_greets_an_ordinary_journaler_unchanged(client: TestClient, app_db: Session) -> None:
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


def test_claim_journal_title_for_a_steward_who_writes(client: TestClient, app_db: Session) -> None:
    steward = make_person(app_db, name="Sam", steward=True)
    make_journal(app_db, steward, title="Sam's journal")
    _, raw = make_link(app_db, steward, purpose=LinkPurpose.claim, created_by=steward)

    response = _claim(client, raw)

    assert response.status_code == 200
    assert response.json()["journal_title"] == "Sam's journal"


def test_reclaim_on_the_same_device_leaves_one_live_session(
    client: TestClient, app_db: Session
) -> None:
    """Phase 3: a re-claim on the same browser *adopts* its existing row in place rather
    than revoking it and minting a successor — see `auth/sessions.py::adopt_or_create_session`
    and the `_session.id` guard in the `claim` route."""
    make_person(app_db, name="Sam", steward=True)
    person = make_person(app_db, name="P")
    make_journal(app_db, person)
    _, raw_a = make_link(app_db, person)
    _claim(client, raw_a)

    _, raw_b = make_link(app_db, person)
    _claim(client, raw_b)

    sessions = (
        app_db.execute(select(DeviceSession).where(DeviceSession.person_id == person.id))
        .scalars()
        .all()
    )
    assert len(sessions) == 1
    assert sessions[0].revoked_at is None


def test_reclaim_reports_returning(client: TestClient, app_db: Session) -> None:
    make_person(app_db, name="Sam", steward=True)
    person = make_person(app_db, name="P")
    make_journal(app_db, person)
    _, raw_a = make_link(app_db, person)
    _claim(client, raw_a)

    _, raw_b = make_link(app_db, person)
    response = _claim(client, raw_b)

    assert response.status_code == 200
    assert response.json()["returning"] is True


def test_first_claim_is_not_returning(client: TestClient, app_db: Session) -> None:
    make_person(app_db, name="Sam", steward=True)
    person = make_person(app_db, name="P")
    make_journal(app_db, person)
    _, raw = make_link(app_db, person)

    response = _claim(client, raw)

    assert response.status_code == 200
    assert response.json()["returning"] is False


def test_claim_does_not_revoke_a_different_persons_session(
    client: TestClient, app_db: Session
) -> None:
    make_person(app_db, name="Sam", steward=True)
    grandpa = make_person(app_db, name="Grandpa")
    make_journal(app_db, grandpa)
    _, raw_grandpa = make_link(app_db, grandpa)
    _claim(client, raw_grandpa)

    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma)
    _, raw_grandma = make_link(app_db, grandma)
    response = _claim(client, raw_grandma)

    grandpa_sessions = (
        app_db.execute(select(DeviceSession).where(DeviceSession.person_id == grandpa.id))
        .scalars()
        .all()
    )
    assert len(grandpa_sessions) == 1
    assert grandpa_sessions[0].revoked_at is None

    assert response.status_code == 200
    assert response.json()["returning"] is False

    grandma_sessions = (
        app_db.execute(select(DeviceSession).where(DeviceSession.person_id == grandma.id))
        .scalars()
        .all()
    )
    assert len(grandma_sessions) == 1
    assert grandma_sessions[0].revoked_at is None


def test_claim_with_a_revoked_cookie_is_not_returning(client: TestClient, app_db: Session) -> None:
    person = make_person(app_db, name="P")
    make_journal(app_db, person)
    _, raw_a = make_link(app_db, person)
    _claim(client, raw_a)

    device = (
        app_db.execute(select(DeviceSession).where(DeviceSession.person_id == person.id))
        .scalars()
        .one()
    )
    device.revoked_at = utcnow()
    app_db.commit()

    _, raw_b = make_link(app_db, person)
    response = _claim(client, raw_b)

    assert response.status_code == 200
    assert response.json()["returning"] is False

    live_sessions = (
        app_db.execute(select(DeviceSession).where(DeviceSession.person_id == person.id))
        .scalars()
        .all()
    )
    assert len([s for s in live_sessions if s.revoked_at is None]) == 1


def test_reclaim_still_signs_the_device_in(client: TestClient, app_db: Session) -> None:
    make_person(app_db, name="Sam", steward=True)
    person = make_person(app_db, name="P")
    make_journal(app_db, person)
    _, raw_a = make_link(app_db, person)
    _claim(client, raw_a)

    _, raw_b = make_link(app_db, person)
    _claim(client, raw_b)

    assert client.get("/api/auth/status").json()["signed_in"] is True


def test_reclaim_does_not_burn_the_link_on_the_revoke_path(
    client: TestClient, app_db: Session
) -> None:
    make_person(app_db, name="Sam", steward=True)
    person = make_person(app_db, name="P")
    make_journal(app_db, person)
    _, raw_a = make_link(app_db, person)
    _claim(client, raw_a)

    token_b, raw_b = make_link(app_db, person)
    response = _claim(client, raw_b)

    assert response.status_code == 200
    app_db.expire_all()
    assert app_db.get(type(token_b), token_b.id).used_at is not None


def test_a_promoted_reader_reclaims_and_is_greeted_as_a_journaler(
    client: TestClient, app_db: Session
) -> None:
    make_person(app_db, name="Sam", steward=True)
    uncle = make_person(app_db, name="Uncle")
    grandma = make_person(app_db, name="Grandma")
    grandmas_journal = make_journal(app_db, grandma, title="Grandma's journal")
    make_grant(app_db, grandmas_journal, uncle)

    login_as(client, app_db, uncle)

    people_service.give_journal(app_db, person_id=uncle.id, journal_title="Uncle's own journal")

    _, raw = make_link(app_db, uncle, purpose=LinkPurpose.claim, created_by=uncle)
    response = _claim(client, raw)

    assert response.status_code == 200
    body = response.json()
    assert body["role"] == "journaler"
    assert body["returning"] is True
    assert body["journal_title"] == "Uncle's own journal"


def test_reclaiming_an_invite_link_while_signed_in_as_the_same_person_reports_returning(
    client: TestClient, app_db: Session
) -> None:
    """`test_reclaim_reports_returning` only exercises a `claim`-purpose (journaler) link.
    `returning` is derived from person identity alone, not from the token's purpose — a
    Viewer re-opening an invite link on a browser that already holds their session must get
    the same "welcome back" treatment, and (Phase 3) the browser's existing row is adopted
    in place rather than left live alongside a new one."""
    make_person(app_db, name="Sam", steward=True)
    grandma = make_person(app_db, name="Grandma")
    journal = make_journal(app_db, grandma, title="Grandma's journal")
    audience = make_audience(app_db, journal, [], name="Family")
    uncle = make_person(app_db, name="Uncle Ray")
    _, first_raw = make_link(
        app_db,
        uncle,
        purpose=LinkPurpose.invite,
        grant_payload={"journal_id": journal.id, "audience_ids": [audience.id]},
    )
    assert _claim(client, first_raw).status_code == 200

    _, second_raw = make_link(
        app_db,
        uncle,
        purpose=LinkPurpose.invite,
        grant_payload={"journal_id": journal.id, "audience_ids": [audience.id]},
    )
    response = _claim(client, second_raw)

    assert response.status_code == 200
    body = response.json()
    assert body["role"] == "viewer"
    assert body["returning"] is True

    sessions = (
        app_db.execute(select(DeviceSession).where(DeviceSession.person_id == uncle.id))
        .scalars()
        .all()
    )
    assert len(sessions) == 1
    assert sessions[0].revoked_at is None


def test_claiming_from_a_fresh_device_does_not_disturb_a_live_session_elsewhere(
    client: TestClient, app_db: Session
) -> None:
    """The revoke-on-reclaim path is scoped to *this request's cookie*, not to the person.
    `test_claim_does_not_revoke_a_different_persons_session` covers the shared-tablet case
    (a different person's session on this browser); this covers the mirror case — the SAME
    person's own session, but on a browser that never held it. Claiming a second link from a
    brand-new, cookie-less browser must not reach across and revoke the session on their
    other device, and must report `returning: false` since *this* browser was never signed
    in as them."""
    make_person(app_db, name="Sam", steward=True)
    person = make_person(app_db, name="P")
    make_journal(app_db, person)
    _, raw_on_device_a = make_link(app_db, person)
    # A second TestClient against the same already-running app (lifespan already started by
    # the `client` fixture, so this one is used without its own `with`), so it carries its
    # own empty cookie jar rather than sharing `client`'s — the point of the test is two
    # genuinely distinct browsers, not two requests on one.
    device_a = TestClient(client.app, base_url="https://testserver")
    assert device_a.post(_CLAIM, json={"token": raw_on_device_a}).status_code == 200

    _, raw_on_device_b = make_link(app_db, person)
    response = _claim(client, raw_on_device_b)

    assert response.status_code == 200
    assert response.json()["returning"] is False

    sessions = (
        app_db.execute(select(DeviceSession).where(DeviceSession.person_id == person.id))
        .scalars()
        .all()
    )
    assert len(sessions) == 2
    assert all(s.revoked_at is None for s in sessions)


def test_concurrent_claims_of_the_same_token_only_one_succeeds(
    client: TestClient, app_db: Session
) -> None:
    """`redeem_link`'s docstring promises its atomic `UPDATE ... WHERE used_at IS NULL` — not
    a read-then-write — decides the race between two overlapping redemptions of one token,
    so a double-tap or a network retry replaying the same link can only ever mint one
    session. Exercised under real thread concurrency rather than trusting the sequential
    `test_claim_marks_the_token_used`, since the SQLite engine here is genuinely
    multi-connection (WAL mode, `check_same_thread=False`)."""
    make_person(app_db, name="Sam", steward=True)
    person = make_person(app_db, name="P")
    make_journal(app_db, person)
    _, raw = make_link(app_db, person)

    start = threading.Barrier(2, timeout=5)
    statuses: list[int] = []
    statuses_lock = threading.Lock()

    def _hit() -> None:
        start.wait()
        response = _claim(client, raw)
        with statuses_lock:
            statuses.append(response.status_code)

    threads = [threading.Thread(target=_hit) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(statuses) == [200, 400]
    sessions = (
        app_db.execute(select(DeviceSession).where(DeviceSession.person_id == person.id))
        .scalars()
        .all()
    )
    assert len(sessions) == 1


def test_concurrent_reclaim_of_two_different_links_leaves_one_row(
    client: TestClient, app_db: Session
) -> None:
    """Phase 3 closes the race this test used to document as "QA-found, unfixed": under the
    old `revoke_session` + `create_device_session` pair, two concurrent re-claims for the
    same person on the same browser could both read the same pre-race session as `existing`
    and each mint their *own* new row, leaving two live sessions for one browser.

    `claim` now calls `adopt_or_create_session` once, which finds this browser's existing
    adoptable row and rotates it **in place** — an UPDATE keyed on the row's `id`, not an
    INSERT — so two concurrent callers can only ever race to update the same row, never to
    mint two. Exercised under real thread concurrency (`start` barrier at the request
    boundary, matching `test_concurrent_claims_of_the_same_token_only_one_succeeds` — gating
    a function *inside* `adopt_or_create_session`'s own still-open transaction would just
    deadlock the two threads against SQLite's write lock)."""
    make_person(app_db, name="Sam", steward=True)
    person = make_person(app_db, name="P")
    make_journal(app_db, person)
    _, raw_first = make_link(app_db, person)
    assert _claim(client, raw_first).status_code == 200

    _, raw_a = make_link(app_db, person)
    _, raw_b = make_link(app_db, person)

    start = threading.Barrier(2, timeout=5)
    statuses: list[int] = []
    statuses_lock = threading.Lock()

    def _hit(raw_token: str) -> None:
        start.wait()
        response = _claim(client, raw_token)
        with statuses_lock:
            statuses.append(response.status_code)

    threads = [
        threading.Thread(target=_hit, args=(raw_a,)),
        threading.Thread(target=_hit, args=(raw_b,)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert statuses == [200, 200]

    app_db.expire_all()
    sessions = (
        app_db.execute(select(DeviceSession).where(DeviceSession.person_id == person.id))
        .scalars()
        .all()
    )
    live = [s for s in sessions if s.revoked_at is None]
    assert len(live) == 1


def test_claim_replaces_a_pre_device_key_session_and_sets_a_device_key(
    client: TestClient, app_db: Session
) -> None:
    """Handoff risk area 2: a browser whose session predates device keys. `login_as` mints
    a `DeviceSession` with `device_key_hash IS NULL` and no device cookie, exactly what a
    Phase-2 (pre-Phase-3) browser looks like today. Such a row can never be found by
    `_adoptable_session`, which matches on a real key hash, so `adopt_or_create_session`
    always mints a fresh row for it — and the claim route's `existing.session.id !=
    _session.id` guard must then fire and revoke the old NULL-key row as
    `claim_replaced`, leaving the new row carrying a real device key."""
    make_person(app_db, name="Sam", steward=True)
    person = make_person(app_db, name="P")
    make_journal(app_db, person)
    login_as(client, app_db, person)
    app_db.expire_all()
    old_device = (
        app_db.execute(select(DeviceSession).where(DeviceSession.person_id == person.id))
        .scalars()
        .one()
    )
    assert old_device.device_key_hash is None

    _, raw = make_link(app_db, person)
    response = _claim(client, raw)

    assert response.status_code == 200
    assert response.json()["returning"] is True
    app_db.expire_all()
    sessions = (
        app_db.execute(select(DeviceSession).where(DeviceSession.person_id == person.id))
        .scalars()
        .all()
    )
    assert len(sessions) == 2
    old = next(s for s in sessions if s.id == old_device.id)
    assert old.revoked_at is not None
    assert old.revoked_reason is RevokeReason.claim_replaced
    new = next(s for s in sessions if s.id != old_device.id)
    assert new.revoked_at is None
    assert new.device_key_hash is not None
    assert client.get(_ME).status_code == 200


def test_claim_replace_does_not_clobber_a_concurrent_steward_revoke(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Handoff risk area: "a claim redeemed on a browser whose row was just adopted", the
    race variant. `claim()` resolves `existing = resolve_current_person(...)` (loading
    `existing.session` into `db`'s identity map) *before* calling `adopt_or_create_session`,
    then — when the browser's old pre-device-key row could not be adopted — revokes that
    stale-in-Python `existing.session` object directly:
    `revoke_session(db, existing.session, reason=RevokeReason.claim_replaced)`.

    `evertold.db` builds its sessionmaker with `expire_on_commit=False`, so nothing
    refreshes `existing.session` between that early read and the final revoke — unlike
    `adopt_or_create_session`'s own rotation, which was hardened into a conditional
    `UPDATE ... WHERE <still adoptable>` specifically to survive this shape of race
    (`test_a_concurrent_steward_revoke_is_not_clobbered_by_a_racing_login`). This claim-route
    revoke is still a plain read-then-write (`revoke_session` gates on the in-memory
    `revoked_at is None`, then blindly assigns and commits) — so a Steward revoke that lands
    in the gap is not merely lost, it is overwritten: `revoked_reason` flips from `steward`
    back to `claim_replaced`, erasing the audit trail of what actually happened.

    Reproduced deterministically the same way the login race was: the concurrent revoke is
    injected as a side effect of `adopt_or_create_session` itself, in a genuinely separate
    `db.session_scope()`, landing exactly in the window between `resolve_current_person`'s
    read and the claim route's final `revoke_session` call."""
    make_person(app_db, name="Sam", steward=True)
    person = make_person(app_db, name="P")
    make_journal(app_db, person)
    login_as(client, app_db, person)
    app_db.expire_all()
    old_device_id = (
        app_db.execute(select(DeviceSession).where(DeviceSession.person_id == person.id))
        .scalars()
        .one()
        .id
    )

    real_adopt_or_create_session = auth_module.adopt_or_create_session

    def _adopt_then_race_a_steward_revoke(session: Session, *args: object, **kwargs: object):
        result = real_adopt_or_create_session(session, *args, **kwargs)
        with db.session_scope() as other_session:
            row = other_session.get(DeviceSession, old_device_id)
            assert row is not None
            row.revoked_at = utcnow()
            row.revoked_reason = RevokeReason.steward
            other_session.commit()
        return result

    monkeypatch.setattr(auth_module, "adopt_or_create_session", _adopt_then_race_a_steward_revoke)

    _, raw = make_link(app_db, person)
    response = _claim(client, raw)

    assert response.status_code == 200
    app_db.expire_all()
    old_device = app_db.get(DeviceSession, old_device_id)
    assert old_device.revoked_at is not None
    # The Steward's revoke must survive: it must NOT be overwritten to "claim_replaced" by
    # the claim route's own after-the-fact cleanup of the (already dead) old row.
    assert old_device.revoked_reason is RevokeReason.steward
