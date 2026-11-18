"""`prompts/authoring.py`: the asker's own reword / withdraw, until answered.

Pure cells for `clean_question_text` and `is_locked`, no fixture; everything else is a
service test on `db_session`, since the interesting rules are transactional — the
answer-wins race `_commit_unless_answered` protects most of all.
"""

from dataclasses import dataclass

import pytest
import sqlalchemy as sa
from factories import make_grant, make_journal, make_person, make_prompt
from sqlalchemy.orm import Session

from evertold import db as db_module
from evertold.journals.service import ConflictStateError, NotFoundError, create_entry
from evertold.models import Grant, Journal, Person, Prompt, PromptState
from evertold.models.base import utcnow
from evertold.prompts import authoring
from evertold.prompts.actions import retire_prompt
from evertold.prompts.authoring import edit_own_question, is_locked, set_own_question_withdrawn
from evertold.prompts.composition import clean_question_text

# --------------------------------------------------------------------------- clean_question_text


@pytest.mark.parametrize("text", ["Where?", "  Where?  ", "a" * 280])
def test_clean_question_text_accepts(text: str) -> None:
    assert clean_question_text(text) == text.strip()


@pytest.mark.parametrize("text", ["", "   ", "a" * 281, " " + "a" * 280])
def test_clean_question_text_rejects(text: str) -> None:
    with pytest.raises(ConflictStateError):
        clean_question_text(text)


# --------------------------------------------------------------------------- is_locked


@pytest.mark.parametrize("state", list(PromptState))
def test_is_locked_only_when_answered(state: PromptState) -> None:
    assert is_locked(Prompt(state=state)) == (state is PromptState.answered)


# --------------------------------------------------------------------------- service tests


@dataclass
class Cast:
    """Mary writes; Ruth holds a grant and asks her own questions."""

    journaler: Person
    journal: Journal
    viewer: Person


@pytest.fixture
def cast(db_session: Session) -> Cast:
    journaler = make_person(db_session, name="Mary")
    journal = make_journal(db_session, journaler)
    viewer = make_person(db_session, name="Ruth")
    make_grant(db_session, journal, viewer)
    return Cast(journaler=journaler, journal=journal, viewer=viewer)


def test_edit_own_question_rewords_and_rerenders(db_session: Session, cast: Cast) -> None:
    prompt = make_prompt(
        db_session, cast.journal, author_person_id=cast.viewer.id, template_text="Old text?"
    )
    original_rev = prompt.rev

    edited = edit_own_question(db_session, cast.viewer.id, prompt.id, text="New text?")

    assert edited.template_text == "New text?"
    assert edited.rendered_text == "New text?"
    assert edited.rev > original_rev


def test_edit_same_text_is_a_no_op(db_session: Session, cast: Cast) -> None:
    prompt = make_prompt(
        db_session, cast.journal, author_person_id=cast.viewer.id, template_text="Same?"
    )
    original_rev = prompt.rev

    result = edit_own_question(db_session, cast.viewer.id, prompt.id, text="Same?")

    assert result.rev == original_rev


def test_edit_allowed_while_offered(db_session: Session, cast: Cast) -> None:
    prompt = make_prompt(
        db_session,
        cast.journal,
        author_person_id=cast.viewer.id,
        state=PromptState.offered,
        offered_at=utcnow(),
        template_text="Old?",
    )

    result = edit_own_question(db_session, cast.viewer.id, prompt.id, text="New?")

    assert result.template_text == "New?"


def test_edit_answered_question_is_locked(db_session: Session, cast: Cast) -> None:
    prompt = make_prompt(
        db_session,
        cast.journal,
        author_person_id=cast.viewer.id,
        state=PromptState.answered,
        template_text="Original?",
    )

    with pytest.raises(ConflictStateError):
        edit_own_question(db_session, cast.viewer.id, prompt.id, text="Changed?")

    db_session.rollback()
    db_session.refresh(prompt)
    assert prompt.template_text == "Original?"


def test_edit_fanout_text_refused(db_session: Session, cast: Cast) -> None:
    prompt = make_prompt(db_session, cast.journal, author_person_id=cast.viewer.id)

    with pytest.raises(ConflictStateError):
        edit_own_question(db_session, cast.viewer.id, prompt.id, text="Tell me about {each child}")


