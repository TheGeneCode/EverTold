"""`roles`/`journals`/`default_surface` on `AdminPersonOut`, and the surface-setting route.

Covers the `.limit(1)`/`.first()` truncations `_admin_person_out` used to make (a person with
two relationships was shown as having one) and the new `PATCH /people/{id}/surface` route.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from factories import login_as, make_grant, make_journal, make_person, steward_client
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.models import GrantRole, Person
from evertold.people import service as people_service

_PEOPLE = "/api/admin/people"


def _surface_url(person_id: str) -> str:
    return f"/api/admin/people/{person_id}/surface"


def _person_out(client: TestClient, person_id: str) -> dict:
    body = client.get(_PEOPLE).json()
    return next(p for p in body if p["id"] == person_id)


def test_pure_journaler_shape_unchanged(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="Journaler")
    journal = make_journal(app_db, journaler, title="J")

    person = _person_out(client, journaler.id)

    assert person["roles"] == ["journaler"]
    assert len(person["journals"]) == 1
    assert person["journals"][0]["relation"] == "writes"
    assert person["role"] == "journaler"
    assert person["journal_id"] == journal.id
    assert person["default_surface"] is None


def test_pure_viewer_shape_unchanged(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="Journaler")
    journal_a = make_journal(app_db, journaler, title="A")
    viewer = make_person(app_db, name="Viewer")
    make_grant(app_db, journal_a, viewer)

    person = _person_out(client, viewer.id)

    assert person["roles"] == ["viewer"]
    assert len(person["journals"]) == 1
    assert person["journals"][0]["relation"] == "reads"
    assert person["role"] == "viewer"
    assert person["journal_id"] == journal_a.id


def test_steward_who_also_writes(client: TestClient, app_db: Session) -> None:
    steward_id = steward_client(client)["id"]
    steward = app_db.get(Person, steward_id)
    journal = make_journal(app_db, steward, title="Steward's own")

    person = _person_out(client, steward_id)

    assert person["roles"] == ["journaler", "steward"]
    assert len(person["journals"]) == 1
    assert person["journals"][0]["relation"] == "writes"
    assert person["role"] == "steward"
    assert person["journal_id"] == journal.id


def test_journaler_who_also_reads(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="Journaler")
    journal_a = make_journal(app_db, journaler, title="A")
    other = make_person(app_db, name="Other")
    journal_b = make_journal(app_db, other, title="B")
    make_grant(app_db, journal_b, journaler)

    person = _person_out(client, journaler.id)

    assert person["roles"] == ["journaler", "viewer"]
    assert len(person["journals"]) == 2
    relations = {entry["journal_id"]: entry["relation"] for entry in person["journals"]}
    assert relations[journal_a.id] == "writes"
    assert relations[journal_b.id] == "reads"
    assert person["journal_id"] == journal_a.id


def test_viewer_with_two_grants_lists_both(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler_a = make_person(app_db, name="Journaler A")
    journal_a = make_journal(app_db, journaler_a, title="A")
    journaler_b = make_person(app_db, name="Journaler B")
    journal_b = make_journal(app_db, journaler_b, title="B")
    viewer = make_person(app_db, name="Viewer")
    make_grant(app_db, journal_a, viewer)
    make_grant(app_db, journal_b, viewer)

    person = _person_out(client, viewer.id)

    assert len(person["journals"]) == 2


def test_steward_with_no_journal_and_no_grant(client: TestClient, app_db: Session) -> None:
    steward_id = steward_client(client)["id"]

    person = _person_out(client, steward_id)

    assert person["roles"] == ["steward"]
    assert person["journals"] == []
    assert person["journal_id"] is None


def test_journals_ordered_by_journal_created_at(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler_a = make_person(app_db, name="Journaler A")
    journal_a = make_journal(app_db, journaler_a, title="A")
    journaler_b = make_person(app_db, name="Journaler B")
    journal_b = make_journal(app_db, journaler_b, title="B")
    # Force B to be the earlier journal regardless of wall-clock resolution.
    journal_b.created_at = journal_a.created_at - timedelta(seconds=10)
    app_db.commit()
    viewer = make_person(app_db, name="Viewer")
    make_grant(app_db, journal_a, viewer)
    make_grant(app_db, journal_b, viewer)

    person = _person_out(client, viewer.id)

    assert [entry["journal_id"] for entry in person["journals"]] == [journal_b.id, journal_a.id]


def test_set_surface_persists_and_echoes(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="Journaler")
    make_journal(app_db, journaler, title="J")

    response = client.patch(_surface_url(journaler.id), json={"default_surface": "journal"})

    assert response.status_code == 200
    assert response.json()["default_surface"] == "journal"
    app_db.refresh(journaler)
    assert journaler.default_surface == "journal"


def test_set_surface_null_clears(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="Journaler")
    make_journal(app_db, journaler, title="J")
    client.patch(_surface_url(journaler.id), json={"default_surface": "feed"})

    response = client.patch(_surface_url(journaler.id), json={"default_surface": None})

    assert response.status_code == 200
    assert response.json()["default_surface"] is None


def test_set_surface_rejects_unknown(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="Journaler")
    make_journal(app_db, journaler, title="J")

    response = client.patch(_surface_url(journaler.id), json={"default_surface": "dashboard"})

    assert response.status_code == 422
    app_db.refresh(journaler)
    assert journaler.default_surface is None


def test_set_surface_not_validated_against_access(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    viewer = make_person(app_db, name="Viewer with no grants")

    response = client.patch(_surface_url(viewer.id), json={"default_surface": "feed"})

    assert response.status_code == 200
    app_db.refresh(viewer)
    assert viewer.default_surface == "feed"


def test_set_surface_requires_steward(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="Journaler")
    make_journal(app_db, journaler, title="J")
    login_as(client, app_db, journaler)

    response = client.patch(_surface_url(journaler.id), json={"default_surface": "feed"})

    assert response.status_code == 403


def test_set_surface_unknown_person(client: TestClient) -> None:
    steward_client(client)

    response = client.patch(_surface_url("no-such-person"), json={"default_surface": "feed"})

    assert response.status_code == 404


# --- additional boundary coverage ------------------------------------------------------
#
# The handoff for this phase names four specific risk areas: the self-grant dedup in
# `person_journals`, `person_roles` ordering across more role combinations, the
# `SurfaceUpdate` validation/404 paths, and `_admin_person_out`'s `journal_id` fallback
# chain for a Steward with mixed relationships. Each block below is one of those four,
# plus the race-condition and unvalidated-input dimensions the plan's table doesn't cover.


def test_person_journals_legacy_self_grant_does_not_double_count(db_session: Session) -> None:
    """A hand-seeded row with both `journaler_person_id == person_id` and a same-journal
    `Grant` — the shape `grant_viewer`'s `SelfGrantError` refuses on every real path, but
    which `person_journals` has no defensive dedup against of its own (see its docstring).

    Bypasses `grant_viewer` by inserting the `Grant` directly via the factory, exactly the
    "legacy/manually-seeded row" the handoff calls out as unverified.
    """
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler, title="Own journal")
    make_grant(db_session, journal, journaler)  # journaler granted read on their own journal

    journals = people_service.person_journals(db_session, journaler.id)

    assert len(journals) == 1
    assert journals[0].relation == "writes"
    assert people_service.person_roles(journaler, journals) == ["journaler"]


def test_person_roles_viewer_and_steward_no_journal_written(
    client: TestClient, app_db: Session
) -> None:
    """A Steward who reads someone else's journal but writes none of their own.

    Not in the plan's table: every existing Steward case either writes a journal or holds
    nothing at all. `journal_id`'s fallback chain (`written` -> `journals[0]`) is only
    exercised by this combination.
    """
    steward_id = steward_client(client)["id"]
    steward = app_db.get(Person, steward_id)
    other = make_person(app_db, name="Other")
    journal = make_journal(app_db, other, title="Other's journal")
    make_grant(app_db, journal, steward)

    person = _person_out(client, steward_id)

    assert person["roles"] == ["viewer", "steward"]
    assert person["role"] == "steward"
    assert len(person["journals"]) == 1
    assert person["journals"][0]["relation"] == "reads"
    assert person["journal_id"] == journal.id


def test_person_roles_all_three(client: TestClient, app_db: Session) -> None:
    """A Steward who both writes their own journal and reads someone else's."""
    steward_id = steward_client(client)["id"]
    steward = app_db.get(Person, steward_id)
    own_journal = make_journal(app_db, steward, title="Steward's own")
    other = make_person(app_db, name="Other")
    other_journal = make_journal(app_db, other, title="Other's journal")
    make_grant(app_db, other_journal, steward)

    person = _person_out(client, steward_id)

    assert person["roles"] == ["journaler", "viewer", "steward"]
    assert len(person["journals"]) == 2
    assert person["journal_id"] == own_journal.id


