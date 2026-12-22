"""Sync for a Viewer's own questions: the widened prompt pull, and the outbox `create` op.

The boundary this file pins is *asymmetric*, which is why it lives apart from
`test_sync_prompts.py`: a Journaler still mirrors every prompt in journals they write, a Viewer
mirrors exactly the questions they themselves asked, and nobody mirrors a question somebody
else asked (viewer-experience-phase-04).
"""

from dataclasses import dataclass

import pytest
import sqlalchemy as sa
from factories import (
    login_as,
    make_audience,
    make_grant,
    make_journal,
    make_life_fact,
    make_person,
    make_prompt,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.models import (
    Grant,
    Journal,
    Person,
    Prompt,
    PromptSource,
    PromptState,
    PromptVisibility,
    Visibility,
)
from evertold.models.base import new_id
from evertold.prompts.actions import retire_prompt


@dataclass
class Shared:
    """Mary writes; Ruth and Eve both hold a grant; one published entry is visible to both."""

    journaler: Person
    journal: Journal
    viewer: Person
    other_viewer: Person
    entry_id: str
    private_entry_id: str


@pytest.fixture
def shared(client: TestClient, app_db: Session) -> Shared:
    journaler = make_person(app_db, name="Mary")
    journal = make_journal(app_db, journaler)
    viewer = make_person(app_db, name="Ruth")
    other_viewer = make_person(app_db, name="Eve")
    make_grant(app_db, journal, viewer)
    make_grant(app_db, journal, other_viewer)
    make_audience(app_db, journal, [viewer, other_viewer], name="family", default=True)

    login_as(client, app_db, journaler)
    shared_entry = _create_entry(client, journal.id, body="the day we moved house")
    client.post(f"/api/entries/{shared_entry['id']}/publish")
    private_entry = _create_entry(
        client, journal.id, body="just for me", visibility=Visibility.private.value
    )
    client.post(f"/api/entries/{private_entry['id']}/publish")

    return Shared(
        journaler=journaler,
        journal=journal,
        viewer=viewer,
        other_viewer=other_viewer,
        entry_id=shared_entry["id"],
        private_entry_id=private_entry["id"],
    )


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


def _ask_op(journal_id: str, text: str, **payload: object) -> dict:
    return _op(
        "prompt", "create", new_id(), payload={"journal_id": journal_id, "text": text, **payload}
    )


# --------------------------------------------------------------------------- push: create


def test_viewer_create_op_applies(client: TestClient, app_db: Session, shared: Shared) -> None:
    login_as(client, app_db, shared.viewer)
    op = _ask_op(shared.journal.id, "What was the move like?")

    [result] = _push(client, op)

    assert result["status"] == "applied"
    assert result["prompt"]["id"] == op["entity_id"]
    assert result["prompt"]["source"] == "custom"
    assert result["prompt"]["state"] == "pile"
    assert result["prompt"]["author_person_id"] == shared.viewer.id

    landed = app_db.get(Prompt, op["entity_id"])
    assert landed is not None
    assert landed.journal_id == shared.journal.id


def test_viewer_followup_op_applies(client: TestClient, app_db: Session, shared: Shared) -> None:
    login_as(client, app_db, shared.viewer)
    op = _ask_op(shared.journal.id, "Who helped?", about_entry_id=shared.entry_id)

    [result] = _push(client, op)

    assert result["status"] == "applied"
    assert result["prompt"]["source"] == "followup"
    assert result["prompt"]["about_entry_id"] == shared.entry_id


def test_viewer_followup_op_on_an_invisible_entry_is_rejected(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """A private entry is the same NotFound as a nonexistent id — never a 500, never a conflict."""
    login_as(client, app_db, shared.viewer)
    op = _ask_op(shared.journal.id, "About that?", about_entry_id=shared.private_entry_id)

    [result] = _push(client, op)

    assert result["status"] == "rejected"
    assert result["prompt"] is None
    assert app_db.get(Prompt, op["entity_id"]) is None


def test_non_string_about_entry_id_is_rejected(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """The payload is free-form JSON; a non-string must reject *this* op and no other."""
    login_as(client, app_db, shared.viewer)
    bad = _ask_op(shared.journal.id, "What happened?", about_entry_id=42)
    good = _ask_op(shared.journal.id, "And then?")

    first, second = _push(client, bad, good)

    assert first["status"] == "rejected"
    assert app_db.get(Prompt, bad["entity_id"]) is None
    assert second["status"] == "applied"


def test_stranger_create_op_is_rejected(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    stranger = make_person(app_db, name="stranger")
    login_as(client, app_db, stranger)
    op = _ask_op(shared.journal.id, "Tell me everything")

    [result] = _push(client, op)

    assert result["status"] == "rejected"
    assert app_db.get(Prompt, op["entity_id"]) is None


def test_viewer_cannot_skip_or_retire(client: TestClient, app_db: Session, shared: Shared) -> None:
    """Only `create` is a Viewer's verb; the rest fail on `_require_journaler` (no per-role set)."""
    prompt = make_prompt(app_db, shared.journal, source=PromptSource.custom)
    login_as(client, app_db, shared.viewer)

    skipped, retired = _push(
        client, _op("prompt", "skip", prompt.id), _op("prompt", "retire", prompt.id)
    )

    assert skipped["status"] == "rejected"
    assert retired["status"] == "rejected"
    app_db.rollback()
    app_db.refresh(prompt)
    assert prompt.deleted_at is None


def test_viewer_create_op_over_280_chars_is_rejected(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """Gap closure: the sync `create` op never enforced the 280-char rule the REST route does."""
    login_as(client, app_db, shared.viewer)
    bad = _ask_op(shared.journal.id, "a" * 281)
    good = _ask_op(shared.journal.id, "A short one")

    first, second = _push(client, bad, good)

    assert first["status"] == "rejected"
    assert app_db.get(Prompt, bad["entity_id"]) is None
    assert second["status"] == "applied"


def test_viewer_create_op_stores_stripped_text(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """Gap closure: matches `ViewerAskIn`'s strip, which the sync `create` op never applied."""
    login_as(client, app_db, shared.viewer)
    op = _ask_op(shared.journal.id, "  Where?  ")

    [result] = _push(client, op)

    assert result["status"] == "applied"
    assert result["prompt"]["template_text"] == "Where?"


# --------------------------------------------------------------------------- pull partition


def test_viewer_pull_returns_only_their_own_asks(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    reservoir_prompt = make_prompt(app_db, shared.journal, source=PromptSource.reservoir)
    own_prompt = make_prompt(app_db, shared.journal, source=PromptSource.custom)

    login_as(client, app_db, shared.viewer)
    ask = _ask_op(shared.journal.id, "What was the move like?")
    [result] = _push(client, ask)
    assert result["status"] == "applied"

    viewer_page = _pull(client, cursor=0)
    assert [row["id"] for row in viewer_page["prompts"]] == [ask["entity_id"]]

    login_as(client, app_db, shared.journaler)
    journaler_page = _pull(client, cursor=0)
    assert {row["id"] for row in journaler_page["prompts"]} == {
        reservoir_prompt.id,
        own_prompt.id,
        ask["entity_id"],
    }


def test_viewer_pull_excludes_another_viewers_private_ask(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """Narrowed deliberately by the public-questions phase: the old guarantee was "a Viewer
    never receives a prompt row they did not author", which now holds only for questions the
    other asker marked `private`. A `public` ask is meant to reach the family and is covered
    by `test_sync_public_prompts.py`; everything about `private` is unchanged, including that
    it arrives as neither a row nor a tombstone."""
    login_as(client, app_db, shared.other_viewer)
    eve_ask = _ask_op(
        shared.journal.id, "Eve's question", visibility=PromptVisibility.private.value
    )
    assert _push(client, eve_ask)[0]["status"] == "applied"

    login_as(client, app_db, shared.viewer)
    ruth_ask = _ask_op(shared.journal.id, "Ruth's question")
    assert _push(client, ruth_ask)[0]["status"] == "applied"

    page = _pull(client, cursor=0)

    ids = {row["id"] for row in page["prompts"]}
    assert ids == {ruth_ask["entity_id"]}
    assert eve_ask["entity_id"] not in ids
    assert eve_ask["entity_id"] not in {row["id"] for row in page["prompt_tombstones"]}


def test_journaler_pull_is_unchanged(client: TestClient, app_db: Session, shared: Shared) -> None:
    """Guard against an `or_` that widens one arm while dropping rows from the other."""
    expected = {
        make_prompt(app_db, shared.journal, source=PromptSource.reservoir).id,
        make_prompt(app_db, shared.journal, source=PromptSource.custom).id,
        make_prompt(
            app_db, shared.journal, source=PromptSource.custom, author_person_id=shared.viewer.id
        ).id,
    }

    login_as(client, app_db, shared.journaler)
    page = _pull(client, cursor=0)

    assert {row["id"] for row in page["prompts"]} == expected


def test_retired_viewer_ask_tombstones_to_its_author(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    login_as(client, app_db, shared.viewer)
    ask = _ask_op(shared.journal.id, "Who helped?")
    assert _push(client, ask)[0]["status"] == "applied"
    caught_up = _pull(client, cursor=0)
    assert [row["id"] for row in caught_up["prompts"]] == [ask["entity_id"]]

    login_as(client, app_db, shared.journaler)
    assert _push(client, _op("prompt", "retire", ask["entity_id"]))[0]["status"] == "applied"

    login_as(client, app_db, shared.viewer)
    page = _pull(client, cursor=caught_up["new_cursor"])

    assert page["prompts"] == []
    assert [row["id"] for row in page["prompt_tombstones"]] == [ask["entity_id"]]


# --------------------------------------------------------------------------- replay / echo


def test_viewer_replay_echoes_their_own_ask(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """A `duplicate` with `prompt: null` is useless to the client that is retrying the op."""
    login_as(client, app_db, shared.viewer)
    ask = _ask_op(shared.journal.id, "What was the move like?")

    [first] = _push(client, ask)
    [second] = _push(client, ask)

    assert first["status"] == "applied"
    assert second["status"] == "duplicate"
    assert second["prompt"] is not None
    assert second["prompt"]["id"] == ask["entity_id"]


def test_viewer_replay_under_a_fresh_op_id_echoes_their_own_ask(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """The other replay door: the ledger row is gone, so `_apply_prompt_op` decides."""
    login_as(client, app_db, shared.viewer)
    ask = _ask_op(shared.journal.id, "What was the move like?")
    assert _push(client, ask)[0]["status"] == "applied"

    retry = dict(ask, op_id=new_id())
    [result] = _push(client, retry)

    assert result["status"] == "duplicate"
    assert result["prompt"]["id"] == ask["entity_id"]


def test_viewer_replay_of_someone_elses_prompt_id_leaks_nothing(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    other_journaler = make_person(app_db, name="Unrelated")
    other_journal = make_journal(app_db, other_journaler)
    unreachable = make_prompt(app_db, other_journal, source=PromptSource.custom)

    login_as(client, app_db, shared.viewer)
    [result] = _push(
        client,
        _op(
            "prompt",
            "create",
            unreachable.id,
            payload={"journal_id": shared.journal.id, "text": "sneaky"},
        ),
    )

    assert result["status"] == "rejected"
    assert result["prompt"] is None
    assert result["detail"] == "We couldn't save that question."


def test_viewer_cursor_does_not_skew_across_tables(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """The widened arm must page like the rest: every row seen exactly once at `limit=2`.

    `test_sync_prompts.py::test_pull_cursor_never_skips` pins this for the Journaler; a Viewer
    now has a second table in their page, so the same invariant needs its own case here.
    """
    login_as(client, app_db, shared.viewer)
    asks = set()
    for n in range(4):
        op = _ask_op(shared.journal.id, f"question {n}")
        assert _push(client, op)[0]["status"] == "applied"
        asks.add(op["entity_id"])

    seen_prompts: list[str] = []
    seen_entries: list[str] = []
    cursor = 0
    for _ in range(20):  # bounded so a paging bug fails instead of hanging
        page = _pull(client, cursor=cursor, limit=2)
        seen_prompts.extend(row["id"] for row in page["prompts"])
        seen_entries.extend(row["id"] for row in page["entries"])
        cursor = page["new_cursor"]
        if not page["has_more"]:
            break

    assert sorted(seen_prompts) == sorted(asks)
    assert seen_entries == [shared.entry_id]


# --------------------------------------------------------------------------- about_entry_id


def test_about_entry_id_empty_string_is_not_found_not_500(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """`""` is a valid `str`, so it reaches `get_entry` — confirm that path is NotFound, not 500."""
    login_as(client, app_db, shared.viewer)
    op = _ask_op(shared.journal.id, "About that?", about_entry_id="")

    [result] = _push(client, op)

    assert result["status"] == "rejected"
    assert app_db.get(Prompt, op["entity_id"]) is None


@pytest.mark.parametrize("bad_about_entry_id", [True, [], {}, 3.14])
def test_about_entry_id_non_string_json_types_rejected_without_taking_down_the_batch(
    client: TestClient, app_db: Session, shared: Shared, bad_about_entry_id: object
) -> None:
    """Every JSON scalar/collection type but `str`/`None` must reject its own op, cleanly."""
    login_as(client, app_db, shared.viewer)
    bad = _ask_op(shared.journal.id, "What happened?", about_entry_id=bad_about_entry_id)
    good = _ask_op(shared.journal.id, "And then?")

    first, second = _push(client, bad, good)

    assert first["status"] == "rejected"
    assert app_db.get(Prompt, bad["entity_id"]) is None
    assert second["status"] == "applied"


def test_about_entry_id_from_a_different_journal_is_rejected(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """`compose_viewer_prompt` explicitly refuses a cross-journal entry id (handoff risk #3)."""
    other_journaler = make_person(app_db, name="Otherjournaler")
    other_journal = make_journal(app_db, other_journaler)
    make_grant(app_db, other_journal, shared.viewer)
    login_as(client, app_db, other_journaler)
    other_entry = _create_entry(client, other_journal.id, body="a memory in the other journal")
    client.post(f"/api/entries/{other_entry['id']}/publish")

    login_as(client, app_db, shared.viewer)
    op = _ask_op(shared.journal.id, "About your day?", about_entry_id=other_entry["id"])

    [result] = _push(client, op)

    assert result["status"] == "rejected"
    assert app_db.get(Prompt, op["entity_id"]) is None


# --------------------------------------------------------------------------- fan-out wording


def test_journaler_sync_create_of_a_fanout_template_gets_the_viewer_wording(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """`_apply_prompt_op`'s `create` branch now routes every caller through `compose_question`
    (-> `compose_viewer_prompt`), not `compose_custom`. Handoff risk #4: a Journaler pushing a
    fan-out template offline used to get "use the preview to add them" and now gets the Viewer
    copy "ask about one at a time". Pinning the new wording so a future revert is visible, and
    confirming it is a clean `rejected` rather than a 500 either way.
    """
    login_as(client, app_db, shared.journaler)
    op = _ask_op(shared.journal.id, "Tell me about {each sibling}")

    [result] = _push(client, op)

    assert result["status"] == "rejected"
    assert result["detail"] == "That question asks about each person — ask about one at a time."
    assert app_db.get(Prompt, op["entity_id"]) is None


# --------------------------------------------------------------------------- template-row replay


def test_viewer_create_replay_colliding_with_a_fanout_template_row_leaks_nothing(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """`_visible_prompt_or_none`'s early return only fires when `author_person_id` matches —
    confirm a Viewer cannot use a guessed/replayed id collision to fetch a `template`
    (fan-out parent) row authored by the Journaler (handoff risk #2)."""
    template_row = make_prompt(
        app_db,
        shared.journal,
        source=PromptSource.custom,
        state=PromptState.template,
        author_person_id=shared.journaler.id,
    )

    login_as(client, app_db, shared.viewer)
    op = _op(
        "prompt",
        "create",
        template_row.id,
        payload={"journal_id": shared.journal.id, "text": "sneaky"},
    )

    [result] = _push(client, op)

    assert result["status"] == "rejected"
    assert result["prompt"] is None


# --------------------------------------------------------------------------- dual-role partitioning


def test_journaler_of_one_journal_and_asker_in_another_gets_correct_partition(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """handoff risk #1: a person who is BOTH a journaler of journal A and a grant-holder on
    journal B must mirror all of A's prompts, only their own ask in B, and never another
    asker's *private* question in B (narrowed from "another asker's question" by the
    public-questions phase — a `public` ask is meant to cross to them)."""
    person = make_person(app_db, name="Dual-role")
    own_journal = make_journal(app_db, person)
    own_prompt = make_prompt(app_db, own_journal, source=PromptSource.reservoir)
    make_grant(app_db, shared.journal, person)

    login_as(client, app_db, shared.other_viewer)
    others_ask = _ask_op(
        shared.journal.id, "Eve asks something", visibility=PromptVisibility.private.value
    )
    assert _push(client, others_ask)[0]["status"] == "applied"

    login_as(client, app_db, person)
    my_ask = _ask_op(shared.journal.id, "Dual-role asks something")
    assert _push(client, my_ask)[0]["status"] == "applied"

    page = _pull(client, cursor=0)
    ids = {row["id"] for row in page["prompts"]}

    assert own_prompt.id in ids
    assert my_ask["entity_id"] in ids
    assert others_ask["entity_id"] not in ids


# --------------------------------------------------------------------------- grant revocation


def test_revoked_grant_still_mirrors_the_askers_own_past_ask(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """Documents current behaviour (handoff risk #1): the widened `pull` arm partitions on
    `Prompt.author_person_id`, never `_reachable_journal_ids` / grant membership, so a person
    whose grant is later revoked still mirrors a question they already asked. Flagged as a
    judgment call for the team, not asserted here as either a bug or a guarantee to keep."""
    login_as(client, app_db, shared.viewer)
    ask = _ask_op(shared.journal.id, "Before the grant is revoked")
    assert _push(client, ask)[0]["status"] == "applied"

    grant = app_db.execute(
        sa.select(Grant).where(
            Grant.journal_id == shared.journal.id, Grant.person_id == shared.viewer.id
        )
    ).scalar_one()
    app_db.delete(grant)
    app_db.commit()

    page = _pull(client, cursor=0)

    assert [row["id"] for row in page["prompts"]] == [ask["entity_id"]]


def test_revoked_grant_blocks_a_new_ask(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """The write side is unambiguous: `compose_viewer_prompt` calls `_require_reader`, which
    consults the grant table directly, so a revoked grant must reject a *new* ask even though
    (per the test above) the person's earlier ask stays mirrored."""
    grant = app_db.execute(
        sa.select(Grant).where(
            Grant.journal_id == shared.journal.id, Grant.person_id == shared.viewer.id
        )
    ).scalar_one()
    app_db.delete(grant)
    app_db.commit()

    login_as(client, app_db, shared.viewer)
    op = _ask_op(shared.journal.id, "After the grant is revoked")

    [result] = _push(client, op)

    assert result["status"] == "rejected"
    assert app_db.get(Prompt, op["entity_id"]) is None


# --------------------------------------------------------------------------- asker edits


def test_viewer_update_op_applies(client: TestClient, app_db: Session, shared: Shared) -> None:
    login_as(client, app_db, shared.viewer)
    ask = _ask_op(shared.journal.id, "What was the move like?")
    assert _push(client, ask)[0]["status"] == "applied"

    [result] = _push(
        client,
        _op("prompt", "update", ask["entity_id"], payload={"text": "How did the move feel?"}),
    )

    assert result["status"] == "applied"
    assert result["prompt"]["rendered_text"] == "How did the move feel?"


def test_viewer_update_op_on_answered_is_rejected(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    prompt = make_prompt(
        app_db,
        shared.journal,
        source=PromptSource.custom,
        state=PromptState.answered,
        author_person_id=shared.viewer.id,
    )
    login_as(client, app_db, shared.viewer)

    [result] = _push(client, _op("prompt", "update", prompt.id, payload={"text": "New wording"}))

    assert result["status"] == "rejected"
    assert "answered" in result["detail"]


def test_update_op_non_string_text_rejected(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    login_as(client, app_db, shared.viewer)
    ask = _ask_op(shared.journal.id, "What was the move like?")
    assert _push(client, ask)[0]["status"] == "applied"

    bad = _op("prompt", "update", ask["entity_id"], payload={"text": 5})
    good = _ask_op(shared.journal.id, "And then?")

    first, second = _push(client, bad, good)

    assert first["status"] == "rejected"
    assert second["status"] == "applied"


def test_viewer_withdraw_op_tombstones_to_author(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    login_as(client, app_db, shared.viewer)
    ask = _ask_op(shared.journal.id, "Who helped?")
    assert _push(client, ask)[0]["status"] == "applied"
    caught_up = _pull(client, cursor=0)

    [result] = _push(
        client, _op("prompt", "withdraw", ask["entity_id"], payload={"withdrawn": True})
    )
    assert result["status"] == "applied"

    page = _pull(client, cursor=caught_up["new_cursor"])

    assert page["prompts"] == []
    assert [row["id"] for row in page["prompt_tombstones"]] == [ask["entity_id"]]


def test_withdraw_op_non_bool_rejected(client: TestClient, app_db: Session, shared: Shared) -> None:
    login_as(client, app_db, shared.viewer)
    ask = _ask_op(shared.journal.id, "What was the move like?")
    assert _push(client, ask)[0]["status"] == "applied"

    [result] = _push(
        client, _op("prompt", "withdraw", ask["entity_id"], payload={"withdrawn": "yes"})
    )

    assert result["status"] == "rejected"


def test_other_viewer_cannot_withdraw(client: TestClient, app_db: Session, shared: Shared) -> None:
    login_as(client, app_db, shared.viewer)
    ask = _ask_op(shared.journal.id, "What was the move like?")
    assert _push(client, ask)[0]["status"] == "applied"

    login_as(client, app_db, shared.other_viewer)
    [result] = _push(
        client, _op("prompt", "withdraw", ask["entity_id"], payload={"withdrawn": True})
    )

    assert result["status"] == "rejected"
    app_db.rollback()
    prompt = app_db.get(Prompt, ask["entity_id"])
    assert prompt is not None
    assert prompt.deleted_at is None


def test_sync_push_withdraw_result_is_redacted(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """The op echo carries the typed words, not the fact-rendered ones."""
    make_life_fact(app_db, shared.journal, role="self", name="Mary")
    login_as(client, app_db, shared.viewer)
    ask = _ask_op(shared.journal.id, "Tell me about {name}")
    assert _push(client, ask)[0]["status"] == "applied"

    [result] = _push(
        client, _op("prompt", "withdraw", ask["entity_id"], payload={"withdrawn": True})
    )

    assert result["status"] == "applied"
    assert result["prompt"]["rendered_text"] == result["prompt"]["template_text"]
    assert result["prompt"]["render_context"] == {}


def test_sync_withdraw_restore_of_retired_question_is_rejected(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """The asker cannot undo the Journaler's retirement through the outbox."""
    login_as(client, app_db, shared.viewer)
    ask = _ask_op(shared.journal.id, "What was the move like?")
    assert _push(client, ask)[0]["status"] == "applied"
    retire_prompt(app_db, shared.journaler.id, shared.journal.id, ask["entity_id"])

    [result] = _push(
        client, _op("prompt", "withdraw", ask["entity_id"], payload={"withdrawn": False})
    )

    assert result["status"] == "rejected"
    assert "set aside" in result["detail"]
    app_db.expire_all()
    assert app_db.get(Prompt, ask["entity_id"]).deleted_at is not None


# --------------------------------------------------------------------------- push: shared group


def _second_journal(app_db: Session, shared: Shared) -> Journal:
    """A second journal Ruth may also ask in."""
    other = make_journal(app_db, make_person(app_db, name="Grandpa"))
    make_grant(app_db, other, shared.viewer)
    make_audience(app_db, other, [shared.viewer], name="family", default=True)
    return other


def test_push_two_creates_build_group(client: TestClient, app_db: Session, shared: Shared) -> None:
    other = _second_journal(app_db, shared)
    login_as(client, app_db, shared.viewer)
    group = new_id()
    first = _ask_op(shared.journal.id, "Shared?", telling_group_id=group)
    second = _ask_op(other.id, "Shared?", telling_group_id=group)

    results = _push(client, first, second)

    assert [r["status"] for r in results] == ["applied", "applied"]
    rows = [app_db.get(Prompt, op["entity_id"]) for op in (first, second)]
    assert all(row is not None and row.telling_group_id == group for row in rows)
    assert results[0]["prompt"]["also_asked_names"] is None


def test_push_foreign_group_rejected_alone(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    group = new_id()
    make_prompt(
        app_db, shared.journal, author_person_id=shared.other_viewer.id, telling_group_id=group
    )
    login_as(client, app_db, shared.viewer)
    bad = _ask_op(shared.journal.id, "Join?", telling_group_id=group)
    good = _ask_op(shared.journal.id, "Plain")

    first, second = _push(client, bad, good)

    assert first["status"] == "rejected"
    assert second["status"] == "applied"


def test_push_non_string_group_rejected(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    login_as(client, app_db, shared.viewer)
    op = _ask_op(shared.journal.id, "Bad group", telling_group_id=5)

    [result] = _push(client, op)

    assert result["status"] == "rejected"
    assert app_db.get(Prompt, op["entity_id"]) is None