def test_edit_someone_elses_question_not_found(db_session: Session, cast: Cast) -> None:
    other_viewer = make_person(db_session, name="Eve")
    make_grant(db_session, cast.journal, other_viewer)
    prompt = make_prompt(db_session, cast.journal, author_person_id=cast.viewer.id)

    with pytest.raises(NotFoundError):
        edit_own_question(db_session, other_viewer.id, prompt.id, text="Sneaky")


def test_edit_after_grant_revoked_not_found(db_session: Session, cast: Cast) -> None:
    prompt = make_prompt(db_session, cast.journal, author_person_id=cast.viewer.id)
    grant = db_session.execute(
        sa.select(Grant).where(
            Grant.journal_id == cast.journal.id, Grant.person_id == cast.viewer.id
        )
    ).scalar_one()
    db_session.delete(grant)
    db_session.commit()

    with pytest.raises(NotFoundError):
        edit_own_question(db_session, cast.viewer.id, prompt.id, text="After the grant is revoked")


def test_edit_withdrawn_question_refused(db_session: Session, cast: Cast) -> None:
    prompt = make_prompt(db_session, cast.journal, author_person_id=cast.viewer.id)
    set_own_question_withdrawn(db_session, cast.viewer.id, prompt.id, withdrawn=True)

    with pytest.raises(ConflictStateError):
        edit_own_question(db_session, cast.viewer.id, prompt.id, text="New text")


def test_withdraw_then_again_is_idempotent(db_session: Session, cast: Cast) -> None:
    prompt = make_prompt(db_session, cast.journal, author_person_id=cast.viewer.id)

    first = set_own_question_withdrawn(db_session, cast.viewer.id, prompt.id, withdrawn=True)
    rev_after_first = first.rev
    second = set_own_question_withdrawn(db_session, cast.viewer.id, prompt.id, withdrawn=True)

    assert first.deleted_at is not None
    assert second.rev == rev_after_first


def test_withdraw_offered_returns_it_to_the_pile(db_session: Session, cast: Cast) -> None:
    prompt = make_prompt(
        db_session,
        cast.journal,
        author_person_id=cast.viewer.id,
        state=PromptState.offered,
        offered_at=utcnow(),
    )

    result = set_own_question_withdrawn(db_session, cast.viewer.id, prompt.id, withdrawn=True)

    assert result.state == PromptState.pile
    assert result.offered_at is None
    assert result.deleted_at is not None


def test_undo_restores(db_session: Session, cast: Cast) -> None:
    prompt = make_prompt(db_session, cast.journal, author_person_id=cast.viewer.id)
    set_own_question_withdrawn(db_session, cast.viewer.id, prompt.id, withdrawn=True)

    restored = set_own_question_withdrawn(db_session, cast.viewer.id, prompt.id, withdrawn=False)

    assert restored.deleted_at is None


def test_undo_after_answer_wins_is_locked(db_session: Session, cast: Cast) -> None:
    prompt = make_prompt(db_session, cast.journal, author_person_id=cast.viewer.id)
    set_own_question_withdrawn(db_session, cast.viewer.id, prompt.id, withdrawn=True)
    db_session.refresh(prompt)
    assert prompt.deleted_at is not None

    entry = create_entry(
        db_session,
        cast.journaler.id,
        cast.journal.id,
        body="the answer",
        answered_prompt_id=prompt.id,
    )
    assert entry.answered_prompt_id == prompt.id

    with pytest.raises(ConflictStateError):
        set_own_question_withdrawn(db_session, cast.viewer.id, prompt.id, withdrawn=False)

    db_session.rollback()
    db_session.refresh(prompt)
    assert prompt.deleted_at is not None
    assert prompt.state == PromptState.answered


def test_commit_unless_answered_refuses_a_concurrent_answer(
    db_session: Session, cast: Cast
) -> None:
    prompt = make_prompt(
        db_session, cast.journal, author_person_id=cast.viewer.id, template_text="Original?"
    )
    loaded = db_session.get(Prompt, prompt.id)
    assert loaded is not None

    with db_module.session_scope() as other:
        other_prompt = other.get(Prompt, prompt.id)
        assert other_prompt is not None
        other_prompt.state = PromptState.answered
        other.commit()

    loaded.template_text = "Changed?"
    with pytest.raises(ConflictStateError):
        authoring._commit_unless_answered(db_session, loaded)

    with db_module.session_scope() as fresh:
        refreshed = fresh.get(Prompt, prompt.id)
        assert refreshed is not None
        assert refreshed.template_text == "Original?"


