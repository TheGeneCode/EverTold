"""Prompt visibility: who may see a question besides the Journaler.

Public questions are shareable with Viewers; private ones are hidden from everyone but the
asker and the Journaler. All Viewer-composed asks default to public; all other creation paths
default to private.
"""

from dataclasses import dataclass

import pytest
from factories import (
    login_as,
    make_audience,
    make_grant,
    make_journal,
    make_life_fact,
    make_person,
    make_reservoir_prompt,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.models import (
    GrantRole,
    Journal,
    Person,
    Prompt,
    PromptVisibility,
    Relation,
)
from evertold.models.base import new_id
from evertold.prompts.service import compose_custom, compose_fanout, list_pile


@dataclass
class Family:
    """Mary writes; Ruth is a granted viewer; Eve is a stranger."""

    mary: Person
    ruth: Person
    eve: Person
    journal_id: str


def _family(session: Session) -> Family:
    mary = make_person(session, name="Mary")
    ruth = make_person(session, name="Ruth")
    eve = make_person(session, name="Eve")
    journal = make_journal(session, mary, title="Mary's journal")
    make_audience(session, journal, [ruth], name="family", default=True)
    make_grant(session, journal, ruth, role=GrantRole.viewer)
    return Family(mary=mary, ruth=ruth, eve=eve, journal_id=journal.id)


def _journal(session: Session, journal_id: str) -> Journal:
    journal = session.get(Journal, journal_id)
    assert journal is not None
    return journal


# --- REST ask endpoint ------------------------------------------------------------------


def test_ask_defaults_to_public(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = client.post(
        f"/api/journals/{fam.journal_id}/asks", json={"text": "What was your first job?"}
    )

    assert response.status_code == 201
    body = response.json()
    assert body["visibility"] == "public"
    app_db.expire_all()
    prompt = app_db.get(Prompt, body["id"])
    assert prompt is not None
    assert prompt.visibility is PromptVisibility.public


def test_ask_accepts_private(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = client.post(
        f"/api/journals/{fam.journal_id}/asks",
        json={"text": "A private question", "visibility": "private"},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["visibility"] == "private"
    app_db.expire_all()
    prompt = app_db.get(Prompt, body["id"])
    assert prompt is not None
    assert prompt.visibility is PromptVisibility.private


def test_ask_rejects_unknown_visibility(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = client.post(
        f"/api/journals/{fam.journal_id}/asks",
        json={"text": "What happened then?", "visibility": "everyone"},
    )

    assert response.status_code == 422
    assert list_pile(app_db, fam.journal_id) == []


# --- Draw path ------------------------------------------------------------------


def test_reservoir_draw_is_private(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    make_reservoir_prompt(app_db)
    login_as(client, app_db, fam.mary)

    response = client.post(f"/api/journals/{fam.journal_id}/prompts/draw", json={"shuffle": False})

    assert response.status_code == 200
    body = response.json()
    assert body["visibility"] == "private"


# --- Service-level composition paths (db_session) ------------------------------------------


def test_compose_custom_is_private(db_session: Session) -> None:
    journaler = make_person(db_session, name="Mary")
    journal = make_journal(db_session, journaler)

    prompt = compose_custom(
        db_session,
        journaler.id,
        journal.id,
        text="A custom question?",
        author_person_id=journaler.id,
    )

    assert prompt.visibility is PromptVisibility.private


def test_fanout_children_are_private(db_session: Session) -> None:
    journaler = make_person(db_session, name="Mary")
    journal = make_journal(db_session, journaler)

    make_life_fact(db_session, journal, name="Alice", relation=Relation.sibling)
    make_life_fact(db_session, journal, name="Bob", relation=Relation.sibling)

    prompts = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text="A memory of {each sibling}?",
        author_person_id=journaler.id,
    )

    parent, *children = prompts
    assert parent.visibility is PromptVisibility.private
    for child in children:
        assert child.visibility is PromptVisibility.private


# --- Sync push ops ------------------------------------------------------------------


def test_sync_create_op_defaults_public(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    op = {
        "op_id": new_id(),
        "entity": "prompt",
        "action": "create",
        "entity_id": new_id(),
        "payload": {"journal_id": fam.journal_id, "text": "A sync question?"},
    }
    response = client.post("/api/sync/push", json={"ops": [op]})

    assert response.status_code == 200
    results = response.json()["results"]
    assert len(results) == 1
    assert results[0]["status"] == "applied"
    assert results[0]["prompt"]["visibility"] == "public"


def test_sync_create_op_honours_private(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    op = {
        "op_id": new_id(),
        "entity": "prompt",
        "action": "create",
        "entity_id": new_id(),
        "payload": {
            "journal_id": fam.journal_id,
            "text": "A private sync question?",
            "visibility": "private",
        },
    }
    response = client.post("/api/sync/push", json={"ops": [op]})

    assert response.status_code == 200
    results = response.json()["results"]
    assert len(results) == 1
    assert results[0]["status"] == "applied"
    assert results[0]["prompt"]["visibility"] == "private"


def test_sync_create_op_rejects_garbage(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    entity_id = new_id()
    op = {
        "op_id": new_id(),
        "entity": "prompt",
        "action": "create",
        "entity_id": entity_id,
        "payload": {
            "journal_id": fam.journal_id,
            "text": "A bad sync question?",
            "visibility": "sideways",
        },
    }
    response = client.post("/api/sync/push", json={"ops": [op]})

    assert response.status_code == 200
    results = response.json()["results"]
    assert len(results) == 1
    assert results[0]["status"] == "rejected"
    assert results[0]["detail"] == "We couldn't read that question."
    app_db.expire_all()
    assert app_db.get(Prompt, entity_id) is None


@pytest.mark.parametrize(
    "raw_visibility",
    [None, "", "Public", "PRIVATE", " public", "public ", 123, True, 1.5],
    ids=[
        "json-null",
        "empty-string",
        "capitalized-public",
        "capitalized-private",
        "leading-space",
        "trailing-space",
        "int",
        "bool",
        "float",
    ],
)
def test_sync_create_op_rejects_hashable_wrong_type_visibility(
    client: TestClient, app_db: Session, raw_visibility: object
) -> None:
    """Every hashable-but-wrong JSON shape for `visibility` (a `dict[str, Any]` payload accepts
    any JSON scalar) must clear `_apply_prompt_op`'s `raw_visibility not in {member.value for
    member in PromptVisibility}` membership check safely and reject cleanly with no partial
    write — handoff-flagged risk area, item 6. A JSON `null` becomes Python `None`, which is
    hashable and simply isn't a member, so it takes the same clean path as any other wrong
    string; this pins that explicitly rather than leaving it merely "should already work"."""
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    entity_id = new_id()
    op = {
        "op_id": new_id(),
        "entity": "prompt",
        "action": "create",
        "entity_id": entity_id,
        "payload": {
            "journal_id": fam.journal_id,
            "text": "A bad sync question?",
            "visibility": raw_visibility,
        },
    }
    response = client.post("/api/sync/push", json={"ops": [op]})

    assert response.status_code == 200
    results = response.json()["results"]
    assert len(results) == 1
    assert results[0]["status"] == "rejected"
    assert results[0]["detail"] == "We couldn't read that question."
    app_db.expire_all()
    assert app_db.get(Prompt, entity_id) is None


@pytest.mark.parametrize(
    "raw_visibility",
    [[], ["public"], {}, {"public": True}],
    ids=["list", "list-of-str", "dict", "dict-nonempty"],
)
def test_sync_create_op_rejects_unhashable_visibility(
    client: TestClient, app_db: Session, raw_visibility: object
) -> None:
    """A JSON array or object for `visibility` is legal JSON for the free-form sync
    `payload: dict[str, Any]`. `_apply_prompt_op` guards with `isinstance(raw_visibility, str)`
    *before* the `{member.value for member in PromptVisibility}` membership check specifically
    so an unhashable value (a list/dict) cannot reach that `in` check at all — which would
    otherwise raise a bare `TypeError` that escapes `push()`'s per-op
    `try/except (*_REJECTABLE, OpPayloadError)` guard and poisons the rest of the batch (see
    `test_sync_create_op_unhashable_visibility_does_not_poison_the_rest_of_the_batch` below).
    Must reject cleanly, same as any other malformed payload."""
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    entity_id = new_id()
    op = {
        "op_id": new_id(),
        "entity": "prompt",
        "action": "create",
        "entity_id": entity_id,
        "payload": {
            "journal_id": fam.journal_id,
            "text": "A bad sync question?",
            "visibility": raw_visibility,
        },
    }
    response = client.post("/api/sync/push", json={"ops": [op]})

    assert response.status_code == 200
    results = response.json()["results"]
    assert len(results) == 1
    assert results[0]["status"] == "rejected"
    assert results[0]["detail"] == "We couldn't read that question."
    app_db.expire_all()
    assert app_db.get(Prompt, entity_id) is None


def test_sync_create_op_unhashable_visibility_does_not_poison_the_rest_of_the_batch(
    client: TestClient, app_db: Session
) -> None:
    """A second, well-formed op queued after one with an unhashable `visibility` must still be
    applied — `push()`'s per-op isolation (see its own docstring) must hold even for this
    payload shape, which previously escaped it as an uncaught `TypeError`."""
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    poisoned_id = new_id()
    good_id = new_id()
    ops = [
        {
            "op_id": new_id(),
            "entity": "prompt",
            "action": "create",
            "entity_id": poisoned_id,
            "payload": {
                "journal_id": fam.journal_id,
                "text": "A bad sync question?",
                "visibility": [],
            },
        },
        {
            "op_id": new_id(),
            "entity": "prompt",
            "action": "create",
            "entity_id": good_id,
            "payload": {"journal_id": fam.journal_id, "text": "A perfectly good question?"},
        },
    ]

    response = client.post("/api/sync/push", json={"ops": ops})

    assert response.status_code == 200
    results = response.json()["results"]
    assert len(results) == 2
    assert results[0]["status"] == "rejected"
    assert results[1]["status"] == "applied"
    app_db.expire_all()
    assert app_db.get(Prompt, poisoned_id) is None
    good_prompt = app_db.get(Prompt, good_id)
    assert good_prompt is not None
    assert good_prompt.visibility is PromptVisibility.public
