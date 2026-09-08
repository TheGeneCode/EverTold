"""`POST /admin/people/{person_id}/journal`: give somebody who already exists a journal of
their own — the Steward who also writes.
"""

import threading
from datetime import timedelta

import pytest
import sqlalchemy as sa
from factories import login_as, make_grant, make_journal, make_link, make_person, steward_client
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold import db as db_module
from evertold.models import Audience, DeviceSession, Journal, LinkToken
from evertold.models.base import utcnow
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


def test_give_journal_issues_a_claim_link_when_nobody_is_signed_in(
    client: TestClient, app_db: Session
) -> None:
    """Somebody who has never opened Evertold needs a way in, so the promotion mints one."""
    steward_client(client)
    grandma = make_person(app_db, name="Grandma")

    body = _give_journal(client, grandma.id).json()

    assert body["link"]["purpose"] == "claim"
    assert body["link"]["url"]


def test_give_journal_issues_no_link_for_somebody_already_signed_in(
    client: TestClient, app_db: Session
) -> None:
    """The signed-in Steward promoting themself is the clearest case: they are holding the
    device this link would sign in."""
    steward = steward_client(client)

    body = _give_journal(client, steward["id"]).json()

    assert body["link"] is None


def test_give_journal_issues_a_link_when_every_device_is_revoked(
    client: TestClient, app_db: Session
) -> None:
    """`has_live_device` is `revoked_at IS NULL` and nothing else. A revoked session is not a
    way in — the phone it signed in has been cut off — so the promotion must still mint a link,
    or this person is handed a journal they have no means of reaching."""
    steward_client(client)
    grandma = make_person(app_db, name="Grandma")
    app_db.add(
        DeviceSession(
            person_id=grandma.id,
            token_hash="revoked-device-hash",
            label="old phone",
            revoked_at=utcnow(),
        )
    )
    app_db.commit()

    body = _give_journal(client, grandma.id).json()

    assert body["link"] is not None
    assert body["link"]["purpose"] == "claim"


def test_give_journal_issues_no_link_when_a_live_device_sits_among_revoked_ones(
    client: TestClient, app_db: Session
) -> None:
    """`has_live_device` is `EXISTS`-shaped, not `ALL`-shaped: one live row anywhere in the
    person's device history is enough. Two revoked "old phones" plus one live device must still
    read as reachable, so no link is minted."""
    steward_client(client)
    grandma = make_person(app_db, name="Grandma")
    app_db.add_all(
        [
            DeviceSession(
                person_id=grandma.id,
                token_hash="revoked-1",
                label="old phone",
                revoked_at=utcnow(),
            ),
            DeviceSession(
                person_id=grandma.id,
                token_hash="revoked-2",
                label="older phone",
                revoked_at=utcnow(),
            ),
            DeviceSession(
                person_id=grandma.id,
                token_hash="live",
                label="current phone",
                revoked_at=None,
            ),
        ]
    )
    app_db.commit()

    body = _give_journal(client, grandma.id).json()

    assert body["link"] is None


def test_give_journal_issues_no_link_for_a_device_thats_merely_gone_quiet(
    client: TestClient, app_db: Session
) -> None:
    """The boundary the docstring calls out by name: `has_live_device` checks `revoked_at`
    only, deliberately not `sessions.py::is_expired`. A device whose `last_seen_at` is a year
    stale — well past any session window, `is_expired` would say gone — but never revoked must
    still count as live, or a Steward gets handed a needless one-time link for a person who can
    already open the app on the device sitting in their hand."""
    steward_client(client)
    grandma = make_person(app_db, name="Grandma")
    app_db.add(
        DeviceSession(
            person_id=grandma.id,
            token_hash="stale-not-revoked",
            label="quiet phone",
            last_seen_at=utcnow() - timedelta(days=400),
            revoked_at=None,
        )
    )
    app_db.commit()

    body = _give_journal(client, grandma.id).json()

    assert body["link"] is None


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
    # No link assertion here: this Steward is signed in, so `link` is now null by design.
    # Link issuance has its own two tests above; this one is about the title surviving intact.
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


