"""Sync pull/push for life facts: the three-way rev-merged pull, the fact push verb set, and
the payload/authority guards — the fact twin of `test_sync_prompts.py` (phase-04)."""

from dataclasses import dataclass

import pytest
from factories import (
    login_as,
    make_grant,
    make_journal,
    make_life_fact,
    make_person,
    make_prompt,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.models import Journal, LifeFactStatus, Person, PromptSource
from evertold.models.base import new_id


@dataclass
class Fixture:
    journaler: Person
    journal: Journal


@pytest.fixture
def owned(client: TestClient, app_db: Session) -> Fixture:
    """A journaler signed in on `client`, with one journal."""
    journaler = make_person(app_db, name="journaler")
    journal = make_journal(app_db, journaler)
    login_as(client, app_db, journaler)
    return Fixture(journaler=journaler, journal=journal)


def _create_entry(client: TestClient, journal_id: str, **body: object) -> dict:
    response = client.post(f"/api/journals/{journal_id}/entries", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _pull(client: TestClient, **body: object) -> dict:
    response = client.post("/api/sync/pull", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _op(entity: str, action: str, entity_id: str, **extra: object) -> dict:
    """One push op with a fresh idempotency key unless the test pins its own."""
    return {"op_id": new_id(), "entity": entity, "action": action, "entity_id": entity_id, **extra}


def _push(client: TestClient, *ops: dict) -> list[dict]:
    response = client.post("/api/sync/push", json={"ops": list(ops)})
    assert response.status_code == 200, response.text
    return response.json()["results"]


def _create_payload(journal_id: str, **extra: object) -> dict:
    return {"journal_id": journal_id, "kind": "person", "name": "Ruth", **extra}


# --------------------------------------------------------------------------- pull


def test_pull_includes_facts(client: TestClient, app_db: Session, owned: Fixture) -> None:
    fact = make_life_fact(app_db, owned.journal, name="Ruth")

    page = _pull(client, cursor=0)

    assert [row["id"] for row in page["facts"]] == [fact.id]
    assert page["new_cursor"] == fact.rev


def test_pull_merges_three_entities_by_rev(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Written entry -> prompt -> fact, so their revs strictly increase in that order. With
    `limit=2` the page must hold the two lowest across *all three* tables (entry, prompt) and
    pin the cursor to the last returned row — never to the cut fact."""
    entry = _create_entry(client, owned.journal.id, body="one")
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)
    fact = make_life_fact(app_db, owned.journal, name="Ruth")

    page = _pull(client, cursor=0, limit=2)

    assert {row["id"] for row in page["entries"]} == {entry["id"]}
    assert {row["id"] for row in page["prompts"]} == {prompt.id}
    assert page["facts"] == []
    assert page["has_more"] is True
    assert page["new_cursor"] == prompt.rev
    assert page["new_cursor"] < fact.rev


def test_pull_never_advances_past_a_cut_row(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    created = {make_life_fact(app_db, owned.journal, name=f"F{n}").id for n in range(5)}

    seen: set[str] = set()
    cursor = 0
    for _ in range(20):  # bounded so a paging bug fails the test instead of hanging it
        page = _pull(client, cursor=cursor, limit=3)
        seen.update(row["id"] for row in page["facts"])
        cursor = page["new_cursor"]
        if not page["has_more"]:
            break

    assert seen == created


def test_pull_tombstones_trashed_facts(client: TestClient, app_db: Session, owned: Fixture) -> None:
    fact = make_life_fact(app_db, owned.journal, name="Ruth")
    [result] = _push(client, _op("fact", "trash", fact.id))
    assert result["status"] == "applied"

    page = _pull(client, cursor=0)

    assert page["facts"] == []
    assert [row["id"] for row in page["fact_tombstones"]] == [fact.id]


def test_pull_sends_suggestions_live(client: TestClient, app_db: Session, owned: Fixture) -> None:
    viewer = make_person(app_db, name="viewer")
    fact = make_life_fact(
        app_db, owned.journal, name="Ruth", status=LifeFactStatus.suggested, suggested_by=viewer
    )

    page = _pull(client, cursor=0)

    assert [row["id"] for row in page["facts"]] == [fact.id]
    assert page["facts"][0]["status"] == "suggested"
    assert page["fact_tombstones"] == []


def test_pull_excludes_other_journals_facts(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    stranger = make_person(app_db, name="stranger")
    stranger_journal = make_journal(app_db, stranger)
    make_life_fact(app_db, stranger_journal, name="theirs")
    mine = make_life_fact(app_db, owned.journal, name="mine")

    page = _pull(client, cursor=0)

    assert [row["id"] for row in page["facts"]] == [mine.id]


# --------------------------------------------------------------------------- push: create


def test_push_create_fact_applies(client: TestClient, app_db: Session, owned: Fixture) -> None:
    fact_id = new_id()

    [result] = _push(
        client, _op("fact", "create", fact_id, payload=_create_payload(owned.journal.id))
    )

    assert result["status"] == "applied"
    assert result["fact"]["id"] == fact_id
    assert result["fact"]["name"] == "Ruth"
    assert [row["id"] for row in _pull(client, cursor=0)["facts"]] == [fact_id]


def test_push_create_fact_replay_is_duplicate(client: TestClient, owned: Fixture) -> None:
    fact_id = new_id()
    op = _op("fact", "create", fact_id, payload=_create_payload(owned.journal.id))

    [first] = _push(client, op)
    [second] = _push(client, op)

    assert first["status"] == "applied"
    assert second["status"] == "duplicate"
    assert second["fact"]["id"] == fact_id


def test_push_create_fact_with_existing_id_is_duplicate(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    existing = make_life_fact(app_db, owned.journal, name="already here")

    [result] = _push(
        client, _op("fact", "create", existing.id, payload=_create_payload(owned.journal.id))
    )

    assert result["status"] == "duplicate"
    assert result["fact"]["id"] == existing.id
    assert result["fact"]["name"] == "already here"


def test_push_create_fact_with_foreign_id_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    stranger = make_person(app_db, name="stranger")
    stranger_journal = make_journal(app_db, stranger)
    theirs = make_life_fact(app_db, stranger_journal, name="theirs")

    [result] = _push(
        client, _op("fact", "create", theirs.id, payload=_create_payload(owned.journal.id))
    )

    assert result["status"] == "rejected"
    # No leak: the foreign fact is untouched and its name never surfaces.
    app_db.rollback()
    app_db.refresh(theirs)
    assert theirs.name == "theirs"


# --------------------------------------------------------------------------- push: mutate


def test_push_update_fact_applies(client: TestClient, app_db: Session, owned: Fixture) -> None:
    fact = make_life_fact(app_db, owned.journal, name="Ruth")

    [result] = _push(client, _op("fact", "update", fact.id, payload={"name": "Ruth Ann"}))

    assert result["status"] == "applied"
    assert result["fact"]["name"] == "Ruth Ann"
    assert result["fact"]["rev"] > fact.rev


def test_push_trash_then_restore_fact(client: TestClient, app_db: Session, owned: Fixture) -> None:
    fact = make_life_fact(app_db, owned.journal, name="Ruth")

    [trashed] = _push(client, _op("fact", "trash", fact.id))
    [restored] = _push(client, _op("fact", "restore", fact.id))

    assert trashed["status"] == "applied"
    assert trashed["fact"]["deleted_at"] is not None
    assert restored["status"] == "applied"
    assert restored["fact"]["deleted_at"] is None


def test_push_confirm_fact(client: TestClient, app_db: Session, owned: Fixture) -> None:
    viewer = make_person(app_db, name="viewer")
    fact = make_life_fact(
        app_db, owned.journal, name="Ruth", status=LifeFactStatus.suggested, suggested_by=viewer
    )

    [result] = _push(client, _op("fact", "confirm", fact.id))

    assert result["status"] == "applied"
    assert result["fact"]["status"] == "confirmed"


# --------------------------------------------------------------------------- push: guards


def test_push_illegal_fact_action_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """`publish` is a legal *action* literal (entries use it) but not a legal fact verb, so it
    is rejected at apply — and must not take the sibling op down with it."""
    fact = make_life_fact(app_db, owned.journal, name="Ruth")

    results = _push(
        client,
        _op("fact", "publish", fact.id),
        _op("fact", "update", fact.id, payload={"name": "still works"}),
    )

    assert results[0]["status"] == "rejected"
    assert results[1]["status"] == "applied"
    assert results[1]["fact"]["name"] == "still works"


def test_push_fact_rejects_boolean_year(client: TestClient, owned: Fixture) -> None:
    """`isinstance(True, int)` is `True` in Python — the year guard rejects a JSON boolean so
    `true` is never silently stored as the year 1."""
    [result] = _push(
        client,
        _op(
            "fact",
            "create",
            new_id(),
            payload=_create_payload(owned.journal.id, birth_year=True),
        ),
    )

    assert result["status"] == "rejected"


def test_push_fact_by_non_journaler_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    login_as(client, app_db, viewer)

    [result] = _push(
        client, _op("fact", "create", new_id(), payload=_create_payload(owned.journal.id))
    )

    assert result["status"] == "rejected"


def test_push_mixed_batch_isolates_failures(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """One batch spanning all three entities: a rejected fact op sits between a good entry
    create and a good prompt create, and neither neighbour is affected."""
    entry_id, fact_id, prompt_id = new_id(), new_id(), new_id()

    results = _push(
        client,
        _op("entry", "create", entry_id, payload={"journal_id": owned.journal.id, "body": "e"}),
        _op("fact", "create", fact_id, payload=_create_payload(owned.journal.id, birth_year=True)),
        _op(
            "prompt",
            "create",
            prompt_id,
            payload={"journal_id": owned.journal.id, "text": "A question?"},
        ),
    )

    assert [result["status"] for result in results] == ["applied", "rejected", "applied"]
    assert results[0]["entry"]["id"] == entry_id
    assert results[2]["prompt"]["id"] == prompt_id
