"""Journaler prompt endpoints and the Steward cadence PATCH.

App-backed (`client` + `app_db`), so the reservoir is seeded by the lifespan and a draw finds
real questions. `login_as` puts a device session on the cookie jar; `steward_client` bootstraps
and signs in the family's Steward.
"""

from factories import login_as, make_grant, make_journal, make_person, make_prompt, steward_client
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.models import Prompt, PromptState, utcnow


def test_today_endpoint(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    login_as(client, app_db, journaler)

    # Nothing offered yet: 200 with a null body, not a 404.
    empty = client.get(f"/api/journals/{journal.id}/prompts/today")
    assert empty.status_code == 200
    assert empty.json() is None

    make_prompt(app_db, journal, state=PromptState.offered, offered_at=utcnow())
    got = client.get(f"/api/journals/{journal.id}/prompts/today")
    assert got.status_code == 200
    body = got.json()
    assert body is not None and body["state"] == "offered"


def test_today_endpoint_guards_non_journaler(client: TestClient, app_db: Session) -> None:
    # A stranger asking about someone else's journal gets 404, never a null that would
    # confirm the journal id is real.
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    stranger = make_person(app_db, name="Nosy")
    login_as(client, app_db, stranger)

    denied = client.get(f"/api/journals/{journal.id}/prompts/today")
    assert denied.status_code == 404


def test_draw_endpoint_guards_non_journaler(client: TestClient, app_db: Session) -> None:
    # A stranger with no grant at all must get the same 404-as-nonexistent treatment on
    # draw as they do on today -- the guard runs before either branch (shuffle or not), so
    # this covers the router-level call, not shuffle_current's own internal guard.
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    stranger = make_person(app_db, name="Nosy")
    login_as(client, app_db, stranger)

    denied = client.post(f"/api/journals/{journal.id}/prompts/draw", json={})
    assert denied.status_code == 404


def test_draw_endpoint_guards_non_journaler_shuffle(client: TestClient, app_db: Session) -> None:
    # Same as above but the shuffle=True branch, which calls shuffle_current (its own
    # internal guard) rather than the unguarded system functions the plain draw uses --
    # the two branches must both be covered, not just one.
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    stranger = make_person(app_db, name="Nosy")
    login_as(client, app_db, stranger)

    denied = client.post(f"/api/journals/{journal.id}/prompts/draw", json={"shuffle": True})
    assert denied.status_code == 404


def test_today_endpoint_forbidden_for_viewer(client: TestClient, app_db: Session) -> None:
    # A Viewer holds a real grant on this journal (they can read shared entries) but is not
    # the journaler -- that's a known journal, so the oracle-safe 404 does not apply here;
    # they must be told plainly they may not see today's question (403), not get a null.
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    viewer = make_person(app_db, name="Vera")
    make_grant(app_db, journal, viewer)
    login_as(client, app_db, viewer)

    denied = client.get(f"/api/journals/{journal.id}/prompts/today")
    assert denied.status_code == 403


def test_draw_endpoint_forbidden_for_viewer(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    viewer = make_person(app_db, name="Vera")
    make_grant(app_db, journal, viewer)
    login_as(client, app_db, viewer)

    denied = client.post(f"/api/journals/{journal.id}/prompts/draw", json={})
    assert denied.status_code == 403

    denied_shuffle = client.post(f"/api/journals/{journal.id}/prompts/draw", json={"shuffle": True})
    assert denied_shuffle.status_code == 403


def test_draw_offers_when_none(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    login_as(client, app_db, journaler)

    drawn = client.post(f"/api/journals/{journal.id}/prompts/draw", json={})
    assert drawn.status_code == 200
    assert drawn.json()["state"] == "offered"


def test_draw_shuffle_returns_old(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    login_as(client, app_db, journaler)

    first = client.post(f"/api/journals/{journal.id}/prompts/draw", json={}).json()
    second = client.post(f"/api/journals/{journal.id}/prompts/draw", json={"shuffle": True}).json()

    assert second["id"] != first["id"]
    # The shuffled-away question is back in the pile, not still offered.
    app_db.expire_all()
    old = app_db.get(Prompt, first["id"])
    assert old is not None and old.state == PromptState.pile


def test_set_cadence_steward_only(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)

    ok = client.patch(f"/api/admin/journals/{journal.id}/cadence", json={"cadence": "weekly"})
    assert ok.status_code == 200
    assert ok.json()["cadence"] == "weekly"

    # A Journaler cannot reach their own schedule — the Steward owns cadence.
    login_as(client, app_db, journaler)
    denied = client.patch(f"/api/admin/journals/{journal.id}/cadence", json={"cadence": "daily"})
    assert denied.status_code == 403


def test_set_cadence_bad_timezone(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)

    resp = client.patch(
        f"/api/admin/journals/{journal.id}/cadence",
        json={"cadence": "daily", "timezone": "Mars/Phobos"},
    )
    assert resp.status_code == 422


def test_set_cadence_every_n_needs_count(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)

    resp = client.patch(
        f"/api/admin/journals/{journal.id}/cadence", json={"cadence": "every_n_days"}
    )
    assert resp.status_code == 422
