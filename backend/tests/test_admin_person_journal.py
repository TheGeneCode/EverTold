"""`POST /admin/people/{person_id}/journal`: give somebody who already exists a journal of
their own — the Steward who also writes.
"""

import threading

import pytest
import sqlalchemy as sa
from factories import login_as, make_journal, make_person, steward_client
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold import db as db_module
from evertold.models import Audience, Journal
from evertold.people import service as people_service

_PEOPLE = "/api/admin/people"


def _give_journal(client: TestClient, person_id: str, **body: object):  # noqa: ANN202
    return client.post(f"{_PEOPLE}/{person_id}/journal", json=body)


def test_give_journal_creates_journal_and_starter_audience(
    client: TestClient, app_db: Session
) -> None:
    steward = steward_client(client)

    response = _give_journal(client, steward["id"])

    assert response.status_code == 201
    journal = app_db.execute(
        select(Journal).where(Journal.journaler_person_id == steward["id"])
    ).scalar_one()
    audience = app_db.execute(
        select(Audience).where(Audience.journal_id == journal.id)
    ).scalar_one()
    assert audience.name == "Family"
    assert journal.default_audience_id == audience.id


def test_give_journal_issues_a_claim_link(client: TestClient, app_db: Session) -> None:
    steward = steward_client(client)

    body = _give_journal(client, steward["id"]).json()

    assert body["link"]["purpose"] == "claim"
    assert body["link"]["url"]


def test_give_journal_titles_it_after_them(client: TestClient, app_db: Session) -> None:
    steward = steward_client(client, name="Sam")

    _give_journal(client, steward["id"])

    journal = app_db.execute(
        select(Journal).where(Journal.journaler_person_id == steward["id"])
    ).scalar_one()
    assert journal.title == "Sam's journal"


def test_give_journal_accepts_a_title(client: TestClient, app_db: Session) -> None:
    steward = steward_client(client)

    _give_journal(client, steward["id"], journal_title="The Kitchen Table")

    journal = app_db.execute(
        select(Journal).where(Journal.journaler_person_id == steward["id"])
    ).scalar_one()
    assert journal.title == "The Kitchen Table"


def test_give_journal_refuses_a_second(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma)

    response = _give_journal(client, grandma.id)

    assert response.status_code == 409
    assert response.json()["detail"] == "Grandma already has a journal."
    journals = (
        app_db.execute(select(Journal).where(Journal.journaler_person_id == grandma.id))
        .scalars()
        .all()
    )
    assert len(journals) == 1


def test_give_journal_updates_the_person_shape(client: TestClient, app_db: Session) -> None:
    steward = steward_client(client)

    body = _give_journal(client, steward["id"]).json()

    assert body["person"]["roles"] == ["journaler", "steward"]
    journals = body["person"]["journals"]
    assert len(journals) == 1
    assert journals[0]["relation"] == "writes"


def test_give_journal_requires_steward(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="Grandma")
    login_as(client, app_db, journaler)

    response = _give_journal(client, journaler.id)

    assert response.status_code == 403


def test_give_journal_unknown_person(client: TestClient, app_db: Session) -> None:
    steward_client(client)

    response = _give_journal(client, "does-not-exist")

    assert response.status_code == 404


def test_give_journal_defaults_a_bare_stewards_landing_surface_to_their_journal(
    client: TestClient, app_db: Session
) -> None:
    """Without this, `landingRouteFor`'s Steward-first cascade (session.ts) sends a Steward
    who just claimed their own journal straight to /admin, not the journal they were just
    greeted as ready to write in."""
    steward = steward_client(client)

    body = _give_journal(client, steward["id"]).json()

    assert body["person"]["default_surface"] == "journal"


def test_give_journal_does_not_override_a_stewards_existing_surface_choice(
    client: TestClient, app_db: Session
) -> None:
    steward = steward_client(client)
    client.patch(f"{_PEOPLE}/{steward['id']}/surface", json={"default_surface": "admin"})

    body = _give_journal(client, steward["id"]).json()

    assert body["person"]["default_surface"] == "admin"


# --- journal_title boundaries -----------------------------------------------------------


def test_give_journal_empty_string_title_falls_back_to_the_default_name(
    client: TestClient, app_db: Session
) -> None:
    """`journal_title: ""` is a well-formed string under `max_length=200` (there is no
    `min_length`), so pydantic lets it through. The service's `journal_title or f"..."`
    fallback then treats it the same as omitted, since `""` is falsy."""
    steward = steward_client(client, name="Pat")

    _give_journal(client, steward["id"], journal_title="")

    journal = app_db.execute(
        select(Journal).where(Journal.journaler_person_id == steward["id"])
    ).scalar_one()
    assert journal.title == "Pat's journal"


def test_give_journal_whitespace_only_title_is_stored_literally(
    client: TestClient, app_db: Session
) -> None:
    """Unlike `""`, a whitespace-only string is truthy in Python, so it does NOT trigger the
    `or` fallback — nothing strips it. Documents current (surprising) behaviour: the journal
    ends up titled a single space, not "Pat's journal"."""
    steward = steward_client(client, name="Pat")

    response = _give_journal(client, steward["id"], journal_title="   ")

    assert response.status_code == 201
    journal = app_db.execute(
        select(Journal).where(Journal.journaler_person_id == steward["id"])
    ).scalar_one()
    assert journal.title == "   "


