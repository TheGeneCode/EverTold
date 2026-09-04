"""The Steward-only `/api/admin/*` surface.

Every route here is a privilege boundary, so the access tests matter as much as the
happy paths.
"""

from factories import (
    STEWARD_PASSWORD,
    login_as,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    share_entry,
    steward_client,
)
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold.auth.tokens import hash_token
from evertold.models import (
    Audience,
    AudienceMember,
    DeviceSession,
    EntryShare,
    Grant,
    GrantRole,
    Journal,
    Person,
    RevokeReason,
)
from evertold.models.base import new_id, utcnow


def _second_device(app_db: Session, *, person_id: str, revoked: bool = False) -> str:
    """A second `DeviceSession` for `person_id`, built directly rather than through a real
    login, so tests that need two devices don't disturb the test client's own session cookie."""
    device = DeviceSession(
        person_id=person_id,
        token_hash=hash_token(f"tok-{new_id()}"),
        label="Old laptop",
        last_seen_at=utcnow(),
        revoked_at=utcnow() if revoked else None,
    )
    app_db.add(device)
    app_db.commit()
    return device.id


_PEOPLE = "/api/admin/people"
_JOURNALER = "/api/admin/people/journaler"
_VIEWER = "/api/admin/people/viewer"


def _create_grandma(client: TestClient, name: str = "Grandma"):  # noqa: ANN202
    response = client.post(_JOURNALER, json={"display_name": name})
    assert response.status_code == 201
    return response.json()


# --- people ---------------------------------------------------------------------------


def test_create_journaler_creates_journal_and_default_audience(
    client: TestClient, app_db: Session
) -> None:
    steward_client(client)

    body = _create_grandma(client)

    person = app_db.get(Person, body["person"]["id"])
    assert person is not None
    journal = app_db.execute(
        select(Journal).where(Journal.journaler_person_id == person.id)
    ).scalar_one()
    audience = app_db.execute(
        select(Audience).where(Audience.journal_id == journal.id)
    ).scalar_one()
    assert audience.name == "Family"
    assert journal.default_audience_id == audience.id
    assert body["link"]["url"].endswith(body["link"]["url"].split("#")[-1])
    assert "/join#" in body["link"]["url"]
    assert body["person"]["role"] == "journaler"


