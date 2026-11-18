"""Sync pull/push for public questions: the widened prompt arm that makes a public
question visible to any grant-holder on the journal (except when it hangs off an
invisible entry), the tombstone partition when visibility narrows or the question is
retired, and guards that the push echo and state mutations stay journaler-only.

Phase 4 of public-private-questions
(plans/public-private-questions/public-private-questions-phase-04.md).
"""

from dataclasses import dataclass
from datetime import timedelta

import pytest
import sqlalchemy as sa
from factories import (
    login_as,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_life_fact,
    make_person,
    make_prompt,
    share_entry,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.jobs.purge import purge_expired_trash
from evertold.models import (
    Audience,
    AudienceMember,
    Entry,
    EntryStatus,
    Grant,
    GrantRole,
    Journal,
    Person,
    Prompt,
    PromptSource,
    PromptState,
    PromptVisibility,
    Visibility,
)
from evertold.models.base import new_id


@dataclass
class Shared:
    """Journaler + journal with default audience, two Viewers (A and B) both granted and
    audience members, and one published standing entry visible to both."""

    journaler: Person
    journal: Journal
    audience: Audience
    viewer_a: Person
    viewer_b: Person
    entry: Entry


@pytest.fixture
def shared(client: TestClient, app_db: Session) -> Shared:
    """Standard fixture: journaler, journal, two viewers with grants and audience membership,
    one published standing entry."""
    journaler = make_person(app_db, name="journaler")
    journal = make_journal(app_db, journaler)
    audience = make_audience(app_db, journal, [], name="family", default=True)

    viewer_a = make_person(app_db, name="A")
    viewer_b = make_person(app_db, name="B")
    _add_viewer(app_db, journal, audience, viewer_a)
    _add_viewer(app_db, journal, audience, viewer_b)

    entry = make_entry(
        app_db, journal, status=EntryStatus.published, visibility=Visibility.standing
    )

    login_as(client, app_db, journaler)
    return Shared(
        journaler=journaler,
        journal=journal,
        audience=audience,
        viewer_a=viewer_a,
        viewer_b=viewer_b,
        entry=entry,
    )


def _add_viewer(app_db: Session, journal: Journal, audience: Audience, viewer: Person) -> None:
    """Grant + default-audience membership: what a `standing` entry's visibility needs."""
    make_grant(app_db, journal, viewer, role=GrantRole.viewer)
    app_db.add(AudienceMember(audience_id=audience.id, person_id=viewer.id))
    app_db.commit()


def _pull(client: TestClient, **body: object) -> dict:
    response = client.post("/api/sync/pull", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _op(entity: str, action: str, entity_id: str, **extra: object) -> dict:
    """One push op with a fresh idempotency key unless the test pins its own."""
    return {
        "op_id": new_id(),
        "entity": entity,
        "action": action,
        "entity_id": entity_id,
        **extra,
    }


def _push(client: TestClient, *ops: dict) -> list[dict]:
    response = client.post("/api/sync/push", json={"ops": list(ops)})
    assert response.status_code == 200, response.text
    return response.json()["results"]


def _ask_op(journal_id: str, text: str, **payload: object) -> dict:
    return _op(
        "prompt",
        "create",
        new_id(),
        payload={"journal_id": journal_id, "text": text, **payload},
    )


# ----------- pull: public visibility


def test_public_question_reaches_another_viewer(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """A asks a public follow-up on shared entry; B pulls → B's page contains that
    prompt row."""
    login_as(client, app_db, shared.viewer_a)
    ask = _ask_op(
        shared.journal.id,
        "A's public question",
        about_entry_id=shared.entry.id,
        visibility="public",
    )
    [result] = _push(client, ask)
    assert result["status"] == "applied"

    login_as(client, app_db, shared.viewer_b)
    page = _pull(client, cursor=0)

    prompt_ids = [row["id"] for row in page["prompts"]]
    assert ask["entity_id"] in prompt_ids


def test_private_question_does_not_reach_another_viewer(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """A asks private follow-up; B pulls → B's page contains neither row nor tombstone."""
    login_as(client, app_db, shared.viewer_a)
    ask = _ask_op(
        shared.journal.id,
        "A's private question",
        about_entry_id=shared.entry.id,
        visibility="private",
    )
    [result] = _push(client, ask)
    assert result["status"] == "applied"

    login_as(client, app_db, shared.viewer_b)
    page = _pull(client, cursor=0)

    prompt_ids = [row["id"] for row in page["prompts"]]
    tombstone_ids = [row["id"] for row in page["prompt_tombstones"]]
    assert ask["entity_id"] not in prompt_ids
    assert ask["entity_id"] not in tombstone_ids


def test_public_question_still_reaches_the_journaler(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """A asks publicly; Journaler pulls → row present, as before."""
    login_as(client, app_db, shared.viewer_a)
    ask = _ask_op(
        shared.journal.id,
        "Public question to journaler",
        about_entry_id=shared.entry.id,
        visibility="public",
    )
    [result] = _push(client, ask)
    assert result["status"] == "applied"

    login_as(client, app_db, shared.journaler)
    page = _pull(client, cursor=0)

    prompt_ids = [row["id"] for row in page["prompts"]]
    assert ask["entity_id"] in prompt_ids


def test_author_still_receives_their_own_private_question(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """A asks privately; A pulls (as themselves) → row present."""
    login_as(client, app_db, shared.viewer_a)
    ask = _ask_op(
        shared.journal.id,
        "A's own private question",
        about_entry_id=shared.entry.id,
        visibility="private",
    )
    [result] = _push(client, ask)
    assert result["status"] == "applied"

    page = _pull(client, cursor=0)

    prompt_ids = [row["id"] for row in page["prompts"]]
    assert ask["entity_id"] in prompt_ids


def test_public_free_standing_question_reaches_a_grant_holder(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """A asks public question with no `about_entry_id`; B pulls → row present."""
    login_as(client, app_db, shared.viewer_a)
    ask = _ask_op(
        shared.journal.id,
        "Free-standing public question",
        visibility="public",
    )
    [result] = _push(client, ask)
    assert result["status"] == "applied"

    login_as(client, app_db, shared.viewer_b)
    page = _pull(client, cursor=0)

    prompt_ids = [row["id"] for row in page["prompts"]]
    assert ask["entity_id"] in prompt_ids


def test_public_followup_on_an_invisible_entry_is_withheld(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """Journaler publishes `custom` entry shared with A only; A asks public follow-up;
    B pulls from cursor 0 → B receives tombstone, never live row."""
    login_as(client, app_db, shared.journaler)
    custom_entry = make_entry(
        app_db, shared.journal, status=EntryStatus.published, visibility=Visibility.custom
    )
    share_entry(app_db, custom_entry, person=shared.viewer_a)

    login_as(client, app_db, shared.viewer_a)
    ask = _ask_op(
        shared.journal.id,
        "Public follow-up on invisible entry",
        about_entry_id=custom_entry.id,
        visibility="public",
    )
    [result] = _push(client, ask)
    assert result["status"] == "applied"

    login_as(client, app_db, shared.viewer_b)
    page = _pull(client, cursor=0)

    prompt_ids = [row["id"] for row in page["prompts"]]
    tombstone_ids = [row["id"] for row in page["prompt_tombstones"]]
    assert ask["entity_id"] not in prompt_ids
    assert ask["entity_id"] in tombstone_ids


def test_narrowing_the_entry_withdraws_the_public_question(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """B mirrored A's public follow-up; narrow entry visibility (remove B from audience);
    B pulls from caught_up → B's page carries tombstone for prompt."""
    login_as(client, app_db, shared.viewer_b)
    caught_up = _pull(client, cursor=0)
    # First pull sees entry but no prompts yet

    # Create the prompt after caught_up so it will be re-fetched on next pull
    login_as(client, app_db, shared.viewer_a)
    ask = _ask_op(
        shared.journal.id,
        "Public question before narrowing",
        about_entry_id=shared.entry.id,
        visibility="public",
    )
    [result] = _push(client, ask)
    assert result["status"] == "applied"

    # Narrow the entry by removing B from the default audience
    membership = app_db.execute(
        sa.select(AudienceMember).where(
            AudienceMember.audience_id == shared.audience.id,
            AudienceMember.person_id == shared.viewer_b.id,
        )
    ).scalar_one()
    app_db.delete(membership)
    app_db.commit()

    # Now B pulls from caught_up; should see tombstone for the newly-created prompt
    # (which is invisible because the entry is no longer readable)
    login_as(client, app_db, shared.viewer_b)
    page = _pull(client, cursor=caught_up["new_cursor"])

    prompt_ids = [row["id"] for row in page["prompts"]]
    tombstone_ids = [row["id"] for row in page["prompt_tombstones"]]
    assert ask["entity_id"] not in prompt_ids
    assert ask["entity_id"] in tombstone_ids


def test_revoking_a_grant_withdraws_public_questions(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """B mirrored A's public follow-up; Journaler revokes B's grant; B pulls → prompt
    no longer sent live."""
    login_as(client, app_db, shared.viewer_a)
    ask = _ask_op(
        shared.journal.id,
        "Public question before grant revoked",
        about_entry_id=shared.entry.id,
        visibility="public",
    )
    [result] = _push(client, ask)
    assert result["status"] == "applied"

    login_as(client, app_db, shared.viewer_b)
    caught_up = _pull(client, cursor=0)
    assert ask["entity_id"] in [row["id"] for row in caught_up["prompts"]]

    # Revoke B's grant
    grant = app_db.execute(
        sa.select(Grant).where(
            Grant.journal_id == shared.journal.id, Grant.person_id == shared.viewer_b.id
        )
    ).scalar_one()
    app_db.delete(grant)
    app_db.commit()

    page = _pull(client, cursor=caught_up["new_cursor"])

    prompt_ids = [row["id"] for row in page["prompts"]]
    tombstone_ids = [row["id"] for row in page["prompt_tombstones"]]
    assert ask["entity_id"] not in prompt_ids
    assert ask["entity_id"] not in tombstone_ids


def test_trashed_public_question_tombstones_for_everyone(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """A asks publicly; Journaler retires prompt; A, B and Journaler all pull after
    retire → all three receive tombstone."""
    login_as(client, app_db, shared.viewer_a)
    ask = _ask_op(
        shared.journal.id,
        "Public question to be retired",
        about_entry_id=shared.entry.id,
        visibility="public",
    )
    [result] = _push(client, ask)
    assert result["status"] == "applied"
    prompt_id = ask["entity_id"]

    # Retire the prompt as journaler
    login_as(client, app_db, shared.journaler)
    [retire_result] = _push(client, _op("prompt", "retire", prompt_id))
    assert retire_result["status"] == "applied"

    # A pulls after retire
    login_as(client, app_db, shared.viewer_a)
    a_page = _pull(client, cursor=0)
    a_tombstones = [row["id"] for row in a_page["prompt_tombstones"]]
    assert prompt_id in a_tombstones

    # B pulls after retire
    login_as(client, app_db, shared.viewer_b)
    b_page = _pull(client, cursor=0)
    b_tombstones = [row["id"] for row in b_page["prompt_tombstones"]]
    assert prompt_id in b_tombstones

    # Journaler pulls after retire
    login_as(client, app_db, shared.journaler)
    j_page = _pull(client, cursor=0)
    j_tombstones = [row["id"] for row in j_page["prompt_tombstones"]]
    assert prompt_id in j_tombstones


def test_viewer_never_receives_a_private_question_from_another_journal(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """Two journals; B grant on one only; A asks public in other; B pulls → B receives
    neither row nor tombstone (exercises `_reachable_journal_ids` scoping)."""
    other_journaler = make_person(app_db, name="other_journaler")
    other_journal = make_journal(app_db, other_journaler)
    make_grant(app_db, other_journal, shared.viewer_a, role=GrantRole.viewer)

    login_as(client, app_db, shared.viewer_a)
    ask = _ask_op(
        other_journal.id,
        "Public question in other journal",
        visibility="public",
    )
    [result] = _push(client, ask)
    assert result["status"] == "applied"

    # B has no grant on other_journal, so should see nothing
    login_as(client, app_db, shared.viewer_b)
    page = _pull(client, cursor=0)

    prompt_ids = [row["id"] for row in page["prompts"]]
    tombstone_ids = [row["id"] for row in page["prompt_tombstones"]]
    assert ask["entity_id"] not in prompt_ids
    assert ask["entity_id"] not in tombstone_ids


def test_public_questions_do_not_leak_the_pile(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """Journal has reservoir, skipped, snoozed — all `private` by default; B pulls →
    B receives none — pile is Journaler-only."""
    reservoir = make_prompt(app_db, shared.journal, source=PromptSource.reservoir)
    skipped = make_prompt(
        app_db,
        shared.journal,
        source=PromptSource.custom,
        state=PromptState.skipped,
        visibility=PromptVisibility.private,
    )
    snoozed = make_prompt(
        app_db,
        shared.journal,
        source=PromptSource.custom,
        state=PromptState.snoozed,
        visibility=PromptVisibility.private,
    )

    login_as(client, app_db, shared.viewer_b)
    page = _pull(client, cursor=0)

    prompt_ids = [row["id"] for row in page["prompts"]]
    assert reservoir.id not in prompt_ids
    assert skipped.id not in prompt_ids
    assert snoozed.id not in prompt_ids


# ----------- push: guards


def test_push_echo_still_refuses_a_public_readers_replay(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """B pushes `create` op naming A's public prompt id → `"rejected"` not `"duplicate"`
    — `_visible_prompt_or_none` unwidened."""
    login_as(client, app_db, shared.viewer_a)
    ask = _ask_op(
        shared.journal.id,
        "A's public question",
        about_entry_id=shared.entry.id,
        visibility="public",
    )
    [result] = _push(client, ask)
    assert result["status"] == "applied"
    prompt_id = ask["entity_id"]

    login_as(client, app_db, shared.viewer_b)
    # Try to replay with A's prompt id
    [replay_result] = _push(
        client,
        _op(
            "prompt",
            "create",
            prompt_id,
            payload={"journal_id": shared.journal.id, "text": "sneaky"},
        ),
    )

    assert replay_result["status"] == "rejected"
    assert replay_result["prompt"] is None


def test_public_reader_cannot_skip_or_snooze(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """A asks public question; B pushes `skip` and `snooze` for A's prompt id → both
    refused (journaler guard), state unchanged."""
    login_as(client, app_db, shared.viewer_a)
    ask = _ask_op(
        shared.journal.id,
        "A's public question",
        about_entry_id=shared.entry.id,
        visibility="public",
    )
    [result] = _push(client, ask)
    assert result["status"] == "applied"
    prompt_id = ask["entity_id"]

    # Fetch the prompt to check its state before
    prompt_before = app_db.get(Prompt, prompt_id)
    assert prompt_before is not None
    state_before = prompt_before.state

    login_as(client, app_db, shared.viewer_b)
    skip_op = _op("prompt", "skip", prompt_id)
    snooze_op = _op(
        "prompt",
        "snooze",
        prompt_id,
        payload={"snooze_until": "2030-12-31T23:59:59Z"},
    )
    skip_result, snooze_result = _push(client, skip_op, snooze_op)

    assert skip_result["status"] == "rejected"
    assert snooze_result["status"] == "rejected"

    # Verify state unchanged
    app_db.rollback()
    prompt_after = app_db.get(Prompt, prompt_id)
    assert prompt_after is not None
    assert prompt_after.state == state_before


def test_cursor_advances_past_a_tombstoned_prompt(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """B pulls a page whose last row is a tombstoned public prompt → `new_cursor` is that
    prompt's rev, and a second pull from that cursor returns nothing — no row is skipped
    and none repeats."""
    login_as(client, app_db, shared.viewer_a)
    ask = _ask_op(
        shared.journal.id,
        "Public question to tombstone",
        about_entry_id=shared.entry.id,
        visibility="public",
    )
    [result] = _push(client, ask)
    assert result["status"] == "applied"
    prompt_id = ask["entity_id"]

    # Retire the prompt before B ever pulls, so the one pull below sees it directly as a
    # tombstone (its own row, not a re-fetch of something already mirrored).
    login_as(client, app_db, shared.journaler)
    [retire_result] = _push(client, _op("prompt", "retire", prompt_id))
    assert retire_result["status"] == "applied"
    retired_prompt = app_db.get(Prompt, prompt_id)
    assert retired_prompt is not None

    login_as(client, app_db, shared.viewer_b)
    page = _pull(client, cursor=0)

    assert prompt_id not in [row["id"] for row in page["prompts"]]
    assert [row["id"] for row in page["prompt_tombstones"]] == [prompt_id]
    assert page["new_cursor"] == retired_prompt.rev
    assert page["has_more"] is False

    next_page = _pull(client, cursor=page["new_cursor"])

    assert next_page["prompts"] == []
    assert next_page["prompt_tombstones"] == []
    assert next_page["new_cursor"] == page["new_cursor"]
    assert next_page["has_more"] is False


def test_already_delivered_public_question_survives_a_later_trash_with_no_tombstone(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """CONFIRMED, not a phase-4 regression: a systemic gap in the rev-cursor sync design,
    already true of the reaction arm (see `test_sync_reactions.py::test_reaction_tombstoned_
    correctly_when_entrys_own_row_already_paged_past` — but that test creates the reaction
    *after* the puller's `caught_up` snapshot, so its own rev is still `> cursor` and it gets
    re-swept fine; it does not actually cover this ordering), and explicitly flagged by the
    phase-4 handoff itself as "worth a second look" (non-obvious design constraint #2).

    Order matters: B mirrors A's public follow-up as *live* (a pull with the prompt's own rev
    already inside the page, so B's cursor lands exactly on that rev). The Journaler *then*
    trashes the entry it's about. Because trashing an entry never touches the `Prompt` row —
    only `visible_entry_filter`'s output for it changes — the prompt's `rev` does not advance.
    `pull`'s sweep is `Prompt.rev > cursor`, so a cursor already sitting on that rev can never
    see this prompt again, in either form: not live (correctly withdrawn), but also not as a
    tombstone. B's local mirror is stuck showing a live follow-up about a memory that no longer
    exists to them, until some *unrelated* event bumps this prompt's own rev (e.g. a Journaler
    retire) and gives `pull` a reason to look at it again.

    Pinned as actual behaviour, not asserted correct — the same "narrow before the puller's
    next touch, not stricter" shape logged for reactions in phase 3 of entry-reactions.
    """
    login_as(client, app_db, shared.viewer_a)
    ask = _ask_op(
        shared.journal.id,
        "Public question delivered before the entry is trashed",
        about_entry_id=shared.entry.id,
        visibility="public",
    )
    [result] = _push(client, ask)
    assert result["status"] == "applied"
    prompt_id = ask["entity_id"]

    login_as(client, app_db, shared.viewer_b)
    caught_up = _pull(client, cursor=0)
    assert prompt_id in [row["id"] for row in caught_up["prompts"]]

    login_as(client, app_db, shared.journaler)
    trash_response = client.post(f"/api/entries/{shared.entry.id}/trash")
    assert trash_response.status_code == 200, trash_response.text

    login_as(client, app_db, shared.viewer_b)
    page = _pull(client, cursor=caught_up["new_cursor"])

    # Neither a fresh live row nor a withdrawal notice — the prompt is simply not swept.
    assert prompt_id not in [row["id"] for row in page["prompts"]]
    assert prompt_id not in [row["id"] for row in page["prompt_tombstones"]]


def test_trashed_entry_withholds_a_fresh_pull_of_the_public_followup(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """The companion case to the one above: when the *first* pull touching this prompt
    happens after the entry is already trashed (rather than before), the withdrawal works
    correctly — a fresh sweep re-evaluates `_prompt_visible_to` from scratch and finds the
    entry newly unreadable (`Entry.deleted_at is not None` in `visible_entry_filter`'s viewer
    branch), same mechanism `test_public_followup_on_an_invisible_entry_is_withheld` uses for
    an unshared `custom` entry, exercised here via trash instead."""
    login_as(client, app_db, shared.viewer_a)
    ask = _ask_op(
        shared.journal.id,
        "Public follow-up about a soon-to-be-trashed entry",
        about_entry_id=shared.entry.id,
        visibility="public",
    )
    [result] = _push(client, ask)
    assert result["status"] == "applied"
    prompt_id = ask["entity_id"]

    login_as(client, app_db, shared.journaler)
    trash_response = client.post(f"/api/entries/{shared.entry.id}/trash")
    assert trash_response.status_code == 200, trash_response.text

    login_as(client, app_db, shared.viewer_b)
    page = _pull(client, cursor=0)

    assert prompt_id not in [row["id"] for row in page["prompts"]]
    assert prompt_id in [row["id"] for row in page["prompt_tombstones"]]

    # The journaler still reaches their own trash, so their branch of `_prompt_visible_to`
    # (journal ownership, not entry readability) keeps the prompt live for them.
    login_as(client, app_db, shared.journaler)
    journaler_page = _pull(client, cursor=0)
    assert prompt_id in [row["id"] for row in journaler_page["prompts"]]


@pytest.mark.parametrize("limit", [1, 2, 3, 4, 5])
def test_live_and_tombstoned_public_prompts_survive_every_page_boundary(
    client: TestClient, app_db: Session, shared: Shared, limit: int
) -> None:
    """Handoff risk area #2: a page boundary landing exactly between a live public prompt and
    its later tombstone. Mirrors this project's established kind-boundary sweep pattern
    (`test_sync_prompts.py::test_pull_kind_boundary_page_cuts_are_exact`,
    `test_sync_reactions.py::test_pull_reaction_kind_boundary_page_cuts_are_exact`) but the new
    dimension the phase-4 sweep never covered: mixing a *live* public prompt with a *tombstoned*
    one (rather than every row being the same kind of outcome), at every limit that can bisect
    that pair.

    Two public follow-ups are asked back-to-back, giving them consecutive revs; the second is
    then retired before anyone pulls, so a single sweep must return one live prompt row and one
    tombstone from the same underlying `prompt` query, however the page is cut.
    """
    login_as(client, app_db, shared.viewer_a)
    keep = _ask_op(
        shared.journal.id,
        "Stays live",
        about_entry_id=shared.entry.id,
        visibility="public",
    )
    retire_me = _ask_op(
        shared.journal.id,
        "Gets retired before anyone pulls",
        about_entry_id=shared.entry.id,
        visibility="public",
    )
    keep_result, retire_result = _push(client, keep, retire_me)
    assert keep_result["status"] == "applied"
    assert retire_result["status"] == "applied"

    login_as(client, app_db, shared.journaler)
    [outcome] = _push(client, _op("prompt", "retire", retire_me["entity_id"]))
    assert outcome["status"] == "applied"

    login_as(client, app_db, shared.viewer_b)
    cursor = 0
    seen_live: list[str] = []
    seen_tombstoned: list[str] = []
    for _ in range(10):  # bounded so a stuck cursor fails the test instead of hanging it
        page = _pull(client, cursor=cursor, limit=limit)
        seen_live.extend(row["id"] for row in page["prompts"])
        seen_tombstoned.extend(row["id"] for row in page["prompt_tombstones"])
        cursor = page["new_cursor"]
        if not page["has_more"]:
            break

    assert seen_live == [keep["entity_id"]], f"limit={limit}"
    assert seen_tombstoned == [retire_me["entity_id"]], f"limit={limit}"


def test_purged_about_entry_ids_leading_the_withdrawn_followup_to_resurface_for_a_fresh_puller(
    client: TestClient, app_db: Session, shared: Shared, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CONFIRMED cross-phase interaction, not exercised anywhere before now: `jobs/purge.py::
    _detach_references` nulls `Prompt.about_entry_id` via a Core bulk `UPDATE`
    (`session.execute(sa.update(Prompt)...)`), which bypasses the `before_flush` ORM listener
    that stamps a fresh `rev` on ordinary writes (see `test_purge.py::test_purge_detaching_
    about_entry_id_does_not_bump_the_prompts_rev`, which confirms the rev is unchanged).

    `_prompt_visible_to`'s `about_entry_readable` leg treats a `None` `about_entry_id` as
    unconditionally readable — that is exactly right for a genuine free-standing question, but
    it cannot distinguish "never had an entry" from "its entry was hard-deleted out from under
    it." So once the entry a public follow-up named ages out of the 30-day trash window and is
    purged, that follow-up satisfies `is_public_and_readable` again for *any* grant-holder — not
    just the ones who already had it withdrawn, but a caller pulling from cursor 0 for the very
    first time, long after the entry (and whatever made it worth trashing) is gone. The
    follow-up's own question text can still reference the trashed memory; nothing about purge
    rewrites `rendered_text`.

    Pinned as actual behaviour. Not asserted correct — the entry was trashed and later purged
    for a reason, and this is the one path (`about_entry_id is None`) in `_prompt_visible_to`
    that cannot tell "always free-standing" apart from "used to name something now gone."
    """
    login_as(client, app_db, shared.viewer_a)
    ask = _ask_op(
        shared.journal.id,
        "Public follow-up about an entry that will be trashed, then purged",
        about_entry_id=shared.entry.id,
        visibility="public",
    )
    [result] = _push(client, ask)
    assert result["status"] == "applied"
    prompt_id = ask["entity_id"]

    login_as(client, app_db, shared.journaler)
    trash_response = client.post(f"/api/entries/{shared.entry.id}/trash")
    assert trash_response.status_code == 200, trash_response.text

    # Age the trash past the retention window and enable the (off-by-default) purge job.
    # `app_db` already holds this row from `shared`'s `make_entry` call — the trash request
    # above ran on a different session, so the identity map's copy is stale until expired.
    app_db.expire_all()
    entry_row = app_db.get(Entry, shared.entry.id)
    assert entry_row is not None
    assert entry_row.deleted_at is not None
    entry_row.deleted_at = entry_row.deleted_at - timedelta(days=40)
    app_db.commit()

    monkeypatch.setenv("EVERTOLD_PURGE_ENABLED", "1")
    get_settings.cache_clear()
    try:
        assert purge_expired_trash(app_db) == 1
    finally:
        get_settings.cache_clear()

    surviving_prompt = app_db.get(Prompt, prompt_id)
    assert surviving_prompt is not None
    assert surviving_prompt.about_entry_id is None

    # A brand-new puller, never caught up before, pulls from cursor 0 for the first time —
    # after purge, not before.
    login_as(client, app_db, shared.viewer_b)
    page = _pull(client, cursor=0)

    assert prompt_id in [row["id"] for row in page["prompts"]]


def _public_name_question(client: TestClient, app_db: Session, shared: Shared) -> str:
    make_life_fact(app_db, shared.journal, role="self", name="Mary")
    login_as(client, app_db, shared.viewer_a)
    ask = _ask_op(shared.journal.id, "Tell me about {name}", visibility="public")
    [result] = _push(client, ask)
    assert result["status"] == "applied"
    return ask["entity_id"]


def test_sync_pull_redacts_public_viewer_question_for_other_viewer(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    """BACKLOG #35: another Viewer receives the typed words and no fact provenance."""
    prompt_id = _public_name_question(client, app_db, shared)

    login_as(client, app_db, shared.viewer_b)
    row = next(r for r in _pull(client, cursor=0)["prompts"] if r["id"] == prompt_id)

    assert row["rendered_text"] == row["template_text"] == "Tell me about {name}"
    assert row["render_context"] == {}


def test_sync_pull_journaler_sees_rendered_viewer_question(
    client: TestClient, app_db: Session, shared: Shared
) -> None:
    prompt_id = _public_name_question(client, app_db, shared)

    login_as(client, app_db, shared.journaler)
    row = next(r for r in _pull(client, cursor=0)["prompts"] if r["id"] == prompt_id)

    assert "Mary" in row["rendered_text"]