def test_give_journal_sets_a_promoted_readers_landing_surface_to_their_journal(
    client: TestClient, app_db: Session
) -> None:
    """The `is_steward` guard on `give_journal`'s `default_surface` side effect is gone. The
    destination is unchanged — `landingRouteFor`'s cascade already answers "/home" for anyone
    with a journal — but the admin surface picker now reads "Their own journal" rather than
    "Work it out for them", so the family can see the choice and change it."""
    steward_client(client)
    grandpa = make_person(app_db, name="Grandpa")
    journal = make_journal(app_db, grandpa)
    grandma = make_person(app_db, name="Grandma")
    make_grant(app_db, journal, grandma)

    body = _give_journal(client, grandma.id).json()

    assert body["person"]["default_surface"] == "journal"


def test_give_journal_keeps_an_existing_surface_choice_on_promotion(
    client: TestClient, app_db: Session
) -> None:
    """The other half of the guard stays: `default_surface is None`. Somebody who was already
    given a landing surface — here a reader pinned to the family feed — keeps it when they are
    promoted. Widening the guard must not start overwriting choices a family already made."""
    steward_client(client)
    grandpa = make_person(app_db, name="Grandpa")
    journal = make_journal(app_db, grandpa)
    grandma = make_person(app_db, name="Grandma")
    make_grant(app_db, journal, grandma)
    grandma.default_surface = "feed"
    app_db.commit()

    body = _give_journal(client, grandma.id).json()

    assert body["person"]["default_surface"] == "feed"


def test_promoted_reader_holds_both_roles(client: TestClient, app_db: Session) -> None:
    """The Viewer of `plans/complete/15 - multi-role-people/`, starting a journal after years
    of reading one. Promotion adds a role rather than replacing one: they still read
    Grandpa's journal, and now write their own."""
    steward_client(client)
    grandpa = make_person(app_db, name="Grandpa")
    journal = make_journal(app_db, grandpa)
    grandma = make_person(app_db, name="Grandma")
    make_grant(app_db, journal, grandma)

    body = _give_journal(client, grandma.id).json()

    assert body["person"]["roles"] == ["journaler", "viewer"]
    journals = body["person"]["journals"]
    # Order is not asserted: `journals` comes back in whatever order the query produces (here
    # the older grant first, then the journal just created), and nothing downstream depends on
    # it — `readJournals`/`writtenJournalId` both filter by `relation`.
    assert sorted(entry["relation"] for entry in journals) == ["reads", "writes"]
    writes = next(entry for entry in journals if entry["relation"] == "writes")
    assert writes["journaler_display_name"] == "Grandma"


# --- the outstanding link a failed promotion must not burn -----------------------------------


def test_give_journal_does_not_burn_the_link_when_promotion_fails(
    client: TestClient, app_db: Session
) -> None:
    """`give_journal` runs *before* `issue_link`, so a refusal never reaches the minting step —
    and `issue_link` burns (`used_at`) every outstanding unused link of the same purpose on its
    way in. Were the order reversed, a Steward who tapped "Give them a journal" by mistake would
    silently invalidate the claim link they had already sent this person."""
    steward_client(client)
    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma)
    outstanding, _raw = make_link(app_db, grandma)
    # Read the id out before the request: after `expire_all` a deleted row would raise on
    # attribute access rather than failing the assertion below cleanly.
    outstanding_id = outstanding.id

    response = _give_journal(client, grandma.id)

    assert response.status_code == 409
    app_db.expire_all()
    links = (
        app_db.execute(select(LinkToken).where(LinkToken.person_id == grandma.id)).scalars().all()
    )
    assert [link.id for link in links] == [outstanding_id]
    assert links[0].used_at is None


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
