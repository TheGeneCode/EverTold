"""Steward-only person removal: `DELETE /people/{id}`, `POST /people/{id}/restore`, and
`GET /people/{id}/removal-impact`, plus the `include_removed` query on the people list.

`test_remove_person.py` covers `people/service.py`'s business rules in depth (counting,
idempotence, the last-Steward and self-removal guards); this module checks that the routes
wire those rules to the right status codes and response bodies.
"""

from factories import (
    login_as,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    make_steward,
    steward_client,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.auth.deps import CurrentPerson, get_current_steward
from evertold.models import Cadence, DeviceSession, Journal, Person
from evertold.models.base import utcnow

_PEOPLE = "/api/admin/people"


def _steward_override(person: Person) -> CurrentPerson:
    """A `CurrentPerson` for a Steward whose own session could never authenticate for real.

    `_removal_block` compares `actor_person_id` by value only (see
    `test_remove_person.py::test_remove_last_live_steward_refused`), so the only actor that
    ever produces `LastStewardError` / `blocked == "last_steward"` is one that does not count
    toward the live-Steward tally — and a genuinely signed-in Steward always counts, since the
    router itself requires a live Steward to reach the route at all. This overrides
    `get_current_steward` for one request to stand in for that actor, the same way the
    service-level test reaches it by passing a stale id directly.
    """
    fake_session = DeviceSession(
        id="override-device", person_id=person.id, token_hash="override", label="override"
    )
    return CurrentPerson(person=person, session=fake_session)


# --- delete -----------------------------------------------------------------------------


def test_delete_person_returns_the_removed_person(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="J")
    journal = make_journal(app_db, journaler)
    viewer = make_person(app_db, name="V")
    make_grant(app_db, journal, viewer)

    response = client.delete(f"{_PEOPLE}/{viewer.id}")

    assert response.status_code == 200
    body = response.json()
    assert body["removed_at"] is not None
    assert body["roles"] == ["viewer"]
    assert body["journals"][0]["journal_id"] == journal.id


def test_delete_person_hides_them_from_the_default_list(
    client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    viewer = make_person(app_db, name="V")
    assert client.delete(f"{_PEOPLE}/{viewer.id}").status_code == 200

    default_list = client.get(_PEOPLE).json()
    assert viewer.id not in {p["id"] for p in default_list}

    full_list = client.get(_PEOPLE, params={"include_removed": "true"}).json()
    assert viewer.id in {p["id"] for p in full_list}


def test_delete_journaler_marks_their_journal_retired(
    client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="J")
    journal = make_journal(app_db, journaler)
    make_entry(app_db, journal)

    response = client.delete(f"{_PEOPLE}/{journaler.id}")

    assert response.status_code == 200
    entry = next(j for j in response.json()["journals"] if j["journal_id"] == journal.id)
    assert entry["retired"] is True


def test_delete_last_steward_is_409(client: TestClient, app_db: Session) -> None:
    bootstrapped = steward_client(client)
    steward_b = make_steward(app_db, name="B")
    assert client.delete(f"{_PEOPLE}/{steward_b.id}").status_code == 200

    client.app.dependency_overrides[get_current_steward] = lambda: _steward_override(steward_b)
    try:
        response = client.delete(f"{_PEOPLE}/{bootstrapped['id']}")
    finally:
        del client.app.dependency_overrides[get_current_steward]

    assert response.status_code == 409
    assert response.json()["detail"] == "There has to be at least one helper."


def test_delete_self_is_409(client: TestClient, app_db: Session) -> None:
    bootstrapped = steward_client(client)

    response = client.delete(f"{_PEOPLE}/{bootstrapped['id']}")

    assert response.status_code == 409
    assert response.json()["detail"] == "You can't remove yourself."


def test_delete_unknown_person_is_404(client: TestClient, app_db: Session) -> None:
    steward_client(client)

    response = client.delete(f"{_PEOPLE}/nope")

    assert response.status_code == 404
    assert response.json()["detail"] == "We couldn't find that person."


def test_delete_person_as_a_viewer_is_403(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="J")
    viewer = make_person(app_db, name="V")
    login_as(client, app_db, viewer)

    response = client.delete(f"{_PEOPLE}/{journaler.id}")

    assert response.status_code == 403


# --- restore ----------------------------------------------------------------------------


def test_restore_person_puts_them_back(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="J")
    journal = make_journal(app_db, journaler)
    viewer = make_person(app_db, name="V")
    make_grant(app_db, journal, viewer)
    audience = make_audience(app_db, journal, [viewer], name="Family")
    assert client.delete(f"{_PEOPLE}/{viewer.id}").status_code == 200

    response = client.post(f"{_PEOPLE}/{viewer.id}/restore")

    assert response.status_code == 200
    assert response.json()["removed_at"] is None
    audiences = client.get(f"/api/admin/journals/{journal.id}/audiences").json()
    restored = next(a for a in audiences if a["id"] == audience.id)
    assert viewer.id in restored["member_ids"]


def test_restore_un_retires_the_journal(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="J")
    journal = make_journal(app_db, journaler)
    assert client.delete(f"{_PEOPLE}/{journaler.id}").status_code == 200

    response = client.post(f"{_PEOPLE}/{journaler.id}/restore")

    assert response.status_code == 200
    entry = next(j for j in response.json()["journals"] if j["journal_id"] == journal.id)
    assert entry["retired"] is False


def test_restore_a_live_person_is_a_noop_200(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    person = make_person(app_db, name="P")

    response = client.post(f"{_PEOPLE}/{person.id}/restore")

    assert response.status_code == 200
    assert response.json()["removed_at"] is None


# --- removal impact -----------------------------------------------------------------------


def test_removal_impact_for_a_journaler(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="J")
    journal = make_journal(app_db, journaler)
    for _ in range(3):
        make_entry(app_db, journal)
    trashed = make_entry(app_db, journal)
    trashed.deleted_at = utcnow()
    app_db.commit()
    make_grant(app_db, journal, make_person(app_db, name="V1"))
    make_grant(app_db, journal, make_person(app_db, name="V2"))

    response = client.get(f"{_PEOPLE}/{journaler.id}/removal-impact")

    assert response.status_code == 200
    body = response.json()
    assert body["entry_count"] == 3
    assert body["reader_count"] == 2
    assert body["writes_journal_id"] == journal.id
    assert body["blocked"] is None


def test_removal_impact_for_a_viewer_only(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="J")
    journal = make_journal(app_db, journaler)
    viewer = make_person(app_db, name="V")
    make_grant(app_db, journal, viewer)

    response = client.get(f"{_PEOPLE}/{viewer.id}/removal-impact")

    assert response.status_code == 200
    body = response.json()
    assert body["writes_journal_id"] is None
    assert body["entry_count"] == 0
    assert body["reads_count"] == 1


def test_removal_impact_blocked_self(client: TestClient, app_db: Session) -> None:
    bootstrapped = steward_client(client)

    response = client.get(f"{_PEOPLE}/{bootstrapped['id']}/removal-impact")

    assert response.status_code == 200
    assert response.json()["blocked"] == "self"


def test_removal_impact_blocked_last_steward(client: TestClient, app_db: Session) -> None:
    bootstrapped = steward_client(client)
    steward_b = make_steward(app_db, name="B")
    assert client.delete(f"{_PEOPLE}/{steward_b.id}").status_code == 200

    client.app.dependency_overrides[get_current_steward] = lambda: _steward_override(steward_b)
    try:
        response = client.get(f"{_PEOPLE}/{bootstrapped['id']}/removal-impact")
    finally:
        del client.app.dependency_overrides[get_current_steward]

    assert response.status_code == 200
    assert response.json()["blocked"] == "last_steward"


def test_removal_impact_unknown_person_is_404(client: TestClient, app_db: Session) -> None:
    steward_client(client)

    response = client.get(f"{_PEOPLE}/nope/removal-impact")

    assert response.status_code == 404


# --- retired flag on read journals --------------------------------------------------------


def test_removed_person_out_carries_retired_on_read_journals(
    client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="J")
    journal = make_journal(app_db, journaler)
    viewer = make_person(app_db, name="V")
    make_grant(app_db, journal, viewer)
    assert client.delete(f"{_PEOPLE}/{journaler.id}").status_code == 200

    body = client.get(_PEOPLE, params={"include_removed": "true"}).json()
    viewer_out = next(p for p in body if p["id"] == viewer.id)

    assert viewer_out["removed_at"] is None
    entry = next(j for j in viewer_out["journals"] if j["journal_id"] == journal.id)
    assert entry["retired"] is True


def test_a_person_who_writes_and_reads_shows_both_journals_with_independent_retired_flags(
    client: TestClient, app_db: Session
) -> None:
    """Handoff risk #3: a person who writes their own journal (removal retires it) *and*
    separately holds a grant on somebody else's live journal must show both relationships in
    `journals`, each with its own `retired` value — not just the written one, and not one
    flag bleeding onto the other."""
    steward_client(client)
    other_journaler = make_person(app_db, name="Other")
    other_journal = make_journal(app_db, other_journaler, title="Other's journal")
    dual = make_person(app_db, name="Dual")
    own_journal = make_journal(app_db, dual, title="Dual's own journal")
    make_grant(app_db, other_journal, dual)

    response = client.delete(f"{_PEOPLE}/{dual.id}")

    assert response.status_code == 200
    journals = {j["journal_id"]: j for j in response.json()["journals"]}
    assert journals.keys() == {own_journal.id, other_journal.id}
    assert journals[own_journal.id]["relation"] == "writes"
    assert journals[own_journal.id]["retired"] is True
    assert journals[other_journal.id]["relation"] == "reads"
    assert journals[other_journal.id]["retired"] is False

    # Confirmed via include_removed=true too, since a dual-relationship person is exactly
    # the case a naive "first relationship only" list would have collapsed.
    listed = client.get(_PEOPLE, params={"include_removed": "true"}).json()
    dual_out = next(p for p in listed if p["id"] == dual.id)
    listed_journals = {j["journal_id"]: j for j in dual_out["journals"]}
    assert listed_journals[own_journal.id]["retired"] is True
    assert listed_journals[other_journal.id]["retired"] is False


def test_restore_a_never_removed_journaler_leaves_cadence_untouched(
    client: TestClient, app_db: Session
) -> None:
    """Handoff risk #4: `restore_person` returns early when `removed_at is None`, before
    touching any journal — so a stray restore call on somebody who was never removed must
    not reset a journal's cadence back to `off`. Pin this at the boundary where it would
    actually break: a journaler whose cadence is *not* off."""
    steward_client(client)
    journaler = make_person(app_db, name="J")
    journal = make_journal(app_db, journaler)
    journal.cadence = Cadence.daily
    app_db.commit()

    response = client.post(f"{_PEOPLE}/{journaler.id}/restore")

    assert response.status_code == 200
    assert response.json()["removed_at"] is None
    app_db.expire_all()
    assert app_db.get(Journal, journal.id).cadence == Cadence.daily


def test_restore_unknown_person_is_404(client: TestClient) -> None:
    steward_client(client)

    response = client.post(f"{_PEOPLE}/nope/restore")

    assert response.status_code == 404
    assert response.json()["detail"] == "We couldn't find that person."


def test_delete_person_is_idempotent(client: TestClient, app_db: Session) -> None:
    """Removing an already-removed person must not re-stamp `removed_at`: the response's
    `removed_at` after the second call should equal the first, not move forward."""
    steward_client(client)
    viewer = make_person(app_db, name="V")

    first = client.delete(f"{_PEOPLE}/{viewer.id}")
    second = client.delete(f"{_PEOPLE}/{viewer.id}")

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["removed_at"] == second.json()["removed_at"]


def test_person_id_shaped_like_a_sibling_route_segment_still_routes_correctly(
    client: TestClient, app_db: Session
) -> None:
    """Handoff risk #5: `DELETE /people/{id}` and `POST /people/{id}/restore` were a
    design-time claim that they don't collide with `/people/{id}/journal`, `/grants`,
    `/links`, or `/devices`. FastAPI matches by segment count and literal text, not by the
    parameter's content, so this can't actually collide — but pin it directly with a person
    whose id *is* one of those literal segment names, on both routes."""
    steward_client(client)
    person = Person(id="restore", display_name="Reserved-looking id")
    app_db.add(person)
    app_db.commit()

    impact = client.get(f"{_PEOPLE}/restore/removal-impact")
    assert impact.status_code == 200
    assert impact.json()["person_id"] == "restore"

    deleted = client.delete(f"{_PEOPLE}/restore")
    assert deleted.status_code == 200
    assert deleted.json()["id"] == "restore"
    assert deleted.json()["removed_at"] is not None

    restored = client.post(f"{_PEOPLE}/restore/restore")
    assert restored.status_code == 200
    assert restored.json()["id"] == "restore"
    assert restored.json()["removed_at"] is None
