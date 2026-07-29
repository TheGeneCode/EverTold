"""Life-fact REST surface: Journaler CRUD, Viewer suggest, and the Steward admin routes.

App-backed (`client` + `app_db`), following `test_prompt_api.py`'s auth setup: `login_as`
puts a device session on the cookie jar, `steward_client` bootstraps and signs in the Steward.

Note on `test_api_viewer_cannot_create_directly`: the plan's table pencilled this as 404, but
a Viewer holds a *grant* and can therefore *see* the journal, so the project's own 404-vs-403
oracle (`_require_journaler`, pinned by `test_today_endpoint_forbidden_for_viewer`) makes it a
403 — can-see-cannot-write. Returning 404 would special-case facts against every other
journaler route; the security-correct result is 403.
"""

from factories import login_as, make_grant, make_journal, make_person, steward_client
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.api.schemas import LifeFactOut
from evertold.facts import service as facts_service
from evertold.models import LifeFactKind, Relation


def test_api_journaler_lists_own_facts(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    login_as(client, app_db, journaler)

    client.post(
        f"/api/journals/{journal.id}/facts",
        json={"kind": "person", "name": "Marjorie", "role": "self", "birth_year": 1942},
    )
    listed = client.get(f"/api/journals/{journal.id}/facts")
    assert listed.status_code == 200
    assert any(fact["name"] == "Marjorie" for fact in listed.json())


def test_api_stranger_gets_404_not_403(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    stranger = make_person(app_db, name="Nosy")
    login_as(client, app_db, stranger)

    denied = client.get(f"/api/journals/{journal.id}/facts")
    assert denied.status_code == 404


def test_api_create_returns_201(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    login_as(client, app_db, journaler)

    created = client.post(
        f"/api/journals/{journal.id}/facts",
        json={"kind": "place", "name": "Dayton", "role": "hometown"},
    )
    assert created.status_code == 201
    body = created.json()
    LifeFactOut.model_validate(body)
    assert body["status"] == "confirmed"


def test_api_patch_rejects_empty_body(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    login_as(client, app_db, journaler)

    created = client.post(
        f"/api/journals/{journal.id}/facts", json={"kind": "person", "name": "Ruth"}
    )
    fact_id = created.json()["id"]
    patched = client.patch(f"/api/facts/{fact_id}", json={})
    assert patched.status_code == 422


def test_api_viewer_can_suggest(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    viewer = make_person(app_db, name="Vera")
    make_grant(app_db, journal, viewer)
    login_as(client, app_db, viewer)

    suggested = client.post(
        f"/api/journals/{journal.id}/facts/suggest",
        json={"kind": "person", "name": "Ruth", "relation": "sibling"},
    )
    assert suggested.status_code == 201
    assert suggested.json()["status"] == "suggested"


def test_api_viewer_cannot_create_directly(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    viewer = make_person(app_db, name="Vera")
    make_grant(app_db, journal, viewer)
    login_as(client, app_db, viewer)

    denied = client.post(
        f"/api/journals/{journal.id}/facts", json={"kind": "person", "name": "Ruth"}
    )
    # A grant-holder can see the journal but not write it: 403, not 404 (see module docstring).
    assert denied.status_code == 403


def test_api_admin_lists_and_confirms(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    viewer = make_person(app_db, name="Vera")
    make_grant(app_db, journal, viewer)
    suggestion = facts_service.suggest_fact(
        app_db,
        viewer.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Ruth",
        relation=Relation.sibling,
    )

    listed = client.get(f"/api/admin/journals/{journal.id}/facts")
    assert listed.status_code == 200
    assert any(fact["id"] == suggestion.id for fact in listed.json())

    confirmed = client.post(f"/api/admin/facts/{suggestion.id}/confirm")
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "confirmed"


def test_api_patch_updates_field_and_returns_200(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    login_as(client, app_db, journaler)

    created = client.post(
        f"/api/journals/{journal.id}/facts", json={"kind": "person", "name": "Ruth"}
    )
    fact_id = created.json()["id"]
    patched = client.patch(f"/api/facts/{fact_id}", json={"name": "Ruthie"})
    assert patched.status_code == 200
    assert patched.json()["name"] == "Ruthie"


def test_api_patch_merged_death_year_conflict_returns_409(
    client: TestClient, app_db: Session
) -> None:
    """A PATCH that only sends death_year must still be checked against the *stored*
    birth_year (rule 4's merged-value validation), surfaced through the router as 409."""
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    login_as(client, app_db, journaler)

    created = client.post(
        f"/api/journals/{journal.id}/facts",
        json={"kind": "person", "name": "Albert", "birth_year": 1942},
    )
    fact_id = created.json()["id"]
    patched = client.patch(f"/api/facts/{fact_id}", json={"death_year": 1930})
    assert patched.status_code == 409


def test_api_admin_routes_reject_non_steward(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    login_as(client, app_db, journaler)
    fact = facts_service.upsert_fact(
        app_db,
        journaler.id,
        journal.id,
        kind=LifeFactKind.person,
        name="Marjorie",
        role="self",
    )

    denied = client.post(f"/api/admin/facts/{fact.id}/confirm")
    assert denied.status_code == 403
