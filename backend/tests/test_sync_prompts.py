"""Sync pull/push for prompts: the rev-merged pull, prompt push verbs, and the atomic
entry-create -> prompt-answered link (prompt-system-phase-04; D7/D8 in the strategy doc)."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from factories import (
    login_as,
    make_audience,
    make_grant,
    make_journal,
    make_person,
    make_prompt,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.models import Journal, Person, PromptSource, PromptState, utcnow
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


# --------------------------------------------------------------------------- pull


def test_pull_merges_entry_and_prompt_by_rev(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    first_entry = _create_entry(client, owned.journal.id, body="one")
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)
    second_entry = _create_entry(client, owned.journal.id, body="two")

    page = _pull(client, cursor=0)

    assert {row["id"] for row in page["entries"]} == {first_entry["id"], second_entry["id"]}
    assert {row["id"] for row in page["prompts"]} == {prompt.id}
    assert page["new_cursor"] == max(first_entry["rev"], prompt.rev, second_entry["rev"])

    merged = sorted(
        [("entry", row["id"], row["rev"]) for row in page["entries"]]
        + [("prompt", row["id"], row["rev"]) for row in page["prompts"]],
        key=lambda row: row[2],
    )
    assert [row[1] for row in merged] == [first_entry["id"], prompt.id, second_entry["id"]]


def test_pull_cursor_never_skips(client: TestClient, app_db: Session, owned: Fixture) -> None:
    created_entries = {
        _create_entry(client, owned.journal.id, body=f"e{n}")["id"] for n in range(3)
    }
    created_prompts = {
        make_prompt(app_db, owned.journal, source=PromptSource.custom, template_text=f"q{n}").id
        for n in range(3)
    }

    seen_entries: set[str] = set()
    seen_prompts: set[str] = set()
    cursor = 0
    for _ in range(20):  # bounded so a paging bug fails the test instead of hanging it
        page = _pull(client, cursor=cursor, limit=2)
        seen_entries.update(row["id"] for row in page["entries"])
        seen_prompts.update(row["id"] for row in page["prompts"])
        cursor = page["new_cursor"]
        if not page["has_more"]:
            break

    assert seen_entries == created_entries
    assert seen_prompts == created_prompts


def test_pull_prompts_journaler_only(client: TestClient, app_db: Session, owned: Fixture) -> None:
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="family", default=True)
    entry = _create_entry(client, owned.journal.id, body="shared")
    client.post(f"/api/entries/{entry['id']}/publish")
    make_prompt(app_db, owned.journal, source=PromptSource.custom)

    login_as(client, app_db, viewer)
    page = _pull(client, cursor=0)

    assert [row["id"] for row in page["entries"]] == [entry["id"]]
    assert page["prompts"] == []
    assert page["prompt_tombstones"] == []


def test_pull_retired_prompt_tombstoned(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)
    caught_up = _pull(client, cursor=0)
    assert [row["id"] for row in caught_up["prompts"]] == [prompt.id]

    [result] = _push(client, _op("prompt", "retire", prompt.id))
    assert result["status"] == "applied"

    page = _pull(client, cursor=caught_up["new_cursor"])

    assert page["prompts"] == []
    assert [row["id"] for row in page["prompt_tombstones"]] == [prompt.id]


# --------------------------------------------------------------------------- push


def test_push_prompt_skip_applied(client: TestClient, app_db: Session, owned: Fixture) -> None:
    prompt = make_prompt(
        app_db,
        owned.journal,
        source=PromptSource.custom,
        state=PromptState.offered,
        offered_at=utcnow(),
    )

    [result] = _push(client, _op("prompt", "skip", prompt.id))

    assert result["status"] == "applied"
    assert result["prompt"]["state"] == "skipped"


def test_push_prompt_compose_creates(client: TestClient, owned: Fixture) -> None:
    prompt_id = new_id()
    payload = {"journal_id": owned.journal.id, "text": "What was your first car?"}

    [first] = _push(client, _op("prompt", "create", prompt_id, payload=payload))

    assert first["status"] == "applied"
    assert first["prompt"]["id"] == prompt_id
    assert first["prompt"]["source"] == "custom"
    assert first["prompt"]["state"] == "pile"

    [second] = _push(client, _op("prompt", "create", prompt_id, payload=payload))

    assert second["status"] == "duplicate"
    assert second["prompt"]["id"] == prompt_id


def test_push_prompt_snooze(client: TestClient, app_db: Session, owned: Fixture) -> None:
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)
    future = (utcnow() + timedelta(days=1)).isoformat()

    [result] = _push(client, _op("prompt", "snooze", prompt.id, payload={"snooze_until": future}))

    assert result["status"] == "applied"
    assert result["prompt"]["state"] == "snoozed"


@pytest.mark.parametrize(
    "bad_value",
    [
        datetime(2020, 1, 1, tzinfo=UTC).isoformat(),
        datetime(2099, 1, 1).isoformat(),  # naive
        "not-a-time",
    ],
    ids=["past", "naive", "unparseable"],
)
def test_push_prompt_snooze_bad_value_is_rejected(
    client: TestClient, app_db: Session, owned: Fixture, bad_value: str
) -> None:
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)

    [result] = _push(
        client, _op("prompt", "snooze", prompt.id, payload={"snooze_until": bad_value})
    )

    assert result["status"] == "rejected"


def test_answer_via_entry_create_marks_prompt(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    prompt = make_prompt(
        app_db,
        owned.journal,
        source=PromptSource.custom,
        state=PromptState.offered,
        offered_at=utcnow(),
    )
    rev_before = prompt.rev
    entry_id = new_id()

    [result] = _push(
        client,
        _op(
            "entry",
            "create",
            entry_id,
            payload={
                "journal_id": owned.journal.id,
                "body": "the answer",
                "answered_prompt_id": prompt.id,
            },
        ),
    )

    assert result["status"] == "applied"
    assert result["entry"]["answered_prompt_id"] == prompt.id
    app_db.rollback()
    app_db.refresh(prompt)
    assert prompt.state == PromptState.answered
    # `rev` is one global counter (ARCHITECTURE.md), so the entry insert and the prompt
    # update in this one flush each draw their own distinct value from it — "one rev each",
    # not "the prompt's rev increases by exactly one".
    assert prompt.rev > rev_before
    assert prompt.rev != result["entry"]["rev"]


def test_answer_wrong_journal_rejected(client: TestClient, app_db: Session, owned: Fixture) -> None:
    stranger = make_person(app_db, name="stranger")
    stranger_journal = make_journal(app_db, stranger)
    foreign_prompt = make_prompt(app_db, stranger_journal, source=PromptSource.custom)
    entry_id = new_id()

    [result] = _push(
        client,
        _op(
            "entry",
            "create",
            entry_id,
            payload={
                "journal_id": owned.journal.id,
                "body": "not this journal's question",
                "answered_prompt_id": foreign_prompt.id,
            },
        ),
    )

    assert result["status"] == "rejected"
    assert client.get(f"/api/entries/{entry_id}").status_code == 404
    app_db.rollback()
    app_db.refresh(foreign_prompt)
    assert foreign_prompt.state != PromptState.answered


def test_prompt_op_illegal_pairing_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)
    entry = _create_entry(client, owned.journal.id, body="neighbour")

    results = _push(
        client,
        _op("prompt", "publish", prompt.id),
        _op("entry", "update", entry["id"], payload={"body": "still works"}),
    )

    assert results[0]["status"] == "rejected"
    assert results[1]["status"] == "applied"
    assert results[1]["entry"]["body"] == "still works"


def test_prompt_op_idempotent_replay(client: TestClient, app_db: Session, owned: Fixture) -> None:
    prompt = make_prompt(
        app_db,
        owned.journal,
        source=PromptSource.custom,
        state=PromptState.offered,
        offered_at=utcnow(),
    )
    op = _op("prompt", "skip", prompt.id)

    [first] = _push(client, op)
    [second] = _push(client, op)

    assert first["status"] == "applied"
    assert second["status"] == "duplicate"
    app_db.rollback()
    app_db.refresh(prompt)
    assert prompt.state == PromptState.skipped


# --------------------------------------------------------------------------- pull: merge boundary


def test_pull_kind_boundary_page_cuts_are_exact(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Every page boundary, at every limit from 1 up to the full row count, must land
    without dropping or duplicating a row — the highest-risk seam per the phase-04 handoff
    ("a merge bug silently drops a memory"), specifically exercised at the entry/prompt
    kind transition rather than the general cursor loop the phase-1 entry-only tests cover.
    """
    entry1 = _create_entry(client, owned.journal.id, body="e1")
    prompt1 = make_prompt(app_db, owned.journal, source=PromptSource.custom, template_text="p1")
    entry2 = _create_entry(client, owned.journal.id, body="e2")
    prompt2 = make_prompt(app_db, owned.journal, source=PromptSource.custom, template_text="p2")
    expected = [
        ("entry", entry1["id"]),
        ("prompt", prompt1.id),
        ("entry", entry2["id"]),
        ("prompt", prompt2.id),
    ]

    for limit in (1, 2, 3, 4):
        cursor = 0
        seen: list[tuple[int, str, str]] = []
        for _ in range(10):  # bounded so a stuck cursor fails the test instead of hanging it
            page = _pull(client, cursor=cursor, limit=limit)
            seen.extend((row["rev"], "entry", row["id"]) for row in page["entries"])
            seen.extend((row["rev"], "prompt", row["id"]) for row in page["prompts"])
            cursor = page["new_cursor"]
            if not page["has_more"]:
                break
        seen.sort()  # rev is a single global counter (unique per row), so this is total order
        assert [(kind, row_id) for _, kind, row_id in seen] == expected, f"limit={limit}"


