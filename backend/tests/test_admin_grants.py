"""Grant/revoke: giving an already-existing person read access to one more journal, and
taking it back. `test_admin_api.py` covers the rest of the people router; this module is
just the three `/people/{id}/grants*` routes."""

from factories import (
    login_as,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    share_entry,
    steward_client,
)
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from evertold.journals.visibility import visible_entry_filter
from evertold.models import (
    AudienceMember,
    Entry,
    EntryShare,
    EntryStatus,
    Grant,
    Journal,
    Person,
    Visibility,
)

_PEOPLE = "/api/admin/people"
_JOURNALER = "/api/admin/people/journaler"


def _create_journaler(client: TestClient, name: str = "Grandma"):  # noqa: ANN202
    response = client.post(_JOURNALER, json={"display_name": name})
    assert response.status_code == 201
    return response.json()


def _grants_url(person_id: str) -> str:
    return f"{_PEOPLE}/{person_id}/grants"


def _setup_viewer_granted_elsewhere(client: TestClient, app_db: Session) -> tuple[str, str, str]:
    """Journaler A + journal A (its 'Family' default audience); Journaler B + journal B;
    Viewer V already granted on B. Returns (journal_a_id, family_audience_id, viewer_id)."""
    a = _create_journaler(client, "Grandma")
    journal_a_id = a["person"]["journal_id"]
    family_audience_id = client.get(f"/api/admin/journals/{journal_a_id}/audiences").json()[0]["id"]

    b = _create_journaler(client, "Grandpa")
    journal_b_id = b["person"]["journal_id"]
    viewer = make_person(app_db, name="V")
    make_grant(app_db, app_db.get(Journal, journal_b_id), viewer)

    return journal_a_id, family_audience_id, viewer.id


# --- grant -------------------------------------------------------------------------------


