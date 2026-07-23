"""The prompt domain service: pile ordering, the reservoir draw, and state transitions.

All tests run against a migrated `db_session` (the reservoir table is empty there — the boot
loader only runs for the app fixture — so every draw test builds its own reservoir rows).
"""

from datetime import datetime, timedelta

import pytest
from factories import (
    make_grant,
    make_journal,
    make_person,
    make_prompt,
    make_reservoir_prompt,
)
from sqlalchemy.orm import Session

from evertold.journals.service import ConflictStateError, ForbiddenError, NotFoundError
from evertold.models import PromptSource, PromptState, utcnow
from evertold.prompts import service
from evertold.sync.revision import soft_delete


def test_pile_custom_over_reservoir(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    reservoir = make_prompt(db_session, journal, source=PromptSource.reservoir)
    custom_a = make_prompt(db_session, journal, source=PromptSource.custom, position=0)
    custom_b = make_prompt(db_session, journal, source=PromptSource.custom, position=1)

    pile = service.list_pile(db_session, journal.id)

    assert [p.id for p in pile] == [custom_a.id, custom_b.id, reservoir.id]


def test_pile_custom_position_order(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    at_two = make_prompt(db_session, journal, source=PromptSource.custom, position=2)
    at_zero = make_prompt(db_session, journal, source=PromptSource.custom, position=0)
    at_one = make_prompt(db_session, journal, source=PromptSource.custom, position=1)

    pile = service.list_pile(db_session, journal.id)

    assert [p.id for p in pile] == [at_zero.id, at_one.id, at_two.id]


def test_draw_excludes_used_reservoir(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(db_session, id="res-a-0001", category="childhood")
    make_reservoir_prompt(db_session, id="res-b-0001", category="family")

    first = service.draw_reservoir(db_session, journal.id)
    second = service.draw_reservoir(db_session, journal.id)

    assert first is not None and second is not None
    assert first.reservoir_prompt_id != second.reservoir_prompt_id


def test_draw_rotates_categories(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(db_session, id="res-a-0001", category="childhood")
    make_reservoir_prompt(db_session, id="res-b-0001", category="family")
    make_reservoir_prompt(db_session, id="res-c-0001", category="wisdom")

    drawn = [service.draw_reservoir(db_session, journal.id) for _ in range(3)]

    assert all(prompt is not None for prompt in drawn)
    categories = {prompt.category for prompt in drawn if prompt is not None}
    assert len(categories) == 3


def test_draw_skips_variable_prompts(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    # One with a `{token}` in the text, one that requires an unresolved fact: both must be
    # invisible to the draw until phase 7 wires the template engine.
    make_reservoir_prompt(db_session, id="res-token-0001", text="What did {name} say?")
    make_reservoir_prompt(
        db_session, id="res-facts-0001", text="A plain question?", requires_facts=["spouse_name"]
    )

    assert service.draw_reservoir(db_session, journal.id) is None


def test_draw_none_when_exhausted(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(db_session, id="res-only-0001", category="childhood")

    assert service.draw_reservoir(db_session, journal.id) is not None
    # The single reservoir prompt is now used up in this journal.
    assert service.draw_reservoir(db_session, journal.id) is None


def test_offer_next_precedence(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    custom = make_prompt(db_session, journal, source=PromptSource.custom, position=0)
    make_reservoir_prompt(db_session, id="res-a-0001", category="childhood")

    offered = service.offer_next(db_session, journal.id)

    assert offered is not None
    assert offered.id == custom.id
    assert offered.source is PromptSource.custom
    assert offered.state is PromptState.offered


def test_shuffle_returns_old_to_pile(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(db_session, id="res-old-0001", category="childhood")
    make_reservoir_prompt(db_session, id="res-new-0001", category="family")
    old = make_prompt(
        db_session,
        journal,
        source=PromptSource.reservoir,
        state=PromptState.offered,
        offered_at=utcnow(),
        reservoir_prompt_id="res-old-0001",
    )

    new = service.shuffle_current(db_session, journaler.id, journal.id)

    db_session.refresh(old)
    assert old.state is PromptState.pile
    assert old.offered_at is None
    assert new is not None
    assert new.id != old.id
    assert new.state is PromptState.offered


def test_snooze_rejects_past(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, source=PromptSource.custom)

    with pytest.raises(ConflictStateError):
        service.snooze_prompt(
            db_session, journaler.id, journal.id, prompt.id, until=utcnow() - timedelta(hours=1)
        )


def test_wake_due_snoozes(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(
        db_session,
        journal,
        source=PromptSource.custom,
        state=PromptState.snoozed,
        snooze_until=utcnow() - timedelta(minutes=1),
    )

    woken = service.wake_due_snoozes(db_session, journal_id=journal.id)

    db_session.refresh(prompt)
    assert woken == 1
    assert prompt.state is PromptState.pile
    assert prompt.snooze_until is None


def test_answer_marks_answered(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, source=PromptSource.custom, state=PromptState.offered)

    answered = service.answer_prompt(db_session, journaler.id, journal.id, prompt.id, "entry-0001")
    assert answered.state is PromptState.answered

    # Idempotent: answering again is a no-op, not an error.
    again = service.answer_prompt(db_session, journaler.id, journal.id, prompt.id, "entry-0001")
    assert again.state is PromptState.answered


def test_retire_soft_deletes(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, source=PromptSource.custom)

    retired = service.retire_prompt(db_session, journaler.id, journal.id, prompt.id)

    assert retired.deleted_at is not None
    # Soft delete only — the row is still present in the trash.
    assert db_session.get(type(prompt), prompt.id) is not None


def test_non_journaler_forbidden(db_session: Session) -> None:
    journaler = make_person(db_session, name="Owner")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, source=PromptSource.custom)
    stranger = make_person(db_session, name="Stranger")

    # No grant on this journal, so the guard returns the same 404 a fake id would — never
    # leaking that the prompt exists.
    with pytest.raises(NotFoundError):
        service.skip_prompt(db_session, stranger.id, journal.id, prompt.id)


# --- draw_reservoir: rotation, ties, and per-reason exclusion ---------------------------


def test_draw_reservoir_returns_none_when_reservoir_empty(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)

    assert service.draw_reservoir(db_session, journal.id) is None


def test_draw_picks_lowest_id_within_category(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(db_session, id="res-b-0002", category="childhood")
    make_reservoir_prompt(db_session, id="res-a-0001", category="childhood")

    drawn = service.draw_reservoir(db_session, journal.id)

    assert drawn is not None
    assert drawn.reservoir_prompt_id == "res-a-0001"


def test_draw_rotates_to_stale_category_on_real_timestamp_tie(db_session: Session) -> None:
    """Two categories with the exact same last-`offered_at` (not just both "never offered")
    still need a deterministic tie-break: alphabetically-first category wins."""
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    tie_time = utcnow() - timedelta(days=1)
    make_prompt(
        db_session,
        journal,
        source=PromptSource.reservoir,
        state=PromptState.answered,
        category="family",
        offered_at=tie_time,
    )
    make_prompt(
        db_session,
        journal,
        source=PromptSource.reservoir,
        state=PromptState.answered,
        category="wisdom",
        offered_at=tie_time,
    )
    make_reservoir_prompt(db_session, id="res-cand-family", category="family")
    make_reservoir_prompt(db_session, id="res-cand-wisdom", category="wisdom")

    drawn = service.draw_reservoir(db_session, journal.id)

    assert drawn is not None
    assert drawn.reservoir_prompt_id == "res-cand-family"


def test_draw_excludes_requires_facts_only(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(
        db_session, id="res-facts-0001", category="childhood", requires_facts=["spouse_name"]
    )
    make_reservoir_prompt(db_session, id="res-plain-0001", category="childhood")

    drawn = service.draw_reservoir(db_session, journal.id)

    assert drawn is not None
    assert drawn.reservoir_prompt_id == "res-plain-0001"


def test_draw_excludes_curly_brace_text_only(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(
        db_session, id="res-token-0001", category="childhood", text="What did {name} say?"
    )
    make_reservoir_prompt(db_session, id="res-plain-0001", category="childhood")

    drawn = service.draw_reservoir(db_session, journal.id)

    assert drawn is not None
    assert drawn.reservoir_prompt_id == "res-plain-0001"


# --- shuffle_current: the exclude-id id-space mismatch flagged in the handoff -----------


def test_shuffle_with_single_reservoir_prompt_yields_no_repeat(
    db_session: Session,
) -> None:
    """ "A different question" must never re-offer the identical reservoir content. With only
    one drawable reservoir prompt, `shuffle_current` returns the current prompt to the pile and
    finds nothing genuinely different to offer — so it yields None rather than re-drawing the
    same `ReservoirPrompt`. The fix excludes the returned prompt's *reservoir* id (not just its
    Prompt id) from the follow-up draw, closing the id-space gap the handoff flagged.
    """
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(db_session, id="res-only-0001", category="childhood")
    old = make_prompt(
        db_session,
        journal,
        source=PromptSource.reservoir,
        state=PromptState.offered,
        offered_at=utcnow(),
        reservoir_prompt_id="res-only-0001",
    )

    new = service.shuffle_current(db_session, journaler.id, journal.id)

    # Nothing different is available, so no new question is offered...
    assert new is None
    # ...and the old one was returned to the pile, not skipped away or silently re-offered.
    db_session.refresh(old)
    assert old.state is PromptState.pile
    assert old.offered_at is None


def test_shuffle_with_two_reservoir_prompts_offers_a_different_one(db_session: Session) -> None:
    """When a second reservoir prompt exists, shuffle offers genuinely different content —
    a new Prompt backed by a different `ReservoirPrompt` than the one returned to the pile."""
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(db_session, id="res-old-0001", category="childhood")
    make_reservoir_prompt(db_session, id="res-new-0001", category="family")
    old = make_prompt(
        db_session,
        journal,
        source=PromptSource.reservoir,
        state=PromptState.offered,
        offered_at=utcnow(),
        reservoir_prompt_id="res-old-0001",
    )

    new = service.shuffle_current(db_session, journaler.id, journal.id)

    assert new is not None
    assert new.id != old.id
    assert new.reservoir_prompt_id == "res-new-0001"


def test_shuffle_with_no_current_offered_falls_back_to_offer_next(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    custom = make_prompt(db_session, journal, source=PromptSource.custom, position=0)

    offered = service.shuffle_current(db_session, journaler.id, journal.id)

    assert offered is not None
    assert offered.id == custom.id
    assert offered.state is PromptState.offered


# --- current_offered: snooze visibility boundary ----------------------------------------


def test_current_offered_skips_future_snoozed_prefers_older_live(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    older = make_prompt(
        db_session,
        journal,
        source=PromptSource.custom,
        state=PromptState.offered,
        offered_at=utcnow() - timedelta(hours=1),
    )
    make_prompt(
        db_session,
        journal,
        source=PromptSource.custom,
        state=PromptState.offered,
        offered_at=utcnow(),
        snooze_until=utcnow() + timedelta(hours=1),
    )

    current = service.current_offered(db_session, journal.id)

    assert current is not None
    assert current.id == older.id


def test_current_offered_surfaces_past_due_snooze(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(
        db_session,
        journal,
        source=PromptSource.custom,
        state=PromptState.offered,
        offered_at=utcnow(),
        snooze_until=utcnow() - timedelta(minutes=1),
    )

    current = service.current_offered(db_session, journal.id)

    assert current is not None
    assert current.id == prompt.id


# --- wake_due_snoozes: boundary timing, trash exclusion, idempotency -------------------


def test_wake_due_snoozes_ignores_future_snooze(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(
        db_session,
        journal,
        source=PromptSource.custom,
        state=PromptState.snoozed,
        snooze_until=utcnow() + timedelta(hours=1),
    )

    woken = service.wake_due_snoozes(db_session, journal_id=journal.id)

    db_session.refresh(prompt)
    assert woken == 0
    assert prompt.state is PromptState.snoozed


def test_wake_due_snoozes_ignores_trashed_prompt(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(
        db_session,
        journal,
        source=PromptSource.custom,
        state=PromptState.snoozed,
        snooze_until=utcnow() - timedelta(minutes=1),
    )
    soft_delete(prompt)
    db_session.commit()

    woken = service.wake_due_snoozes(db_session, journal_id=journal.id)

    db_session.refresh(prompt)
    assert woken == 0
    assert prompt.state is PromptState.snoozed


def test_wake_due_snoozes_across_journals_when_journal_id_none(db_session: Session) -> None:
    journaler_a = make_person(db_session, name="A")
    journal_a = make_journal(db_session, journaler_a)
    journaler_b = make_person(db_session, name="B")
    journal_b = make_journal(db_session, journaler_b)
    prompt_a = make_prompt(
        db_session,
        journal_a,
        source=PromptSource.custom,
        state=PromptState.snoozed,
        snooze_until=utcnow() - timedelta(minutes=1),
    )
    prompt_b = make_prompt(
        db_session,
        journal_b,
        source=PromptSource.custom,
        state=PromptState.snoozed,
        snooze_until=utcnow() - timedelta(minutes=1),
    )

    woken = service.wake_due_snoozes(db_session)

    db_session.refresh(prompt_a)
    db_session.refresh(prompt_b)
    assert woken == 2
    assert prompt_a.state is PromptState.pile
    assert prompt_b.state is PromptState.pile


def test_wake_due_snoozes_is_idempotent_on_repeat_call(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_prompt(
        db_session,
        journal,
        source=PromptSource.custom,
        state=PromptState.snoozed,
        snooze_until=utcnow() - timedelta(minutes=1),
    )

    first = service.wake_due_snoozes(db_session, journal_id=journal.id)
    second = service.wake_due_snoozes(db_session, journal_id=journal.id)

    assert first == 1
    assert second == 0


# --- state-transition guards: idempotency and cross-terminal-state overwrites ----------


def test_skip_marks_skipped_idempotent(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, source=PromptSource.custom, state=PromptState.offered)

    skipped = service.skip_prompt(db_session, journaler.id, journal.id, prompt.id)
    assert skipped.state is PromptState.skipped

    again = service.skip_prompt(db_session, journaler.id, journal.id, prompt.id)
    assert again.state is PromptState.skipped


def test_retire_idempotent_does_not_bump_rev_or_timestamp(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, source=PromptSource.custom)

    first = service.retire_prompt(db_session, journaler.id, journal.id, prompt.id)
    first_deleted_at, first_rev = first.deleted_at, first.rev

    second = service.retire_prompt(db_session, journaler.id, journal.id, prompt.id)

    assert second.deleted_at == first_deleted_at
    assert second.rev == first_rev


def test_answer_prompt_from_pile_state_succeeds_without_being_offered_first(
    db_session: Session,
) -> None:
    """Documents permissive behaviour: neither `answer_prompt` nor `skip_prompt` checks the
    prompt's *current* state, only whether it already equals their own target — so a prompt
    can be answered straight from `pile` without ever passing through `offered`."""
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, source=PromptSource.custom, state=PromptState.pile)

    answered = service.answer_prompt(db_session, journaler.id, journal.id, prompt.id, "entry-0001")

    assert answered.state is PromptState.answered


def test_skip_after_answer_overwrites_terminal_state(db_session: Session) -> None:
    """Real gap: an answered prompt (already linked to a written entry) can be silently
    flipped to skipped — neither function guards against overwriting the *other's*
    terminal state, only its own."""
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, source=PromptSource.custom, state=PromptState.offered)

    service.answer_prompt(db_session, journaler.id, journal.id, prompt.id, "entry-0001")
    skipped = service.skip_prompt(db_session, journaler.id, journal.id, prompt.id)

    assert skipped.state is PromptState.skipped


def test_answer_after_skip_overwrites_terminal_state(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, source=PromptSource.custom, state=PromptState.offered)

    service.skip_prompt(db_session, journaler.id, journal.id, prompt.id)
    answered = service.answer_prompt(db_session, journaler.id, journal.id, prompt.id, "entry-0001")

    assert answered.state is PromptState.answered


def test_return_to_pile_can_reopen_answered_prompt(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(
        db_session, journal, source=PromptSource.custom, state=PromptState.answered
    )

    reopened = service.return_to_pile(db_session, journaler.id, journal.id, prompt.id)

    assert reopened.state is PromptState.pile


# --- guard: grant-but-not-journaler, cross-journal prompt id, trashed non-retire -------


def test_grantee_viewer_forbidden_not_not_found(db_session: Session) -> None:
    """A Viewer *with* a grant on the journal must see 403, not the 404 a stranger with no
    grant at all gets — the existence-oracle guard only collapses to 404 when the caller
    cannot see the journal in the first place."""
    journaler = make_person(db_session, name="Owner")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, source=PromptSource.custom)
    viewer = make_person(db_session, name="Viewer")
    make_grant(db_session, journal, viewer)

    with pytest.raises(ForbiddenError):
        service.skip_prompt(db_session, viewer.id, journal.id, prompt.id)


def test_prompt_from_other_journal_is_not_found(db_session: Session) -> None:
    """The caller legitimately writes `journal_a`, but the prompt id belongs to
    `journal_b` — `_require_prompt`'s cross-journal check, not its unknown-id check."""
    owner_a = make_person(db_session, name="A")
    journal_a = make_journal(db_session, owner_a)
    owner_b = make_person(db_session, name="B")
    journal_b = make_journal(db_session, owner_b)
    prompt_in_b = make_prompt(db_session, journal_b, source=PromptSource.custom)

    with pytest.raises(NotFoundError):
        service.skip_prompt(db_session, owner_a.id, journal_a.id, prompt_in_b.id)


def test_skip_on_trashed_prompt_raises_conflict(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, source=PromptSource.custom)
    service.retire_prompt(db_session, journaler.id, journal.id, prompt.id)

    with pytest.raises(ConflictStateError):
        service.skip_prompt(db_session, journaler.id, journal.id, prompt.id)


def test_reorder_custom_rejects_reservoir_source(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, source=PromptSource.reservoir)

    with pytest.raises(ConflictStateError):
        service.reorder_custom(db_session, journaler.id, journal.id, prompt.id, position=0)


# --- snooze boundary timing --------------------------------------------------------------


def test_snooze_rejects_naive_future_datetime(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, source=PromptSource.custom)

    with pytest.raises(ConflictStateError):
        service.snooze_prompt(
            db_session,
            journaler.id,
            journal.id,
            prompt.id,
            until=datetime.now() + timedelta(days=1),  # naive, no tzinfo
        )


def test_snooze_rejects_exactly_now(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, source=PromptSource.custom)

    with pytest.raises(ConflictStateError):
        service.snooze_prompt(db_session, journaler.id, journal.id, prompt.id, until=utcnow())


def test_snooze_accepts_just_future(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(db_session, journal, source=PromptSource.custom)

    snoozed = service.snooze_prompt(
        db_session, journaler.id, journal.id, prompt.id, until=utcnow() + timedelta(seconds=5)
    )

    assert snoozed.state is PromptState.snoozed


# --- compose_custom / reorder_custom: position edges ------------------------------------


def test_compose_custom_appends_after_existing_position(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_prompt(db_session, journal, source=PromptSource.custom, position=4)

    composed = service.compose_custom(
        db_session, journaler.id, journal.id, text="New?", author_person_id=journaler.id
    )

    assert composed.position == 5


def test_compose_custom_ignores_retired_custom_positions(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    only = make_prompt(db_session, journal, source=PromptSource.custom, position=5)
    service.retire_prompt(db_session, journaler.id, journal.id, only.id)

    composed = service.compose_custom(
        db_session, journaler.id, journal.id, text="New?", author_person_id=journaler.id
    )

    assert composed.position == 0


def test_reorder_custom_allows_negative_position(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    first = make_prompt(db_session, journal, source=PromptSource.custom, position=0)
    second = make_prompt(db_session, journal, source=PromptSource.custom, position=1)

    service.reorder_custom(db_session, journaler.id, journal.id, second.id, position=-1)
    pile = service.list_pile(db_session, journal.id)

    assert [p.id for p in pile] == [second.id, first.id]