def test_pull_empty_when_already_caught_up(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    make_prompt(app_db, owned.journal, source=PromptSource.custom)
    caught_up = _pull(client, cursor=0)

    page = _pull(client, cursor=caught_up["new_cursor"])

    assert page == {
        "entries": [],
        "prompts": [],
        "facts": [],
        "reactions": [],
        "entry_tombstones": [],
        "prompt_tombstones": [],
        "fact_tombstones": [],
        "reaction_tombstones": [],
        "new_cursor": caught_up["new_cursor"],
        "has_more": False,
        "journal_ids": [owned.journal.id],
        "resync": False,
        "resync_rev": 0,
    }


# --------------------------------------------------------------------------- push: entity guard


def test_entry_action_illegal_for_entity_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """The reverse of `test_prompt_op_illegal_pairing_rejected`: before this phase, an
    unmatched entry action fell through to whatever branch was last in the if/elif chain
    (see handoff) — this is exactly the case `_ENTRY_ACTIONS` exists to catch, and only the
    prompt-side direction had a test."""
    entry = _create_entry(client, owned.journal.id, body="not a question")

    results = _push(
        client,
        _op("entry", "skip", entry["id"]),
        _op("entry", "update", entry["id"], payload={"body": "sibling op still runs"}),
    )

    assert results[0]["status"] == "rejected"
    assert results[1]["status"] == "applied"
    assert results[1]["entry"]["body"] == "sibling op still runs"


# --------------------------------------------------------------------------- push: payload guards


def test_push_prompt_reorder_rejects_non_int_position(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)

    [result] = _push(client, _op("prompt", "reorder", prompt.id, payload={"position": "first"}))

    assert result["status"] == "rejected"


def test_push_prompt_reorder_rejects_bool_position(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """`isinstance(True, int)` is `True` in Python — the explicit `isinstance(position, bool)`
    check exists specifically to keep a JSON `true`/`false` from being silently accepted as
    position 1/0."""
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)

    [result] = _push(client, _op("prompt", "reorder", prompt.id, payload={"position": True}))

    assert result["status"] == "rejected"


def test_push_prompt_reorder_rejects_missing_position(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)

    [result] = _push(client, _op("prompt", "reorder", prompt.id))

    assert result["status"] == "rejected"


def test_push_prompt_reorder_accepts_negative_position(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """No lower-bound validation on `position` (a plain int column) — matches
    `reorder_custom`'s own unit-level boundary noted in prior prompt-service QA."""
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom, position=0)

    [result] = _push(client, _op("prompt", "reorder", prompt.id, payload={"position": -5}))

    assert result["status"] == "applied"
    assert result["prompt"]["position"] == -5


def test_push_prompt_answer_rejects_missing_entry_id(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)

    [result] = _push(client, _op("prompt", "answer", prompt.id))

    assert result["status"] == "rejected"


def test_push_prompt_answer_rejects_non_string_entry_id(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)

    [result] = _push(client, _op("prompt", "answer", prompt.id, payload={"entry_id": 12345}))

    assert result["status"] == "rejected"


def test_push_prompt_answer_accepts_any_entry_id_with_no_existence_check(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Confirmed by-design, not a bug: the direct `answer` push verb only type-checks
    `entry_id` (a str) and never looks it up — `answer_prompt`'s docstring says the real
    link is recorded on the entry's own `answered_prompt_id` by the entry-create path
    (D7); this verb exists for the state transition alone, so a bogus or nonexistent
    `entry_id` is accepted."""
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)

    [result] = _push(client, _op("prompt", "answer", prompt.id, payload={"entry_id": new_id()}))

    assert result["status"] == "applied"
    assert result["prompt"]["state"] == "answered"


def test_push_prompt_snooze_rejects_missing_payload(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)

    [result] = _push(client, _op("prompt", "snooze", prompt.id))

    assert result["status"] == "rejected"


def test_push_prompt_create_rejects_missing_journal_id(client: TestClient, owned: Fixture) -> None:
    [result] = _push(
        client, _op("prompt", "create", new_id(), payload={"text": "no journal named"})
    )

    assert result["status"] == "rejected"


def test_push_prompt_create_rejects_missing_text(client: TestClient, owned: Fixture) -> None:
    [result] = _push(
        client, _op("prompt", "create", new_id(), payload={"journal_id": owned.journal.id})
    )

    assert result["status"] == "rejected"


def test_push_prompt_create_rejects_non_string_journal_id(
    client: TestClient, owned: Fixture
) -> None:
    [result] = _push(
        client, _op("prompt", "create", new_id(), payload={"journal_id": 123, "text": "hi"})
    )

    assert result["status"] == "rejected"


def test_push_prompt_create_rejects_non_string_text(client: TestClient, owned: Fixture) -> None:
    [result] = _push(
        client,
        _op("prompt", "create", new_id(), payload={"journal_id": owned.journal.id, "text": 123}),
    )

    assert result["status"] == "rejected"


def test_push_prompt_create_rejects_journal_the_caller_does_not_write(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    stranger = make_person(app_db, name="stranger")
    stranger_journal = make_journal(app_db, stranger)

    [result] = _push(
        client,
        _op(
            "prompt",
            "create",
            new_id(),
            payload={"journal_id": stranger_journal.id, "text": "not yours"},
        ),
    )

    assert result["status"] == "rejected"


# --------------------------------------------------------------------------- push: authorization


def test_push_prompt_op_by_viewer_with_grant_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    login_as(client, app_db, viewer)

    [result] = _push(client, _op("prompt", "skip", prompt.id))

    assert result["status"] == "rejected"
    app_db.rollback()
    app_db.refresh(prompt)
    assert prompt.state != PromptState.skipped


def test_push_prompt_op_by_stranger_rejected(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)
    stranger = make_person(app_db, name="stranger")
    login_as(client, app_db, stranger)

    [result] = _push(client, _op("prompt", "skip", prompt.id))

    assert result["status"] == "rejected"


def test_push_prompt_replay_duplicate_op_id_stays_invisible_to_other_caller(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """The replay-dedup ledger keys only on `op_id`, globally, not per-caller. Confirms a
    second caller who (implausibly, since `op_id` is a client-minted UUID) reuses an
    already-ledgered id gets a clean `duplicate`/no-prompt rather than a crash or the
    journaler's prompt leaking into a stranger's response."""
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)
    op = _op("prompt", "skip", prompt.id)
    [first] = _push(client, op)
    assert first["status"] == "applied"

    stranger = make_person(app_db, name="stranger")
    login_as(client, app_db, stranger)
    [second] = _push(client, op)

    assert second["status"] == "duplicate"
    assert second["prompt"] is None


def test_push_prompt_retire_idempotent_over_two_ops(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)

    [first] = _push(client, _op("prompt", "retire", prompt.id))
    app_db.rollback()
    app_db.refresh(prompt)
    deleted_at_after_first = prompt.deleted_at

    [second] = _push(client, _op("prompt", "retire", prompt.id))

    assert first["status"] == "applied"
    assert second["status"] == "applied"
    app_db.rollback()
    app_db.refresh(prompt)
    assert prompt.deleted_at == deleted_at_after_first


# --------------------------------------------------------------------------- answered_prompt_id


def test_answer_via_entry_create_nonexistent_prompt_rejected(
    client: TestClient, owned: Fixture
) -> None:
    entry_id = new_id()

    [result] = _push(
        client,
        _op(
            "entry",
            "create",
            entry_id,
            payload={
                "journal_id": owned.journal.id,
                "body": "answers nothing real",
                "answered_prompt_id": new_id(),
            },
        ),
    )

    assert result["status"] == "rejected"
    assert client.get(f"/api/entries/{entry_id}").status_code == 404


def test_answer_via_entry_create_on_retired_prompt_keeps_the_answer(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """A trashed prompt must still be answerable through the entry-create door.

    The asker can withdraw a question (`prompts/authoring.py`) while the Journaler is
    answering it offline, and `sync/engine.ts` acks every rejected op — refusing the entry
    here would strand a memory on one device. The answer wins: the entry is created with its
    link, and the trashed prompt is marked `answered`, which also locks it against the
    asker's Undo.
    """
    prompt = make_prompt(app_db, owned.journal, source=PromptSource.custom)
    [retire_result] = _push(client, _op("prompt", "retire", prompt.id))
    assert retire_result["status"] == "applied"
    entry_id = new_id()

    [result] = _push(
        client,
        _op(
            "entry",
            "create",
            entry_id,
            payload={
                "journal_id": owned.journal.id,
                "body": "answered a trashed question",
                "answered_prompt_id": prompt.id,
            },
        ),
    )

    assert result["status"] == "applied"
    response = client.get(f"/api/entries/{entry_id}")
    assert response.status_code == 200, response.text
    assert response.json()["body"] == "answered a trashed question"
    app_db.rollback()
    app_db.refresh(prompt)
    assert prompt.deleted_at is not None
    assert prompt.state == PromptState.answered


def test_answer_via_entry_create_on_already_answered_prompt_has_no_exclusivity_guard(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """No FROM-state guard on this path either (matches the answer/skip/return_to_pile
    gap logged for the pure service in [[project_evertold_prompt_service_phase2_qa]]): a
    second, unrelated entry can claim the same already-`answered` prompt with no error."""
    prompt = make_prompt(
        app_db, owned.journal, source=PromptSource.custom, state=PromptState.answered
    )
    entry_id = new_id()

    [result] = _push(
        client,
        _op(
            "entry",
            "create",
            entry_id,
            payload={
                "journal_id": owned.journal.id,
                "body": "a second answer to the same question",
                "answered_prompt_id": prompt.id,
            },
        ),
    )

    assert result["status"] == "applied"
    assert result["entry"]["answered_prompt_id"] == prompt.id
