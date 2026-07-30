"""Journaler prompt endpoints and the Steward cadence PATCH.

App-backed (`client` + `app_db`), so the reservoir is seeded by the lifespan and a draw finds
real questions. `login_as` puts a device session on the cookie jar; `steward_client` bootstraps
and signs in the family's Steward.
"""

import pytest
from factories import (
    login_as,
    make_grant,
    make_journal,
    make_life_fact,
    make_person,
    make_prompt,
    steward_client,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.models import Prompt, PromptState, Relation, utcnow

SIBLING_TEMPLATE = "A memory of {each sibling}?"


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


# --- fan-out preview and queue --------------------------------------------------------
#
# Online-only by design (see `api/prompts.py`'s module docstring): a fan-out expands against
# the journal's life facts as they stand right now, so there is no offline outbox verb here.


def _journal_with_siblings(
    app_db: Session, names: tuple[str, ...] = ("Ada", "Bram", "Cleo", "Dov")
) -> tuple[object, object]:
    journaler = make_person(app_db, name="Rosa")
    journal = make_journal(app_db, journaler)
    for offset, name in enumerate(names):
        make_life_fact(
            app_db, journal, name=name, relation=Relation.sibling, birth_year=1930 + offset
        )
    return journaler, journal


def test_api_journaler_preview_returns_count(client: TestClient, app_db: Session) -> None:
    journaler, journal = _journal_with_siblings(app_db)
    login_as(client, app_db, journaler)

    response = client.post(
        f"/api/journals/{journal.id}/prompts/preview", json={"template_text": SIBLING_TEMPLATE}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["is_fanout"] is True
    assert body["count"] == 4
    assert body["relation"] == "sibling"
    assert [one["fact_name"] for one in body["instances"]] == ["Ada", "Bram", "Cleo", "Dov"]
    # A preview writes nothing — no rows landed in the journal at all.
    assert app_db.query(Prompt).filter(Prompt.journal_id == journal.id).count() == 0


def test_api_journaler_preview_404_for_stranger(client: TestClient, app_db: Session) -> None:
    # Same oracle rule as `today`: a stranger must not learn a real journal id from the
    # difference between a 404 and a preview.
    _, journal = _journal_with_siblings(app_db)
    stranger = make_person(app_db, name="Nosy")
    login_as(client, app_db, stranger)

    response = client.post(
        f"/api/journals/{journal.id}/prompts/preview", json={"template_text": SIBLING_TEMPLATE}
    )

    assert response.status_code == 404


def test_api_journaler_fanout_returns_201(client: TestClient, app_db: Session) -> None:
    journaler, journal = _journal_with_siblings(app_db)
    login_as(client, app_db, journaler)

    response = client.post(
        f"/api/journals/{journal.id}/prompts/fanout", json={"template_text": SIBLING_TEMPLATE}
    )

    assert response.status_code == 201
    body = response.json()
    assert body["parent"] is not None
    assert body["parent"]["state"] == "template"
    assert len(body["prompts"]) == 4
    assert [one["rendered_text"] for one in body["prompts"]] == [
        f"A memory of {name}?" for name in ("Ada", "Bram", "Cleo", "Dov")
    ]
    # The fan-out provenance now travels on the wire, so a client mirror can group them.
    assert all(one["parent_prompt_id"] == body["parent"]["id"] for one in body["prompts"])
    assert all(one["source_fact_id"] is not None for one in body["prompts"])


def test_api_journaler_fanout_of_plain_text_has_no_parent(
    client: TestClient, app_db: Session
) -> None:
    """The composer calls one endpoint regardless of what was typed; a plain question comes
    back as a single prompt with `parent` null rather than an error."""
    journaler, journal = _journal_with_siblings(app_db)
    login_as(client, app_db, journaler)

    response = client.post(
        f"/api/journals/{journal.id}/prompts/fanout",
        json={"template_text": "What was 1972 like?"},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["parent"] is None
    assert len(body["prompts"]) == 1
    assert body["prompts"][0]["state"] == "pile"


def test_api_journaler_fanout_empty_collection_is_409(client: TestClient, app_db: Session) -> None:
    journaler, journal = _journal_with_siblings(app_db, names=())
    login_as(client, app_db, journaler)

    response = client.post(
        f"/api/journals/{journal.id}/prompts/fanout", json={"template_text": SIBLING_TEMPLATE}
    )

    assert response.status_code == 409
    # Kind plain-language copy, per docs/UX-PRINCIPLES.md — no jargon, and it says what to do.
    assert "add them first" in response.json()["detail"]


def test_api_journaler_fanout_404_for_stranger(client: TestClient, app_db: Session) -> None:
    _, journal = _journal_with_siblings(app_db)
    stranger = make_person(app_db, name="Nosy")
    login_as(client, app_db, stranger)

    response = client.post(
        f"/api/journals/{journal.id}/prompts/fanout", json={"template_text": SIBLING_TEMPLATE}
    )

    assert response.status_code == 404


@pytest.mark.parametrize("path", ["preview", "fanout"])
def test_api_preview_rejects_blank_template(client: TestClient, app_db: Session, path: str) -> None:
    journaler, journal = _journal_with_siblings(app_db)
    login_as(client, app_db, journaler)

    blank = client.post(f"/api/journals/{journal.id}/prompts/{path}", json={"template_text": "   "})
    empty = client.post(f"/api/journals/{journal.id}/prompts/{path}", json={"template_text": ""})

    assert blank.status_code == 422
    assert empty.status_code == 422


@pytest.mark.parametrize("path", ["preview", "fanout"])
def test_api_preview_rejects_overlong_template(
    client: TestClient, app_db: Session, path: str
) -> None:
    journaler, journal = _journal_with_siblings(app_db)
    login_as(client, app_db, journaler)

    over = client.post(
        f"/api/journals/{journal.id}/prompts/{path}", json={"template_text": "q" * 281}
    )
    at_cap = client.post(
        f"/api/journals/{journal.id}/prompts/{path}", json={"template_text": "q" * 280}
    )

    assert over.status_code == 422
    # The 280 boundary itself must not be refused, or a future `>=` typo would ship unseen.
    assert at_cap.status_code in (200, 201)


def test_api_fanout_child_text_can_exceed_the_280_char_template_cap(
    client: TestClient, app_db: Session
) -> None:
    """`FanoutComposeIn.template_text` is bounded to 280 characters (`_strip_required_text`),
    but a child's `rendered_text` column is an unbounded `Text` -- substituting a long member
    name into a template near the cap produces a rendered question far past 280 characters.
    Intentional per the plan doc, but previously untested end to end through the API."""
    long_name = "A" * 250
    journaler, journal = _journal_with_siblings(app_db, names=(long_name,))
    login_as(client, app_db, journaler)
    template = "Tell me the whole story about {each sibling}, from the very beginning to the end?"
    assert len(template) <= 280

    response = client.post(
        f"/api/journals/{journal.id}/prompts/fanout", json={"template_text": template}
    )

    assert response.status_code == 201
    rendered = response.json()["prompts"][0]["rendered_text"]
    assert len(rendered) > 280
    assert long_name in rendered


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