def test_set_own_question_withdrawn_refuses_a_concurrent_answer(
    db_session: Session, cast: Cast
) -> None:
    """The withdraw call site must itself route through `_commit_unless_answered`'s race
    check, not just the pre-flush `is_locked` guard: a stale-read withdraw that started before
    an answer landed must still lose, exactly as an edit does. `test_undo_after_answer_wins_
    is_locked` only exercises the sequential, already-refreshed case where `is_locked` short-
    circuits before `_commit_unless_answered` is ever reached — this covers the actual race
    window a refactor of `set_own_question_withdrawn` could silently drop.
    """
    prompt = make_prompt(
        db_session, cast.journal, author_person_id=cast.viewer.id, template_text="Original?"
    )
    loaded = db_session.get(Prompt, prompt.id)
    assert loaded is not None

    with db_module.session_scope() as other:
        other_prompt = other.get(Prompt, prompt.id)
        assert other_prompt is not None
        other_prompt.state = PromptState.answered
        other.commit()

    with pytest.raises(ConflictStateError):
        set_own_question_withdrawn(db_session, cast.viewer.id, prompt.id, withdrawn=True)

    with db_module.session_scope() as fresh:
        refreshed = fresh.get(Prompt, prompt.id)
        assert refreshed is not None
        assert refreshed.deleted_at is None
        assert refreshed.state == PromptState.answered


def test_edit_refuses_a_concurrent_withdraw(db_session: Session, cast: Cast) -> None:
    """The same race window `_commit_unless_answered` closes for an answer must also close for
    a withdraw: a reword that started before a withdraw landed must not survive it, or the
    trashed row would end up with edited text — silently breaking `edit_own_question`'s own
    stale-read precondition ("must not be trashed")."""
    prompt = make_prompt(
        db_session, cast.journal, author_person_id=cast.viewer.id, template_text="Original?"
    )
    loaded = db_session.get(Prompt, prompt.id)
    assert loaded is not None

    with db_module.session_scope() as other:
        other_prompt = other.get(Prompt, prompt.id)
        assert other_prompt is not None
        set_own_question_withdrawn(other, cast.viewer.id, other_prompt.id, withdrawn=True)

    loaded.template_text = "Changed?"
    with pytest.raises(ConflictStateError):
        authoring._commit_unless_answered(db_session, loaded, guard_trash=True)

    with db_module.session_scope() as fresh:
        refreshed = fresh.get(Prompt, prompt.id)
        assert refreshed is not None
        assert refreshed.template_text == "Original?"
        assert refreshed.deleted_at is not None


def test_asker_cannot_restore_journaler_retired_question(db_session: Session, cast: Cast) -> None:
    """BACKLOG #36: only whoever trashed a question can bring it back."""
    prompt = make_prompt(db_session, cast.journal, author_person_id=cast.viewer.id)
    retire_prompt(db_session, cast.journaler.id, cast.journal.id, prompt.id)

    with pytest.raises(ConflictStateError):
        set_own_question_withdrawn(db_session, cast.viewer.id, prompt.id, withdrawn=False)

    db_session.refresh(prompt)
    assert prompt.deleted_at is not None
    assert prompt.deleted_by_person_id == cast.journaler.id


def test_asker_can_undo_own_withdrawal(db_session: Session, cast: Cast) -> None:
    prompt = make_prompt(db_session, cast.journal, author_person_id=cast.viewer.id)
    set_own_question_withdrawn(db_session, cast.viewer.id, prompt.id, withdrawn=True)
    assert prompt.deleted_by_person_id == cast.viewer.id

    restored = set_own_question_withdrawn(db_session, cast.viewer.id, prompt.id, withdrawn=False)

    assert restored.deleted_at is None
    assert restored.deleted_by_person_id is None


def test_asker_cannot_restore_pre_migration_trashed_row(db_session: Session, cast: Cast) -> None:
    prompt = make_prompt(db_session, cast.journal, author_person_id=cast.viewer.id)
    prompt.deleted_at = utcnow()
    db_session.commit()
    assert prompt.deleted_by_person_id is None

    with pytest.raises(ConflictStateError):
        set_own_question_withdrawn(db_session, cast.viewer.id, prompt.id, withdrawn=False)