def test_orphan_person_has_no_roles_but_legacy_role_says_viewer(
    client: TestClient, app_db: Session
) -> None:
    """A person with zero relationships: not a writer, not granted, not a Steward.

    `roles` is honestly empty. The legacy `role` field cannot express "nothing" — its
    fallback chain (`"steward" if is_steward else "journaler" if written else "viewer"`)
    lands on "viewer" anyway. Locking this in: a caller still reading `role` sees a person
    with `roles == []` labelled as a viewer of nothing, which is the exact mismatch
    `roles`/`journals` exist to fix in phase 4's migration, not this phase's.
    """
    steward_client(client)
    orphan = make_person(app_db, name="Nobody's yet")

    person = _person_out(client, orphan.id)

    assert person["roles"] == []
    assert person["journals"] == []
    assert person["journal_id"] is None
    assert person["role"] == "viewer"


def test_viewer_with_two_grants_journal_id_is_earliest(client: TestClient, app_db: Session) -> None:
    """`journal_id`'s fallback to `journals[0]` for a pure viewer must pick the same journal
    `journals` itself leads with (oldest by `Journal.created_at`), not an arbitrary one."""
    steward_client(client)
    journaler_a = make_person(app_db, name="Journaler A")
    journal_a = make_journal(app_db, journaler_a, title="A")
    journaler_b = make_person(app_db, name="Journaler B")
    journal_b = make_journal(app_db, journaler_b, title="B")
    journal_b.created_at = journal_a.created_at - timedelta(seconds=10)
    app_db.commit()
    viewer = make_person(app_db, name="Viewer")
    make_grant(app_db, journal_a, viewer)
    make_grant(app_db, journal_b, viewer)

    person = _person_out(client, viewer.id)

    assert person["journal_id"] == journal_b.id
    assert person["journals"][0]["journal_id"] == journal_b.id