def test_give_journal_accepts_a_title_at_the_max_length_boundary(
    client: TestClient, app_db: Session
) -> None:
    steward = steward_client(client)
    title = "T" * 200

    response = _give_journal(client, steward["id"], journal_title=title)

    assert response.status_code == 201
    journal = app_db.execute(
        select(Journal).where(Journal.journaler_person_id == steward["id"])
    ).scalar_one()
    assert journal.title == title


def test_give_journal_rejects_a_title_over_the_max_length(
    client: TestClient, app_db: Session
) -> None:
    steward = steward_client(client)

    response = _give_journal(client, steward["id"], journal_title="T" * 201)

    assert response.status_code == 422
    assert (
        app_db.execute(
            select(Journal).where(Journal.journaler_person_id == steward["id"])
        ).scalar_one_or_none()
        is None
    )


def test_give_journal_accepts_a_unicode_title(client: TestClient, app_db: Session) -> None:
    steward = steward_client(client)
    title = "🎉 Grandma's Journal — a memória 记忆"

    response = _give_journal(client, steward["id"], journal_title=title)

    assert response.status_code == 201
    assert response.json()["link"]["url"]
    journal = app_db.execute(
        select(Journal).where(Journal.journaler_person_id == steward["id"])
    ).scalar_one()
    assert journal.title == title


# --- person_id boundaries ----------------------------------------------------------------


def test_give_journal_empty_string_person_id_does_not_crash(
    client: TestClient, app_db: Session
) -> None:
    steward_client(client)

    response = _give_journal(client, "")

    # Whatever FastAPI's routing does with a blank path segment, it must not be a 500 and
    # must not silently create an orphan journal.
    assert response.status_code in (404, 405)
    assert app_db.execute(select(Journal)).scalars().all() == []


# --- default_surface guard scope ----------------------------------------------------------


def test_give_journal_does_not_set_default_surface_for_a_non_steward(
    client: TestClient, app_db: Session
) -> None:
    """The `default_surface = "journal"` side effect is guarded by `person.is_steward` —
    confirms a plain (non-Steward) person given a journal is left with `default_surface`
    untouched, the way a future Viewer-promoted-to-Journaler (phase 4) should be."""
    steward_client(client)
    grandma = make_person(app_db, name="Grandma")

    body = _give_journal(client, grandma.id).json()

    assert body["person"]["default_surface"] is None


# --- race condition ------------------------------------------------------------------------


def test_concurrent_give_journal_calls_can_both_succeed(
    monkeypatch: pytest.MonkeyPatch, db_session: Session
) -> None:
    """`give_journal`'s guard reads "does this person already write a journal" with a plain
    SELECT, then creates one a few lines later — `AlreadyWritesError` only fires if that read
    already found a row. `Journal.journaler_person_id` has a plain (non-unique) index, so
    nothing at the DB layer stops two concurrent callers — e.g. two admin tabs, or a
    double-tapped "Give them a journal" button (the client only disables it locally, per the
    implementation handoff) — from both reading "no journal yet" and both committing one.
    Confirmed, unfixed: this asserts the current (buggy) outcome of two journals rather than
    a refusal, so a future unique-constraint fix will fail this test loudly."""
    grandma = make_person(db_session, name="Grandma")
    person_id = grandma.id

    barrier = threading.Barrier(2)
    real_create = people_service.create_journal_with_starter_audience

    def synced_create(session: Session, **kwargs: object) -> Journal:
        # Force both threads past the "does a journal already exist" read before either is
        # allowed to proceed to its own write -- the exact interleaving with no lock.
        barrier.wait(timeout=5)
        return real_create(session, **kwargs)

    monkeypatch.setattr(people_service, "create_journal_with_starter_audience", synced_create)

    outcomes: dict[str, object] = {}

    def run(label: str) -> None:
        try:
            with db_module.session_scope() as session:
                outcomes[label] = people_service.give_journal(session, person_id=person_id)
        except BaseException as error:  # noqa: BLE001 -- surfaced across a thread boundary
            outcomes[label] = error

    thread_a = threading.Thread(target=run, args=("a",))
    thread_b = threading.Thread(target=run, args=("b",))
    thread_a.start()
    thread_b.start()
    thread_a.join(timeout=10)
    thread_b.join(timeout=10)
    monkeypatch.undo()

    for label, outcome in outcomes.items():
        assert not isinstance(outcome, BaseException), f"thread {label} raised: {outcome!r}"

    db_session.expire_all()
    journals = (
        db_session.execute(sa.select(Journal).where(Journal.journaler_person_id == person_id))
        .scalars()
        .all()
    )
    assert len(journals) == 2, (
        "expected the confirmed race to produce two journals for one person; if this now "
        "fails with 1, a uniqueness guard was added and this test (and the handoff risk note) "
        "should be updated to assert AlreadyWritesError instead"
    )