def test_grant_adds_journal_and_standing_audience(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journal_a_id, family_audience_id, viewer_id = _setup_viewer_granted_elsewhere(client, app_db)

    response = client.post(_grants_url(viewer_id), json={"journal_id": journal_a_id})

    assert response.status_code == 201
    body = response.json()
    assert len(body) == 2
    assert journal_a_id in {g["journal_id"] for g in body}
    assert app_db.get(Grant, {"journal_id": journal_a_id, "person_id": viewer_id}) is not None
    assert (
        app_db.get(AudienceMember, {"audience_id": family_audience_id, "person_id": viewer_id})
        is not None
    )


def test_grant_is_idempotent(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journal_a_id, family_audience_id, viewer_id = _setup_viewer_granted_elsewhere(client, app_db)
    client.post(_grants_url(viewer_id), json={"journal_id": journal_a_id})

    response = client.post(_grants_url(viewer_id), json={"journal_id": journal_a_id})

    assert response.status_code == 201
    assert len(response.json()) == 2
    grants = (
        app_db.execute(
            select(Grant).where(Grant.journal_id == journal_a_id, Grant.person_id == viewer_id)
        )
        .scalars()
        .all()
    )
    assert len(grants) == 1
    members = (
        app_db.execute(
            select(AudienceMember).where(
                AudienceMember.audience_id == family_audience_id,
                AudienceMember.person_id == viewer_id,
            )
        )
        .scalars()
        .all()
    )
    assert len(members) == 1


def test_grant_with_explicit_audiences(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_journaler(client, "Grandma")
    journal_id = grandma["person"]["journal_id"]
    family_id = client.get(f"/api/admin/journals/{journal_id}/audiences").json()[0]["id"]
    close = client.post(f"/api/admin/journals/{journal_id}/audiences", json={"name": "Close"})
    assert close.status_code == 201
    close_id = close.json()["id"]
    viewer = make_person(app_db, name="V")

    response = client.post(
        _grants_url(viewer.id), json={"journal_id": journal_id, "audience_ids": [close_id]}
    )

    assert response.status_code == 201
    assert app_db.get(AudienceMember, {"audience_id": close_id, "person_id": viewer.id}) is not None
    assert app_db.get(AudienceMember, {"audience_id": family_id, "person_id": viewer.id}) is None


def test_grant_rejects_foreign_audience(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    a = _create_journaler(client, "Grandma")
    b = _create_journaler(client, "Grandpa")
    journal_a_id = a["person"]["journal_id"]
    journal_b_id = b["person"]["journal_id"]
    audience_b_id = client.get(f"/api/admin/journals/{journal_b_id}/audiences").json()[0]["id"]
    viewer = make_person(app_db, name="V")

    response = client.post(
        _grants_url(viewer.id), json={"journal_id": journal_a_id, "audience_ids": [audience_b_id]}
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "That group doesn't belong to this journal."
    assert app_db.get(Grant, {"journal_id": journal_a_id, "person_id": viewer.id}) is None


def test_grant_rejects_self(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_journaler(client, "Grandma")
    person_id = grandma["person"]["id"]
    journal_id = grandma["person"]["journal_id"]

    response = client.post(_grants_url(person_id), json={"journal_id": journal_id})

    assert response.status_code == 409
    assert response.json()["detail"] == "They already write this journal."


def test_grant_unknown_person_or_journal(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_journaler(client, "Grandma")
    journal_id = grandma["person"]["journal_id"]
    viewer = make_person(app_db, name="V")

    unknown_person = client.post(_grants_url("nope"), json={"journal_id": journal_id})
    assert unknown_person.status_code == 404
    assert unknown_person.json()["detail"] == "We couldn't find that person."

    unknown_journal = client.post(_grants_url(viewer.id), json={"journal_id": "nope"})
    assert unknown_journal.status_code == 404
    assert unknown_journal.json()["detail"] == "We couldn't find that journal."


def test_grant_on_journal_with_no_audiences(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="J")
    journal = make_journal(app_db, journaler)
    viewer = make_person(app_db, name="V")

    response = client.post(_grants_url(viewer.id), json={"journal_id": journal.id})

    assert response.status_code == 201
    assert app_db.get(Grant, {"journal_id": journal.id, "person_id": viewer.id}) is not None
    assert (
        app_db.execute(
            select(AudienceMember).where(AudienceMember.person_id == viewer.id)
        ).scalar_one_or_none()
        is None
    )


# --- revoke ------------------------------------------------------------------------------


def test_revoke_removes_grant_and_membership(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_journaler(client, "Grandma")
    journal_id = grandma["person"]["journal_id"]
    family_id = client.get(f"/api/admin/journals/{journal_id}/audiences").json()[0]["id"]
    viewer = make_person(app_db, name="V")
    assert client.post(_grants_url(viewer.id), json={"journal_id": journal_id}).status_code == 201

    response = client.delete(f"{_grants_url(viewer.id)}/{journal_id}")

    assert response.status_code == 200
    assert journal_id not in {g["journal_id"] for g in response.json()}
    assert app_db.get(Grant, {"journal_id": journal_id, "person_id": viewer.id}) is None
    assert app_db.get(AudienceMember, {"audience_id": family_id, "person_id": viewer.id}) is None


def test_revoke_keeps_membership_of_other_journals(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    a = _create_journaler(client, "Grandma")
    b = _create_journaler(client, "Grandpa")
    journal_a_id = a["person"]["journal_id"]
    journal_b_id = b["person"]["journal_id"]
    family_b_id = client.get(f"/api/admin/journals/{journal_b_id}/audiences").json()[0]["id"]
    viewer = make_person(app_db, name="V")
    assert client.post(_grants_url(viewer.id), json={"journal_id": journal_a_id}).status_code == 201
    assert client.post(_grants_url(viewer.id), json={"journal_id": journal_b_id}).status_code == 201

    response = client.delete(f"{_grants_url(viewer.id)}/{journal_a_id}")

    assert response.status_code == 200
    assert {g["journal_id"] for g in response.json()} == {journal_b_id}
    assert app_db.get(Grant, {"journal_id": journal_b_id, "person_id": viewer.id}) is not None
    assert (
        app_db.get(AudienceMember, {"audience_id": family_b_id, "person_id": viewer.id}) is not None
    )


def test_revoke_keeps_entry_shares(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_journaler(client, "Grandma")
    journal = app_db.get(Journal, grandma["person"]["journal_id"])
    entry = make_entry(app_db, journal, status=EntryStatus.published, visibility=Visibility.custom)
    viewer = make_person(app_db, name="V")
    share = share_entry(app_db, entry, person=viewer)
    assert client.post(_grants_url(viewer.id), json={"journal_id": journal.id}).status_code == 201

    response = client.delete(f"{_grants_url(viewer.id)}/{journal.id}")

    assert response.status_code == 200
    assert app_db.get(EntryShare, share.id) is not None
    still_visible = app_db.execute(
        select(Entry.id).where(Entry.id == entry.id, visible_entry_filter(viewer.id))
    ).scalar_one_or_none()
    assert still_visible is None


def test_revoke_is_idempotent(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_journaler(client, "Grandma")
    journal_id = grandma["person"]["journal_id"]
    viewer = make_person(app_db, name="V")

    response = client.delete(f"{_grants_url(viewer.id)}/{journal_id}")

    assert response.status_code == 200
    assert response.json() == []


def test_revoke_ends_reads(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_journaler(client, "Grandma")
    journal = app_db.get(Journal, grandma["person"]["journal_id"])
    entry = make_entry(
        app_db, journal, status=EntryStatus.published, visibility=Visibility.standing
    )
    viewer = make_person(app_db, name="V")
    assert client.post(_grants_url(viewer.id), json={"journal_id": journal.id}).status_code == 201

    login_as(client, app_db, viewer)
    assert any(j["id"] == journal.id for j in client.get("/api/journals").json())

    steward = app_db.execute(select(Person).where(Person.is_steward.is_(True))).scalar_one()
    login_as(client, app_db, steward)
    assert client.delete(f"{_grants_url(viewer.id)}/{journal.id}").status_code == 200

    login_as(client, app_db, viewer)
    assert not any(j["id"] == journal.id for j in client.get("/api/journals").json())
    assert client.get(f"/api/entries/{entry.id}").status_code == 404


def test_grants_require_steward(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="J")
    make_journal(app_db, journaler)
    login_as(client, app_db, journaler)

    assert client.get(_grants_url(journaler.id)).status_code == 403
    assert client.post(_grants_url(journaler.id), json={"journal_id": "x"}).status_code == 403
    assert client.delete(f"{_grants_url(journaler.id)}/x").status_code == 403


def test_grant_falls_back_to_first_audience_when_no_default_set(
    client: TestClient, app_db: Session
) -> None:
    """The middle branch of the POST route's fallback chain: a journal that has audiences
    but no `default_audience_id` set falls back to `audiences[0]` rather than granting with
    no audience at all. Neither `test_grant_adds_journal_and_standing_audience` (has a real
    default) nor `test_grant_on_journal_with_no_audiences` (has none) exercises this."""
    steward_client(client)
    journaler = make_person(app_db, name="J")
    journal = make_journal(app_db, journaler)
    assert journal.default_audience_id is None
    audience = make_audience(app_db, journal, [], name="Only", default=False)
    viewer = make_person(app_db, name="V")

    response = client.post(_grants_url(viewer.id), json={"journal_id": journal.id})

    assert response.status_code == 201
    assert (
        app_db.get(AudienceMember, {"audience_id": audience.id, "person_id": viewer.id}) is not None
    )


def test_grant_with_explicit_empty_audience_ids_adds_no_membership(
    client: TestClient, app_db: Session
) -> None:
    """`audience_ids: []` sent explicitly must not be treated the same as an omitted field:
    the route only computes the standing-default fallback when `audience_ids is None`, so an
    explicit empty list should grant the journal with zero audience memberships, same as
    `test_grant_on_journal_with_no_audiences` but for a journal that *does* have audiences."""
    steward_client(client)
    grandma = _create_journaler(client, "Grandma")
    journal_id = grandma["person"]["journal_id"]
    viewer = make_person(app_db, name="V")

    response = client.post(
        _grants_url(viewer.id), json={"journal_id": journal_id, "audience_ids": []}
    )

    assert response.status_code == 201
    assert app_db.get(Grant, {"journal_id": journal_id, "person_id": viewer.id}) is not None
    assert (
        app_db.execute(
            select(AudienceMember).where(AudienceMember.person_id == viewer.id)
        ).scalar_one_or_none()
        is None
    )


def test_grant_repeated_with_different_audiences_is_additive_not_replace(
    client: TestClient, app_db: Session
) -> None:
    """`grant_viewer` only ever adds `AudienceMember` rows, never removes them — so a second
    grant call naming a different audience must leave the first membership intact rather than
    swapping it out. Pins the "top-up, not replace" semantics the service docstring claims."""
    steward_client(client)
    grandma = _create_journaler(client, "Grandma")
    journal_id = grandma["person"]["journal_id"]
    family_id = client.get(f"/api/admin/journals/{journal_id}/audiences").json()[0]["id"]
    close = client.post(f"/api/admin/journals/{journal_id}/audiences", json={"name": "Close"})
    close_id = close.json()["id"]
    viewer = make_person(app_db, name="V")
    assert (
        client.post(
            _grants_url(viewer.id), json={"journal_id": journal_id, "audience_ids": [close_id]}
        ).status_code
        == 201
    )

    response = client.post(
        _grants_url(viewer.id), json={"journal_id": journal_id, "audience_ids": [family_id]}
    )

    assert response.status_code == 201
    assert app_db.get(AudienceMember, {"audience_id": close_id, "person_id": viewer.id}) is not None
    assert (
        app_db.get(AudienceMember, {"audience_id": family_id, "person_id": viewer.id}) is not None
    )


def test_grant_self_with_foreign_audience_reports_audience_error_not_self_grant(
    client: TestClient, app_db: Session
) -> None:
    """`grant_viewer` runs `_require_audiences_of` before its self-grant check, so a
    self-grant attempt that also names a foreign audience must surface the 400 audience
    error, not the 409 self-grant error — an ordering boundary neither guard's own test
    exercises since `test_grant_rejects_self` never passes `audience_ids`."""
    steward_client(client)
    grandma = _create_journaler(client, "Grandma")
    person_id = grandma["person"]["id"]
    journal_id = grandma["person"]["journal_id"]
    other = _create_journaler(client, "Grandpa")
    foreign_audience_id = client.get(
        f"/api/admin/journals/{other['person']['journal_id']}/audiences"
    ).json()[0]["id"]

    response = client.post(
        _grants_url(person_id),
        json={"journal_id": journal_id, "audience_ids": [foreign_audience_id]},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "That group doesn't belong to this journal."


def test_grant_list_unknown_person_is_404(client: TestClient, app_db: Session) -> None:
    steward_client(client)

    assert client.get(_grants_url("nope")).status_code == 404


def test_grant_list_empty_for_person_with_no_grants(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    viewer = make_person(app_db, name="V")

    response = client.get(_grants_url(viewer.id))

    assert response.status_code == 200
    assert response.json() == []


def test_grant_list_skips_dangling_journal_without_500(client: TestClient, app_db: Session) -> None:
    """`_person_grants` deliberately drops (rather than 500s on) a `Grant` whose journal row
    is gone. `Grant.journal_id` is a real FK enforced under `PRAGMA foreign_keys=ON`, so no
    normal write can leave a dangling reference — bypass the constraint for one delete to
    prove the defensive branch actually works, the same pattern `test_admin_prompts.py` uses
    for a dangling journal reference on a Prompt."""
    steward_client(client)
    a = _create_journaler(client, "Grandma")
    b = _create_journaler(client, "Grandpa")
    journal_a_id = a["person"]["journal_id"]
    journal_b_id = b["person"]["journal_id"]
    viewer = make_person(app_db, name="V")
    assert client.post(_grants_url(viewer.id), json={"journal_id": journal_a_id}).status_code == 201
    assert client.post(_grants_url(viewer.id), json={"journal_id": journal_b_id}).status_code == 201

    app_db.execute(text("PRAGMA foreign_keys=OFF"))
    app_db.query(Journal).filter(Journal.id == journal_a_id).delete()
    app_db.commit()
    app_db.execute(text("PRAGMA foreign_keys=ON"))
    app_db.commit()

    response = client.get(_grants_url(viewer.id))

    assert response.status_code == 200
    assert [g["journal_id"] for g in response.json()] == [journal_b_id]


def test_grant_list_excludes_retired_journal(client: TestClient, app_db: Session) -> None:
    """Removing the journaler retires their journal (`Journal.retired_at`), and the viewer's
    own journal list already drops retired journals (`journals/service.py::person_journals`).
    The Steward's grant list for that same viewer must agree, or the admin screen keeps
    showing access the viewer no longer has."""
    steward_client(client)
    a = _create_journaler(client, "Grandma")
    journal_a_id = a["person"]["journal_id"]
    journaler_id = a["person"]["id"]
    viewer = make_person(app_db, name="V")
    assert client.post(_grants_url(viewer.id), json={"journal_id": journal_a_id}).status_code == 201

    assert client.delete(f"{_PEOPLE}/{journaler_id}").status_code == 200

    response = client.get(_grants_url(viewer.id))

    assert response.status_code == 200
    assert response.json() == []


def test_grant_list_reappears_after_restore(client: TestClient, app_db: Session) -> None:
    """`restore_person` clears `journal.retired_at` (`people/service.py::restore_person`).
    The grant was never touched by removal — only hidden by `_person_grants`'s new filter —
    so un-retiring the journal must make it visible again with no re-grant needed."""
    steward_client(client)
    a = _create_journaler(client, "Grandma")
    journal_a_id = a["person"]["journal_id"]
    journaler_id = a["person"]["id"]
    viewer = make_person(app_db, name="V")
    assert client.post(_grants_url(viewer.id), json={"journal_id": journal_a_id}).status_code == 201
    assert client.delete(f"{_PEOPLE}/{journaler_id}").status_code == 200
    assert client.get(_grants_url(viewer.id)).json() == []

    response = client.post(f"{_PEOPLE}/{journaler_id}/restore")

    assert response.status_code == 200
    listed = client.get(_grants_url(viewer.id))
    assert [g["journal_id"] for g in listed.json()] == [journal_a_id]
    assert app_db.get(Journal, journal_a_id).retired_at is None


def test_grant_list_mixed_retired_and_live_shows_only_live(
    client: TestClient, app_db: Session
) -> None:
    """A person granted access to two journals, one later retired via its journaler's
    removal: the list must drop exactly the retired one and keep the live one, not just
    prove the all-retired case `test_grant_list_excludes_retired_journal` already covers."""
    steward_client(client)
    a = _create_journaler(client, "Grandma")
    b = _create_journaler(client, "Grandpa")
    journal_a_id = a["person"]["journal_id"]
    journaler_a_id = a["person"]["id"]
    journal_b_id = b["person"]["journal_id"]
    viewer = make_person(app_db, name="V")
    assert client.post(_grants_url(viewer.id), json={"journal_id": journal_a_id}).status_code == 201
    assert client.post(_grants_url(viewer.id), json={"journal_id": journal_b_id}).status_code == 201

    assert client.delete(f"{_PEOPLE}/{journaler_a_id}").status_code == 200

    response = client.get(_grants_url(viewer.id))

    assert response.status_code == 200
    assert [g["journal_id"] for g in response.json()] == [journal_b_id]
    # The retired journal's Grant row is untouched by removal — only hidden from the list.
    assert app_db.get(Grant, {"journal_id": journal_a_id, "person_id": viewer.id}) is not None


def test_grant_to_retired_journal_creates_row_but_response_omits_it(
    client: TestClient, app_db: Session
) -> None:
    """`grant_person_journal` builds its response from the same `_person_grants` helper as
    the list route, but nothing stops the grant itself from being created against an already
    -retired journal: `people/service.py::get_journal` and `grant_viewer` never check
    `retired_at`. So a Steward who (re)grants a viewer onto a retired journal gets a 201 whose
    body silently does not include what was just created — pinning that surprising asymmetry
    between "the write succeeded" and "the response shows it", now that POST shares the list
    route's filtered response body."""
    steward_client(client)
    a = _create_journaler(client, "Grandma")
    journal_a_id = a["person"]["journal_id"]
    journaler_a_id = a["person"]["id"]
    assert client.delete(f"{_PEOPLE}/{journaler_a_id}").status_code == 200
    assert app_db.get(Journal, journal_a_id).retired_at is not None
    viewer = make_person(app_db, name="V")

    response = client.post(_grants_url(viewer.id), json={"journal_id": journal_a_id})

    assert response.status_code == 201
    assert journal_a_id not in {g["journal_id"] for g in response.json()}
    assert app_db.get(Grant, {"journal_id": journal_a_id, "person_id": viewer.id}) is not None


def test_revoke_on_retired_journal_still_deletes_the_grant(
    client: TestClient, app_db: Session
) -> None:
    """Revoke must keep working on a retired journal's grant even though `_person_grants`
    already hides it from the list — `revoke_viewer` looks the journal up directly and never
    checks `retired_at`, so a Steward cleaning up stale grants is not blocked by the same
    filter that hides them from view."""
    steward_client(client)
    a = _create_journaler(client, "Grandma")
    journal_a_id = a["person"]["journal_id"]
    journaler_a_id = a["person"]["id"]
    family_id = client.get(f"/api/admin/journals/{journal_a_id}/audiences").json()[0]["id"]
    viewer = make_person(app_db, name="V")
    assert client.post(_grants_url(viewer.id), json={"journal_id": journal_a_id}).status_code == 201
    assert client.delete(f"{_PEOPLE}/{journaler_a_id}").status_code == 200
    assert app_db.get(Grant, {"journal_id": journal_a_id, "person_id": viewer.id}) is not None

    response = client.delete(f"{_grants_url(viewer.id)}/{journal_a_id}")

    assert response.status_code == 200
    assert response.json() == []
    assert app_db.get(Grant, {"journal_id": journal_a_id, "person_id": viewer.id}) is None
    assert (
        app_db.get(AudienceMember, {"audience_id": family_id, "person_id": viewer.id}) is None
    )


def test_revoke_unknown_journal_is_404(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_journaler(client, "Grandma")
    person_id = grandma["person"]["id"]

    response = client.delete(f"{_grants_url(person_id)}/nope")

    assert response.status_code == 404
    assert response.json()["detail"] == "We couldn't find that journal."


def test_revoke_unknown_person_is_404(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = _create_journaler(client, "Grandma")
    journal_id = grandma["person"]["journal_id"]

    response = client.delete(f"{_grants_url('nope')}/{journal_id}")

    assert response.status_code == 404
    assert response.json()["detail"] == "We couldn't find that person."


def test_grant_list_orders_by_journal_created_at(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    b = _create_journaler(client, "B-owner")
    a = _create_journaler(client, "A-owner")
    journal_b_id = b["person"]["journal_id"]
    journal_a_id = a["person"]["journal_id"]
    viewer = make_person(app_db, name="V")
    assert client.post(_grants_url(viewer.id), json={"journal_id": journal_b_id}).status_code == 201

    response = client.post(_grants_url(viewer.id), json={"journal_id": journal_a_id})

    assert response.status_code == 201
    assert [g["journal_id"] for g in response.json()] == [journal_b_id, journal_a_id]