@pytest.mark.parametrize("surface", ["admin", "journal", "feed"])
def test_set_surface_persists_each_known_value(
    client: TestClient, app_db: Session, surface: str
) -> None:
    """All three `SURFACES` values round-trip, not just the two the plan's table picked."""
    steward_client(client)
    journaler = make_person(app_db, name="Journaler")
    make_journal(app_db, journaler, title="J")

    response = client.patch(_surface_url(journaler.id), json={"default_surface": surface})

    assert response.status_code == 200
    assert response.json()["default_surface"] == surface
    app_db.refresh(journaler)
    assert journaler.default_surface == surface


def test_set_surface_omitted_field_clears_like_explicit_null(
    client: TestClient, app_db: Session
) -> None:
    """`SurfaceUpdate.default_surface` defaults to `None`, and the schema's own docstring
    says that default is a meaningful "clear it" — so an omitted body must behave exactly
    like an explicit `null`, not leave the existing value alone the way the set-only
    `AdminContactPatch`/`model_fields_set` idiom elsewhere in this router would."""
    steward_client(client)
    journaler = make_person(app_db, name="Journaler")
    make_journal(app_db, journaler, title="J")
    client.patch(_surface_url(journaler.id), json={"default_surface": "admin"})

    response = client.patch(_surface_url(journaler.id), json={})

    assert response.status_code == 200
    assert response.json()["default_surface"] is None
    app_db.refresh(journaler)
    assert journaler.default_surface is None


def test_set_default_surface_service_rejects_unknown_string_directly(db_session: Session) -> None:
    """`UnknownSurfaceError`'s 400 mapping in `main.py` is unreachable through the HTTP route
    today — `SurfaceUpdate.default_surface` is a Pydantic `Literal`, so a bad value never
    survives 422 validation to reach the service. The guard only matters for a caller that
    is not this route (a future CLI, an internal fixer, `sync` push), so it needs a test
    that calls the service directly rather than through `client`. Also confirms the guard
    runs *before* the mutation: rejecting must not leave a partial write.
    """
    journaler = make_person(db_session, name="Journaler")

    with pytest.raises(people_service.UnknownSurfaceError):
        people_service.set_default_surface(db_session, person_id=journaler.id, surface="dashboard")

    db_session.refresh(journaler)
    assert journaler.default_surface is None


def test_person_journals_unknown_person_returns_empty_not_error(db_session: Session) -> None:
    """Unlike `list_grants` (which calls `get_person` and raises `PersonNotFoundError`),
    `person_journals` never validates the id it is given — it just runs a query that
    matches nothing. Documented here because `_admin_person_out` always calls it with a
    real `Person` row today, so this gap is silent rather than covered by any route test."""
    assert people_service.person_journals(db_session, "no-such-person") == []


def test_grant_role_steward_still_counts_as_reads(db_session: Session) -> None:
    """`GrantRole.steward` exists on the enum but nothing in this codebase currently creates
    one — `grant_viewer` always writes `GrantRole.viewer`. `person_journals`'s `has_grant`
    check does not filter by role at all (unlike `journals/service.py::list_journal_readers`,
    which deliberately excludes steward-role grants from the share-target list). If a future
    caller ever mints a `Grant(role=GrantRole.steward)`, that person would show up in
    `roles`/`journals` as a "viewer" of the journal they administer, not as a Steward-only
    relationship. Locking in the current (latent) behaviour so a fix doesn't happen by
    accident.
    """
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler, title="J")
    admin_person = make_person(db_session, name="Admin", steward=True)
    make_grant(db_session, journal, admin_person, role=GrantRole.steward)

    journals = people_service.person_journals(db_session, admin_person.id)

    assert len(journals) == 1
    assert journals[0].relation == "reads"


def test_concurrent_surface_updates_leave_one_consistent_value(
    client: TestClient, app_db: Session
) -> None:
    """Two Stewards (or two tabs) setting different surfaces on the same person at once.

    SQLite's `busy_timeout` (db.py) serialises the two commits rather than erroring, so
    this asserts the safe outcome: no exception from either request, and the row ends up
    holding exactly one of the two submitted values — never a corrupted/partial write and
    never a crash. Not a proof of any particular ordering, since both requests race.
    """
    steward_client(client)
    journaler = make_person(app_db, name="Journaler")
    make_journal(app_db, journaler, title="J")

    def _patch(surface: str) -> int:
        response = client.patch(_surface_url(journaler.id), json={"default_surface": surface})
        return response.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(_patch, ["admin", "feed"]))

    assert statuses == [200, 200]
    app_db.refresh(journaler)
    assert journaler.default_surface in ("admin", "feed")