def test_create_viewer_grants_and_adds_to_audiences(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_grandma(client)
    journal_id = grandma["person"]["journal_id"]
    audiences = client.get(f"/api/admin/journals/{journal_id}/audiences").json()

    response = client.post(
        _VIEWER,
        json={
            "display_name": "Uncle Ray",
            "journal_id": journal_id,
            "audience_ids": [audiences[0]["id"]],
        },
    )

    assert response.status_code == 201
    viewer_id = response.json()["person"]["id"]
    grant = app_db.get(Grant, {"journal_id": journal_id, "person_id": viewer_id})
    assert grant is not None and grant.role is GrantRole.viewer
    assert (
        app_db.get(AudienceMember, {"audience_id": audiences[0]["id"], "person_id": viewer_id})
        is not None
    )
    assert "/join#" in response.json()["link"]["url"]


def test_create_viewer_rejects_a_foreign_audience(client: TestClient, app_db: Session) -> None:
    """The cross-journal leak the schema cannot catch."""
    steward_client(client)
    grandma = _create_grandma(client)
    other = _create_grandma(client, name="Grandpa")
    other_audience = client.get(
        f"/api/admin/journals/{other['person']['journal_id']}/audiences"
    ).json()[0]
    before = app_db.execute(select(Person)).scalars().all()

    response = client.post(
        _VIEWER,
        json={
            "display_name": "Sneaky",
            "journal_id": grandma["person"]["journal_id"],
            "audience_ids": [other_audience["id"]],
        },
    )

    assert response.status_code == 400
    app_db.expire_all()
    assert len(app_db.execute(select(Person)).scalars().all()) == len(before)


def test_people_listing_reports_roles_and_counts(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    _create_grandma(client)

    people = client.get(_PEOPLE).json()

    roles = {person["display_name"]: person["role"] for person in people}
    assert roles == {"Sam": "steward", "Grandma": "journaler"}
    grandma = next(person for person in people if person["display_name"] == "Grandma")
    assert grandma["latest_link_state"] == "active"
    assert grandma["device_count"] == 0


def test_admin_person_out_carries_asked(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    _create_grandma(client)

    people = client.get(_PEOPLE).json()

    grandma = next(person for person in people if person["display_name"] == "Grandma")
    assert grandma["asked"] is True


def test_admin_contact_patch_sets_asked(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma_id = _create_grandma(client)["person"]["id"]

    response = client.patch(f"{_PEOPLE}/{grandma_id}/contact", json={"asked": False})

    assert response.status_code == 200
    body = response.json()
    assert body["asked"] is False
    assert body["nudge"] is True
    app_db.expire_all()
    person = app_db.get(Person, grandma_id)
    assert person.notify_asked is False
    assert person.notify_nudges is True


# --- links ----------------------------------------------------------------------------


def test_links_listing_never_returns_a_token_or_url(client: TestClient, app_db: Session) -> None:
    """A raw token exists exactly once, at issue time."""
    steward_client(client)
    grandma = _create_grandma(client)
    raw_token = grandma["link"]["url"].split("#")[-1]

    response = client.get(f"{_PEOPLE}/{grandma['person']['id']}/links")

    assert response.status_code == 200
    assert raw_token not in response.text
    assert "/join#" not in response.text
    assert response.json()[0]["state"] == "active"


def test_reissue_kills_the_previous_link(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_grandma(client)
    first_token = grandma["link"]["url"].split("#")[-1]

    reissued = client.post(f"{_PEOPLE}/{grandma['person']['id']}/links", json={"purpose": "claim"})

    assert reissued.status_code == 201
    second_token = reissued.json()["url"].split("#")[-1]
    assert second_token != first_token

    fresh = TestClient(client.app, base_url="https://testserver")
    assert fresh.post("/api/auth/claim", json={"token": first_token}).status_code == 400
    assert fresh.post("/api/auth/claim", json={"token": second_token}).status_code == 200


def test_reissue_of_an_invite_keeps_the_grant_payload(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_grandma(client)
    journal_id = grandma["person"]["journal_id"]
    audience = client.get(f"/api/admin/journals/{journal_id}/audiences").json()[0]
    viewer = client.post(
        _VIEWER,
        json={
            "display_name": "Uncle Ray",
            "journal_id": journal_id,
            "audience_ids": [audience["id"]],
        },
    ).json()

    reissued = client.post(f"{_PEOPLE}/{viewer['person']['id']}/links", json={"purpose": "invite"})

    assert reissued.status_code == 201
    fresh = TestClient(client.app, base_url="https://testserver")
    claimed = fresh.post("/api/auth/claim", json={"token": reissued.json()["url"].split("#")[-1]})
    assert claimed.status_code == 200
    assert claimed.json()["role"] == "viewer"
    assert claimed.json()["journaler_name"] == "Grandma"


def test_qr_endpoint_returns_svg_encoding_the_url(client: TestClient) -> None:
    steward_client(client)

    response = client.post(
        "/api/admin/links/qr", json={"url": "https://example.com/join#some-token"}
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert response.headers["cache-control"] == "no-store"
    assert response.text.lstrip().startswith(("<?xml", "<svg"))


# --- devices --------------------------------------------------------------------------


def test_revoke_device_kills_the_session_immediately(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_grandma(client)
    grandma_client = TestClient(client.app, base_url="https://testserver")
    grandma_client.post("/api/auth/claim", json={"token": grandma["link"]["url"].split("#")[-1]})
    assert grandma_client.get("/api/auth/me").status_code == 200

    devices = client.get(f"{_PEOPLE}/{grandma['person']['id']}/devices").json()
    revoked = client.delete(f"/api/admin/devices/{devices[0]['id']}")

    assert revoked.status_code == 200
    assert revoked.json()["is_current"] is False
    assert grandma_client.get("/api/auth/me").status_code == 401


def test_revoke_device_records_steward_reason(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_grandma(client)
    grandma_client = TestClient(client.app, base_url="https://testserver")
    grandma_client.post("/api/auth/claim", json={"token": grandma["link"]["url"].split("#")[-1]})
    device_id = client.get(f"{_PEOPLE}/{grandma['person']['id']}/devices").json()[0]["id"]

    response = client.delete(f"/api/admin/devices/{device_id}")

    assert response.status_code == 200
    app_db.expire_all()
    assert app_db.get(DeviceSession, device_id).revoked_reason is RevokeReason.steward


def test_revoke_device_is_idempotent(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_grandma(client)
    grandma_client = TestClient(client.app, base_url="https://testserver")
    grandma_client.post("/api/auth/claim", json={"token": grandma["link"]["url"].split("#")[-1]})
    device_id = client.get(f"{_PEOPLE}/{grandma['person']['id']}/devices").json()[0]["id"]

    first = client.delete(f"/api/admin/devices/{device_id}")
    second = client.delete(f"/api/admin/devices/{device_id}")

    assert first.status_code == second.status_code == 200
    assert first.json()["revoked_at"] == second.json()["revoked_at"]


def test_revoking_your_own_device_is_flagged_current(client: TestClient) -> None:
    """The Steward may legitimately kill a lost laptop, so it happens — but is flagged."""
    steward = steward_client(client)
    device_id = client.get(f"{_PEOPLE}/{steward['id']}/devices").json()[0]["id"]

    response = client.delete(f"/api/admin/devices/{device_id}")

    assert response.status_code == 200
    assert response.json()["is_current"] is True
    assert client.get("/api/auth/me").status_code == 401


def test_revoked_device_is_not_reused_on_next_login(client: TestClient, app_db: Session) -> None:
    """A device the Steward explicitly revoked from the admin screen must not silently come
    back to life on the next login — `RevokeReason.steward` is excluded from
    `auth/sessions.py::ADOPTABLE_REASONS`."""
    steward = steward_client(client)
    device_id = client.get(f"{_PEOPLE}/{steward['id']}/devices").json()[0]["id"]

    revoke = client.delete(f"/api/admin/devices/{device_id}")
    assert revoke.status_code == 200

    login = client.post(
        "/api/auth/login",
        json={"display_name": steward["display_name"], "password": STEWARD_PASSWORD},
    )
    assert login.status_code == 200

    devices = client.get(f"{_PEOPLE}/{steward['id']}/devices").json()
    assert len(devices) == 2
    revoked = next(d for d in devices if d["id"] == device_id)
    assert revoked["revoked_at"] is not None
    app_db.expire_all()
    assert app_db.get(DeviceSession, device_id).revoked_reason is RevokeReason.steward
    live = next(d for d in devices if d["id"] != device_id)
    assert live["revoked_at"] is None


def test_rename_device_updates_the_label(client: TestClient, app_db: Session) -> None:
    """Two devices sharing a UA-derived label (two iPhones) must become distinguishable."""
    steward = steward_client(client)
    device_id = client.get(f"{_PEOPLE}/{steward['id']}/devices").json()[0]["id"]

    response = client.patch(
        f"/api/admin/devices/{device_id}", json={"label": "Grandma's new iPhone"}
    )

    assert response.status_code == 200
    assert response.json()["label"] == "Grandma's new iPhone"
    assert client.get(f"{_PEOPLE}/{steward['id']}/devices").json()[0]["label"] == (
        "Grandma's new iPhone"
    )


def test_rename_device_rejects_a_blank_label(client: TestClient, app_db: Session) -> None:
    steward = steward_client(client)
    device_id = client.get(f"{_PEOPLE}/{steward['id']}/devices").json()[0]["id"]

    response = client.patch(f"/api/admin/devices/{device_id}", json={"label": "  "})

    assert response.status_code == 422


def test_rename_device_for_a_nonexistent_device_is_404(client: TestClient) -> None:
    steward_client(client)

    response = client.patch("/api/admin/devices/nope", json={"label": "Anything"})

    assert response.status_code == 404


def test_rename_device_does_not_touch_a_different_devices_label(
    client: TestClient, app_db: Session
) -> None:
    """Two devices on the same person: renaming one must leave the other exactly alone."""
    steward = steward_client(client)
    first_id = client.get(f"{_PEOPLE}/{steward['id']}/devices").json()[0]["id"]
    second_id = _second_device(app_db, person_id=steward["id"])

    response = client.patch(f"/api/admin/devices/{first_id}", json={"label": "Renamed"})

    assert response.status_code == 200
    labels = {d["id"]: d["label"] for d in client.get(f"{_PEOPLE}/{steward['id']}/devices").json()}
    assert labels[first_id] == "Renamed"
    assert labels[second_id] == "Old laptop"


def test_rename_device_accepts_a_label_at_the_100_char_boundary(
    client: TestClient, app_db: Session
) -> None:
    steward = steward_client(client)
    device_id = client.get(f"{_PEOPLE}/{steward['id']}/devices").json()[0]["id"]
    label = "A" * 100

    response = client.patch(f"/api/admin/devices/{device_id}", json={"label": label})

    assert response.status_code == 200
    assert response.json()["label"] == label


def test_rename_device_rejects_a_label_one_char_over_the_boundary(
    client: TestClient, app_db: Session
) -> None:
    steward = steward_client(client)
    device_id = client.get(f"{_PEOPLE}/{steward['id']}/devices").json()[0]["id"]

    response = client.patch(f"/api/admin/devices/{device_id}", json={"label": "A" * 101})

    assert response.status_code == 422


def test_rename_device_to_its_current_label_succeeds_unchanged(
    client: TestClient, app_db: Session
) -> None:
    """Idempotency: saving the label a device already has is not an error."""
    steward = steward_client(client)
    device_id = client.get(f"{_PEOPLE}/{steward['id']}/devices").json()[0]["id"]
    current_label = client.get(f"{_PEOPLE}/{steward['id']}/devices").json()[0]["label"]

    response = client.patch(f"/api/admin/devices/{device_id}", json={"label": current_label})

    assert response.status_code == 200
    assert response.json()["label"] == current_label


def test_rename_device_is_allowed_on_an_already_revoked_device(
    client: TestClient, app_db: Session
) -> None:
    """Not necessarily wrong (a Steward may want to label a lost device for the history list
    even after revoking it) but nothing here or in the service blocks it — pinned as the
    current, permissive behaviour rather than left unverified. Worth a follow-up decision."""
    steward = steward_client(client)
    device_id = _second_device(app_db, person_id=steward["id"], revoked=True)

    response = client.patch(f"/api/admin/devices/{device_id}", json={"label": "Old laptop, gone"})

    assert response.status_code == 200
    assert response.json()["label"] == "Old laptop, gone"
    assert response.json()["revoked_at"] is not None


def test_device_count_ignores_a_revoked_device(client: TestClient, app_db: Session) -> None:
    """`device_count` used to be `len(list_devices(...))`, which counts revoked rows too —
    `BACKLOG.md` item 8: a Steward reading "2 devices" for a person holding one working phone."""
    steward_client(client)
    grandma = _create_grandma(client)
    person_id = grandma["person"]["id"]
    grandma_client = TestClient(client.app, base_url="https://testserver")
    grandma_client.post("/api/auth/claim", json={"token": grandma["link"]["url"].split("#")[-1]})
    _second_device(app_db, person_id=person_id, revoked=True)

    people = client.get(_PEOPLE).json()

    listed = next(person for person in people if person["id"] == person_id)
    assert listed["device_count"] == 1


def test_device_count_matches_removal_impact(client: TestClient, app_db: Session) -> None:
    """The people list and the removal-impact screen must never disagree about how many
    devices a person can use — they share `live_device_count` for exactly this reason."""
    steward_client(client)
    grandma = _create_grandma(client)
    person_id = grandma["person"]["id"]
    grandma_client = TestClient(client.app, base_url="https://testserver")
    grandma_client.post("/api/auth/claim", json={"token": grandma["link"]["url"].split("#")[-1]})
    _second_device(app_db, person_id=person_id, revoked=True)

    people = client.get(_PEOPLE).json()
    listed = next(person for person in people if person["id"] == person_id)
    impact = client.get(f"{_PEOPLE}/{person_id}/removal-impact").json()

    assert listed["device_count"] == impact["device_count"]


def test_device_count_is_zero_for_a_person_who_has_never_claimed_a_link(
    client: TestClient,
) -> None:
    """No `DeviceSession` row exists at all yet — the `COUNT` boundary at zero, distinct from
    the all-revoked case below where rows exist but none is live."""
    steward_client(client)
    grandma = _create_grandma(client)
    person_id = grandma["person"]["id"]

    people = client.get(_PEOPLE).json()
    listed = next(person for person in people if person["id"] == person_id)
    impact = client.get(f"{_PEOPLE}/{person_id}/removal-impact").json()

    assert listed["device_count"] == 0
    assert impact["device_count"] == 0


def test_device_count_counts_every_live_device(client: TestClient, app_db: Session) -> None:
    """More than one live device (a phone and a laptop, say) must both count — pins `COUNT`,
    not merely `EXISTS`, at the boundary just above 1."""
    steward_client(client)
    grandma = _create_grandma(client)
    person_id = grandma["person"]["id"]
    grandma_client = TestClient(client.app, base_url="https://testserver")
    grandma_client.post("/api/auth/claim", json={"token": grandma["link"]["url"].split("#")[-1]})
    _second_device(app_db, person_id=person_id, revoked=False)

    people = client.get(_PEOPLE).json()
    listed = next(person for person in people if person["id"] == person_id)

    assert listed["device_count"] == 2


def test_device_count_is_zero_when_every_device_is_revoked(
    client: TestClient, app_db: Session
) -> None:
    """Every device gone — not just one revoked among several live, which the tests above
    already cover — must read as 0, the same as never having claimed at all."""
    steward_client(client)
    grandma = _create_grandma(client)
    person_id = grandma["person"]["id"]
    grandma_client = TestClient(client.app, base_url="https://testserver")
    grandma_client.post("/api/auth/claim", json={"token": grandma["link"]["url"].split("#")[-1]})
    primary_device_id = client.get(f"{_PEOPLE}/{person_id}/devices").json()[0]["id"]
    revoke_response = client.delete(f"/api/admin/devices/{primary_device_id}")
    _second_device(app_db, person_id=person_id, revoked=True)

    people = client.get(_PEOPLE).json()
    listed = next(person for person in people if person["id"] == person_id)
    impact = client.get(f"{_PEOPLE}/{person_id}/removal-impact").json()

    assert revoke_response.status_code == 200
    assert listed["device_count"] == 0
    assert impact["device_count"] == 0


# --- audiences ------------------------------------------------------------------------


def test_audience_create_rename_and_membership(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_grandma(client)
    journal_id = grandma["person"]["journal_id"]
    viewer = client.post(
        _VIEWER, json={"display_name": "Uncle Ray", "journal_id": journal_id}
    ).json()

    created = client.post(f"/api/admin/journals/{journal_id}/audiences", json={"name": "Grandkids"})
    assert created.status_code == 201

    patched = client.patch(
        f"/api/admin/audiences/{created.json()['id']}",
        json={"name": "The grandkids", "member_ids": [viewer["person"]["id"]]},
    )

    assert patched.status_code == 200
    assert patched.json()["name"] == "The grandkids"
    assert patched.json()["member_ids"] == [viewer["person"]["id"]]
    assert patched.json()["is_default"] is False


def test_audience_membership_rejects_someone_without_a_grant(
    client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    grandma = _create_grandma(client)
    stranger = make_person(app_db, name="Stranger")
    audience_id = client.get(
        f"/api/admin/journals/{grandma['person']['journal_id']}/audiences"
    ).json()[0]["id"]

    response = client.patch(
        f"/api/admin/audiences/{audience_id}", json={"member_ids": [stranger.id]}
    )

    assert response.status_code == 400


def test_set_default_audience_rejects_a_foreign_audience(
    client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    grandma = _create_grandma(client)
    other = _create_grandma(client, name="Grandpa")
    foreign = client.get(f"/api/admin/journals/{other['person']['journal_id']}/audiences").json()[0]
    journal_id = grandma["person"]["journal_id"]
    before = app_db.get(Journal, journal_id).default_audience_id

    response = client.put(
        f"/api/admin/journals/{journal_id}/default-audience",
        json={"audience_id": foreign["id"]},
    )

    assert response.status_code == 400
    app_db.expire_all()
    assert app_db.get(Journal, journal_id).default_audience_id == before


def test_delete_audience_removes_it_and_its_shares(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_grandma(client)
    journal_id = grandma["person"]["journal_id"]
    journal = app_db.get(Journal, journal_id)
    audience = client.post(
        f"/api/admin/journals/{journal_id}/audiences", json={"name": "Grandkids"}
    ).json()
    entry = make_entry(app_db, journal)
    app_db.expire_all()
    share = share_entry(app_db, entry, audience=app_db.get(Audience, audience["id"]))

    share_id = share.id
    response = client.delete(f"/api/admin/audiences/{audience['id']}")

    assert response.status_code == 204
    app_db.expire_all()
    assert app_db.get(Audience, audience["id"]) is None
    remaining = app_db.execute(
        select(EntryShare).where(EntryShare.id == share_id)
    ).scalar_one_or_none()
    assert remaining is None


def test_delete_audience_removes_its_membership_rows(client: TestClient, app_db: Session) -> None:
    """The sibling test above only pins `EntryShare` cleanup — this pins the other FK
    `delete_audience` manually clears first: an audience that still has `AudienceMember`
    rows (but is not the journal's default) must lose those rows too, not just the
    `Audience` row itself."""
    steward_client(client)
    grandma = _create_grandma(client)
    journal_id = grandma["person"]["journal_id"]
    audience = client.post(
        f"/api/admin/journals/{journal_id}/audiences", json={"name": "Grandkids"}
    ).json()
    viewer = client.post(
        _VIEWER, json={"display_name": "Uncle Ray", "journal_id": journal_id}
    ).json()
    client.patch(
        f"/api/admin/audiences/{audience['id']}",
        json={"member_ids": [viewer["person"]["id"]]},
    )
    app_db.expire_all()
    member_key = {"audience_id": audience["id"], "person_id": viewer["person"]["id"]}
    assert app_db.get(AudienceMember, member_key) is not None

    response = client.delete(f"/api/admin/audiences/{audience['id']}")

    assert response.status_code == 204
    app_db.expire_all()
    assert app_db.get(Audience, audience["id"]) is None
    assert app_db.get(AudienceMember, member_key) is None
    assert (
        app_db.execute(select(AudienceMember).where(AudienceMember.audience_id == audience["id"]))
        .scalars()
        .all()
        == []
    )


def test_delete_audience_reports_its_shared_entry_count(
    client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    grandma = _create_grandma(client)
    journal_id = grandma["person"]["journal_id"]
    journal = app_db.get(Journal, journal_id)
    audience = client.post(
        f"/api/admin/journals/{journal_id}/audiences", json={"name": "Grandkids"}
    ).json()
    entry = make_entry(app_db, journal)
    app_db.expire_all()
    share_entry(app_db, entry, audience=app_db.get(Audience, audience["id"]))

    fetched = client.get(f"/api/admin/journals/{journal_id}/audiences").json()
    grandkids = next(a for a in fetched if a["id"] == audience["id"])

    assert grandkids["shared_entry_count"] == 1


def test_delete_audience_refuses_the_journals_default(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_grandma(client)
    journal_id = grandma["person"]["journal_id"]
    default_id = app_db.get(Journal, journal_id).default_audience_id

    response = client.delete(f"/api/admin/audiences/{default_id}")

    assert response.status_code == 409
    app_db.expire_all()
    assert app_db.get(Audience, default_id) is not None


def test_delete_unknown_audience_is_404(client: TestClient) -> None:
    steward_client(client)

    assert client.delete("/api/admin/audiences/nope").status_code == 404


def test_set_default_audience_accepts_its_own(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_grandma(client)
    journal_id = grandma["person"]["journal_id"]
    created = client.post(
        f"/api/admin/journals/{journal_id}/audiences", json={"name": "Grandkids"}
    ).json()

    response = client.put(
        f"/api/admin/journals/{journal_id}/default-audience",
        json={"audience_id": created["id"]},
    )

    assert response.status_code == 200
    assert response.json()["default_audience_id"] == created["id"]


# --- access control -------------------------------------------------------------------


_GUARDED_CALLS = [
    ("get", _PEOPLE, None),
    ("post", _JOURNALER, {"display_name": "Nope"}),
    ("post", _VIEWER, {"display_name": "Nope", "journal_id": "x"}),
    ("get", f"{_PEOPLE}/x/links", None),
    ("post", f"{_PEOPLE}/x/links", {"purpose": "claim"}),
    ("get", f"{_PEOPLE}/x/devices", None),
    ("delete", "/api/admin/devices/x", None),
    ("patch", "/api/admin/devices/x", {"label": "n"}),
    ("get", "/api/admin/journals/x/audiences", None),
    ("post", "/api/admin/journals/x/audiences", {"name": "n"}),
    ("patch", "/api/admin/audiences/x", {"name": "n"}),
    ("delete", "/api/admin/audiences/x", None),
    ("put", "/api/admin/journals/x/default-audience", {"audience_id": None}),
    ("post", "/api/admin/links/qr", {"url": "https://example.com"}),
    ("post", f"{_PEOPLE}/x/links/send", {"purpose": "claim"}),
    ("get", "/api/admin/email/jobs", None),
    ("post", "/api/admin/email/jobs/x/retry", None),
    ("get", "/api/admin/email/status", None),
    ("patch", f"{_PEOPLE}/x/contact", {"nudge": False}),
    ("get", "/api/admin/journals/x", None),
    ("get", "/api/admin/journals/x/prompts", None),
    ("post", "/api/admin/journals/x/prompts", {"text": "A question?"}),
    ("patch", "/api/admin/prompts/x", {"position": 0}),
    ("post", "/api/admin/prompts/x/retire", None),
    ("get", f"{_PEOPLE}/x/removal-impact", None),
    ("delete", f"{_PEOPLE}/x", None),
    ("post", f"{_PEOPLE}/x/restore", None),
]


def test_admin_routes_reject_a_journaler(client: TestClient, app_db: Session) -> None:
    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma)
    login_as(client, app_db, grandma)

    for method, path, body in _GUARDED_CALLS:
        response = getattr(client, method)(path, **({"json": body} if body else {}))
        assert response.status_code == 403, f"{method} {path} was not refused"


def test_admin_routes_reject_an_anonymous_caller(client: TestClient) -> None:
    for method, path, body in _GUARDED_CALLS:
        response = getattr(client, method)(path, **({"json": body} if body else {}))
        assert response.status_code == 401, f"{method} {path} was not refused"
        assert response.json()["detail"] == "Not signed in"


def test_unknown_person_is_a_404(client: TestClient) -> None:
    steward_client(client)

    assert client.get(f"{_PEOPLE}/nope/links").status_code == 404
    assert client.get(f"{_PEOPLE}/nope/devices").status_code == 404


def test_admin_routes_reject_a_viewer(client: TestClient, app_db: Session) -> None:
    """A genuine Viewer (a grant, not a journal) must be refused exactly like a
    Journaler — `get_current_steward` gates on `is_steward`, not on any notion of
    "owns something", so this pins that a Viewer can't slip through some other check."""
    journaler = make_person(app_db, name="Grandma")
    journal = make_journal(app_db, journaler)
    viewer = make_person(app_db, name="Uncle Ray")
    make_grant(app_db, journal, viewer, role=GrantRole.viewer)
    login_as(client, app_db, viewer)

    for method, path, body in _GUARDED_CALLS:
        response = getattr(client, method)(path, **({"json": body} if body else {}))
        assert response.status_code == 403, f"{method} {path} was not refused"


def test_reissue_link_for_a_nonexistent_person_is_404(client: TestClient) -> None:
    steward_client(client)

    response = client.post(f"{_PEOPLE}/nope/links", json={"purpose": "claim"})

    assert response.status_code == 404


def test_reissue_link_targeting_the_stewards_own_person_id_is_not_refused(
    client: TestClient,
) -> None:
    """`reissue_link` has no guard against `person_id == current.person.id` — a Steward
    can mint a link for themselves. `/admin/people/[id]/+page.svelte`'s `makeLink()`
    reaches exactly this: the people list includes the Steward's own row (`list_people`
    applies no filter), the row links to `/admin/people/[id]` like any other, and
    `person?.role === 'viewer' ? 'invite' : 'claim'` picks "claim" for a Steward (whose
    `role` is "steward", never "viewer") — the identical purpose the admin UI already
    uses for a Journaler's own re-link. So a Steward re-linking their own device via the
    existing "Reissue" button today mints a claim-purpose link naming themselves, then
    claiming it must come back "steward", not "journaler"."""
    steward = steward_client(client)
    steward_id = steward["id"]

    people = client.get(_PEOPLE).json()
    own_row = next(person for person in people if person["id"] == steward_id)
    assert own_row["role"] == "steward"  # not "viewer" — makeLink() would pick "claim"

    response = client.post(f"{_PEOPLE}/{steward_id}/links", json={"purpose": "claim"})
    assert response.status_code == 201

    fresh = TestClient(client.app, base_url="https://testserver")
    claimed = fresh.post("/api/auth/claim", json={"token": response.json()["url"].split("#")[-1]})

    assert claimed.status_code == 200
    assert claimed.json()["role"] == "steward"


def test_revoke_device_for_a_nonexistent_device_is_404(client: TestClient) -> None:
    steward_client(client)

    response = client.delete("/api/admin/devices/nope")

    assert response.status_code == 404


# --- links: reissue payload edge cases -------------------------------------------------


def test_reissue_an_invite_for_someone_with_no_prior_invite_does_not_crash(
    client: TestClient, app_db: Session
) -> None:
    """`reissue_link` carries the previous invite's `grant_payload` forward — but a
    Journaler has only ever held `claim`-purpose links. Reissuing `invite` for them
    finds no prior invite to copy from and must degrade to an empty payload rather
    than raising."""
    steward_client(client)
    grandma = _create_grandma(client)

    response = client.post(f"{_PEOPLE}/{grandma['person']['id']}/links", json={"purpose": "invite"})

    assert response.status_code == 201
    fresh = TestClient(client.app, base_url="https://testserver")
    claimed = fresh.post("/api/auth/claim", json={"token": response.json()["url"].split("#")[-1]})
    assert claimed.status_code == 200
    # No journal_id in the (empty) grant_payload, so there is nothing to name.
    assert claimed.json()["journal_title"] == "your journal"


def test_reissuing_an_invite_twice_keeps_carrying_the_grant_payload_forward(
    client: TestClient, app_db: Session
) -> None:
    """Each reissue must look at the *previous* invite's payload, not just the very
    first one — a second reissue must not regress to an empty payload."""
    steward_client(client)
    grandma = _create_grandma(client)
    journal_id = grandma["person"]["journal_id"]
    audience = client.get(f"/api/admin/journals/{journal_id}/audiences").json()[0]
    viewer = client.post(
        _VIEWER,
        json={
            "display_name": "Uncle Ray",
            "journal_id": journal_id,
            "audience_ids": [audience["id"]],
        },
    ).json()

    first_reissue = client.post(
        f"{_PEOPLE}/{viewer['person']['id']}/links", json={"purpose": "invite"}
    )
    second_reissue = client.post(
        f"{_PEOPLE}/{viewer['person']['id']}/links", json={"purpose": "invite"}
    )

    assert first_reissue.status_code == second_reissue.status_code == 201
    fresh = TestClient(client.app, base_url="https://testserver")
    claimed = fresh.post(
        "/api/auth/claim", json={"token": second_reissue.json()["url"].split("#")[-1]}
    )
    assert claimed.status_code == 200
    assert claimed.json()["role"] == "viewer"
    assert claimed.json()["journaler_name"] == "Grandma"


# --- audiences: journal-existence and membership edge cases ---------------------------


def test_create_audience_on_a_nonexistent_journal_is_404(client: TestClient) -> None:
    steward_client(client)

    response = client.post("/api/admin/journals/nope/audiences", json={"name": "Grandkids"})

    assert response.status_code == 404


def test_list_audiences_on_a_nonexistent_journal_is_404(client: TestClient) -> None:
    steward_client(client)

    response = client.get("/api/admin/journals/nope/audiences")

    assert response.status_code == 404


def test_set_default_audience_on_a_nonexistent_journal_is_404(client: TestClient) -> None:
    steward_client(client)

    response = client.put("/api/admin/journals/nope/default-audience", json={"audience_id": None})

    assert response.status_code == 404


def test_set_default_audience_can_clear_an_existing_default(
    client: TestClient, app_db: Session
) -> None:
    """`audience_id: null` is a real, if discouraged, state — clearing must work, not
    just rejecting a foreign id."""
    steward_client(client)
    grandma = _create_grandma(client)
    journal_id = grandma["person"]["journal_id"]
    before = app_db.get(Journal, journal_id).default_audience_id
    assert before is not None

    response = client.put(
        f"/api/admin/journals/{journal_id}/default-audience", json={"audience_id": None}
    )

    assert response.status_code == 200
    assert response.json()["default_audience_id"] is None


def test_create_viewer_rejects_a_nonexistent_journal(client: TestClient) -> None:
    """Unknown journal is a 404, distinct from the 400 a real-but-foreign audience
    gets — the two failure modes must not collapse into one status code."""
    steward_client(client)

    response = client.post(
        _VIEWER, json={"display_name": "Uncle Ray", "journal_id": "nope", "audience_ids": []}
    )

    assert response.status_code == 404


def test_create_viewer_tolerates_duplicate_audience_ids(
    client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    grandma = _create_grandma(client)
    journal_id = grandma["person"]["journal_id"]
    audience_id = client.get(f"/api/admin/journals/{journal_id}/audiences").json()[0]["id"]

    response = client.post(
        _VIEWER,
        json={
            "display_name": "Uncle Ray",
            "journal_id": journal_id,
            "audience_ids": [audience_id, audience_id],
        },
    )

    assert response.status_code == 201
    member_ids = (
        app_db.execute(
            select(AudienceMember.person_id).where(AudienceMember.audience_id == audience_id)
        )
        .scalars()
        .all()
    )
    assert member_ids.count(response.json()["person"]["id"]) == 1


def test_create_viewer_rejects_a_mix_of_valid_and_foreign_audiences(
    client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    grandma = _create_grandma(client)
    other = _create_grandma(client, name="Grandpa")
    own_audience_id = client.get(
        f"/api/admin/journals/{grandma['person']['journal_id']}/audiences"
    ).json()[0]["id"]
    foreign_audience_id = client.get(
        f"/api/admin/journals/{other['person']['journal_id']}/audiences"
    ).json()[0]["id"]
    before = app_db.execute(select(Person)).scalars().all()

    response = client.post(
        _VIEWER,
        json={
            "display_name": "Sneaky",
            "journal_id": grandma["person"]["journal_id"],
            "audience_ids": [own_audience_id, foreign_audience_id],
        },
    )

    assert response.status_code == 400
    app_db.expire_all()
    assert len(app_db.execute(select(Person)).scalars().all()) == len(before)


def test_set_audience_members_can_remove_everyone(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_grandma(client)
    journal_id = grandma["person"]["journal_id"]
    audience_id = client.get(f"/api/admin/journals/{journal_id}/audiences").json()[0]["id"]
    viewer = client.post(
        _VIEWER, json={"display_name": "Uncle Ray", "journal_id": journal_id}
    ).json()
    client.patch(
        f"/api/admin/audiences/{audience_id}",
        json={"member_ids": [viewer["person"]["id"]]},
    )

    response = client.patch(f"/api/admin/audiences/{audience_id}", json={"member_ids": []})

    assert response.status_code == 200
    assert response.json()["member_ids"] == []
    app_db.expire_all()
    assert (
        app_db.execute(select(AudienceMember).where(AudienceMember.audience_id == audience_id))
        .scalars()
        .all()
        == []
    )


def test_set_audience_members_accepts_the_journaler_themselves(
    client: TestClient, app_db: Session
) -> None:
    """The journal owner holds no `Grant` row (they don't need one to see their own
    journal), so `_require_grants_on`'s ungranted check has an explicit carve-out for
    them. This pins that the carve-out actually works end to end."""
    steward_client(client)
    grandma = _create_grandma(client)
    journal_id = grandma["person"]["journal_id"]
    grandma_id = grandma["person"]["id"]
    audience_id = client.get(f"/api/admin/journals/{journal_id}/audiences").json()[0]["id"]

    response = client.patch(
        f"/api/admin/audiences/{audience_id}", json={"member_ids": [grandma_id]}
    )

    assert response.status_code == 200
    assert response.json()["member_ids"] == [grandma_id]


def test_patch_audience_does_not_commit_the_rename_when_membership_is_rejected(
    client: TestClient, app_db: Session
) -> None:
    """A PATCH that renames *and* sets an invalid member list must fail atomically —
    the caller sees 400 for the whole request, so the name must not have moved either.
    QA found the original handler ran rename-then-members, each independently
    committing, so a rejected membership change still left the rename applied."""
    steward_client(client)
    grandma = _create_grandma(client)
    journal_id = grandma["person"]["journal_id"]
    audience_id = client.get(f"/api/admin/journals/{journal_id}/audiences").json()[0]["id"]
    stranger = make_person(app_db, name="Stranger")

    response = client.patch(
        f"/api/admin/audiences/{audience_id}",
        json={"name": "Renamed", "member_ids": [stranger.id]},
    )

    assert response.status_code == 400
    app_db.expire_all()
    assert app_db.get(Audience, audience_id).name == "Family"


# --- QR endpoint boundaries -------------------------------------------------------------


def test_qr_endpoint_rejects_an_empty_url(client: TestClient) -> None:
    steward_client(client)

    response = client.post("/api/admin/links/qr", json={"url": ""})

    assert response.status_code == 422


def test_qr_endpoint_rejects_a_url_over_the_length_cap(client: TestClient) -> None:
    steward_client(client)

    response = client.post("/api/admin/links/qr", json={"url": "a" * 2049})

    assert response.status_code == 422


def test_qr_endpoint_handles_a_unicode_url_within_the_length_cap_kindly(
    client: TestClient,
) -> None:
    """`QrIn.url` bounds *character* count at 2048, but a QR code's real limit is
    *bytes*. A string of multi-byte unicode characters can sail under the character
    cap while its UTF-8 encoding blows the QR code's data capacity — this used to be
    an unhandled 500 from inside `segno`."""
    steward_client(client)

    response = client.post("/api/admin/links/qr", json={"url": "🎉" * 2048})

    assert response.status_code == 422
    assert response.status_code != 500


def test_qr_endpoint_still_renders_a_reasonable_unicode_url(client: TestClient) -> None:
    """The fix must not overcorrect into rejecting every non-ASCII URL — only ones
    that actually exceed QR capacity."""
    steward_client(client)

    response = client.post(
        "/api/admin/links/qr", json={"url": "https://example.com/join#Grandmère-💛"}
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
