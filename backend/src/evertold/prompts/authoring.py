"""The asker's own changes to a question they asked: reword it, or take it back.

Every write here is allowed only until the question is answered — after that the wording and
the withdrawal are both frozen, because the answer is a memory written against those exact
words. The guard is author-based (`author_person_id == caller`, plus a live grant), unlike
`actions.py`, which is the Journaler's door onto the questions in their pile. A Journaler who
wrote their own question passes here as its author, the same as a Viewer does.

No hard deletes: withdrawing a question is `soft_delete` into the 30-day trash, and Undo is the
same verb with `withdrawn=False`.
"""

import logging

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals.service import ConflictStateError, NotFoundError
from evertold.models import Prompt, PromptState
from evertold.prompts.composition import clean_question_text, render_asked_text
from evertold.prompts.guards import _require_reader
from evertold.prompts.render import _provenance
from evertold.sync.revision import restore, soft_delete

logger = logging.getLogger(__name__)

_LOCKED = "This question has been answered, so it can't be changed now."
_NOT_FOUND = "We couldn't find that question."
_REMOVED_BY_WRITER = "This question was set aside in the journal, so it can't be brought back."


def is_locked(prompt: Prompt) -> bool:
    """The one lock predicate: an answered question can no longer be reworded or withdrawn.

    Its client twin is `frontend/src/lib/viewer/asks.ts::canChangeAsk` (phase 2) — both sides
    must agree on where the lock falls, so both read this single rule.

    "Lock once offered" was considered and rejected with the user: an offered question has not
    been answered yet, and a typo the asker spots that morning should still be fixable.
    """
    return prompt.state is PromptState.answered


def _require_own_question(session: Session, person_id: str, prompt_id: str) -> Prompt:
    """Load a question the caller themselves asked, or raise NotFound.

    "Not yours" and "does not exist" are deliberately the same outcome: distinguishing them
    would turn this door into an existence oracle for prompt ids, exactly the reasoning in
    `journals.service._require_journaler`. A fan-out template row is scaffolding, never a
    question anyone asked, so it is NotFound here too.

    The grant is re-checked through `_require_reader`, so a Viewer whose access was revoked
    cannot keep editing the questions they asked while they still had it.
    """
    prompt = session.get(Prompt, prompt_id)
    if (
        prompt is None
        or prompt.author_person_id != person_id
        or prompt.state is PromptState.template
    ):
        raise NotFoundError(_NOT_FOUND)
    _require_reader(session, person_id, prompt.journal_id)
    return prompt


def _commit_unless_answered(session: Session, prompt: Prompt, *, guard_trash: bool = False) -> None:
    """Commit this asker's write, unless an answer — or, for a reword, a trash — beat it to the row.

    The invariant: a Journaler's answer and the asker's edit/withdraw of the same question race,
    and the answer must always win. `db.py` uses pysqlite's legacy transaction control, which
    only BEGINs ahead of DML — so `_require_own_question`'s `session.get` ran with **no
    transaction open**, and an answer (`journals.service.create_entry` flipping `state`)
    committed after that read would otherwise be silently overwritten by this one.

    `flush()` issues the UPDATE (and `sync.revision.next_rev`'s counter UPDATE), which BEGINs
    and takes SQLite's single write lock. From then on no other writer can commit until this
    transaction ends, so the re-check below is the last word. It is a **column** select, not an
    entity select: an entity select would hand back the stale identity-map copy of this very
    prompt and see nothing. The column select goes to the database and sees every commit that
    landed first.

    If another writer commits inside that window, SQLite raises SQLITE_BUSY_SNAPSHOT as an
    `OperationalError`; the push fails, the client retries, and the retry — reading the now
    committed `answered` — is refused cleanly. That is safe: nothing was written.

    `guard_trash` closes the same race for `deleted_at`, but only `edit_own_question` may pass
    it: a reword's own flush never touches `deleted_at`, so seeing it set here can only mean a
    concurrent withdraw or retire landed first, which `edit_own_question`'s precondition already
    refuses on a stale read. `set_own_question_withdrawn` must never pass it — its own flush is
    what sets or clears `deleted_at`, so this same re-check would veto its own intended commit.
    """
    session.flush()
    state, deleted_at = session.execute(
        sa.select(Prompt.state, Prompt.deleted_at).where(Prompt.id == prompt.id)
    ).one()
    if state == PromptState.answered:
        session.rollback()
        raise ConflictStateError(_LOCKED)
    if guard_trash and deleted_at is not None:
        session.rollback()
        raise ConflictStateError("This question was removed — bring it back first.")
    session.commit()


def edit_own_question(session: Session, person_id: str, prompt_id: str, *, text: str) -> Prompt:
    """Reword a question the caller asked, re-rendering it against the journal's facts.

    The new words go through the same 1–280 rule and the same fan-out refusal as the original
    ask (`composition.clean_question_text` / `render_asked_text`), so a reword can never smuggle
    in something the ask itself would have been refused.

    A withdrawn question is refused rather than silently restored: bringing it back is the
    asker's own deliberate Undo, not a side effect of fixing a typo.
    """
    prompt = _require_own_question(session, person_id, prompt_id)
    if prompt.deleted_at is not None:
        raise ConflictStateError("This question was removed — bring it back first.")
    if is_locked(prompt):
        raise ConflictStateError(_LOCKED)
    cleaned = clean_question_text(text)
    # A replayed op or an edit that changed nothing must not burn a `rev` and push a no-op
    # change to every client.
    if cleaned == prompt.template_text:
        return prompt
    result = render_asked_text(session, prompt.journal_id, cleaned)
    prompt.template_text = cleaned
    prompt.rendered_text = result.text
    prompt.render_context = _provenance(result, era=None)
    _commit_unless_answered(session, prompt, guard_trash=True)
    logger.info("Asker %s reworded prompt %s", person_id, prompt.id)
    return prompt


def set_own_question_withdrawn(
    session: Session, person_id: str, prompt_id: str, *, withdrawn: bool
) -> Prompt:
    """Take back a question the caller asked, or bring it back — one desired-state verb.

    Desired-state rather than a `withdraw`/`restore` pair because the client outbox coalesces
    same-action ops in place (the reaction `set` precedent): a tap-untap-tap must arrive as one
    op whose payload is the state the asker last chose, not a sequence that can misorder.

    Ownership rule (BACKLOG #36): only the person who trashed a question can bring it back. A
    question the Journaler (or a Steward on their behalf) retired stays retired, and so does a
    row trashed before `deleted_by_person_id` existed (NULL fails closed).
    """
    prompt = _require_own_question(session, person_id, prompt_id)
    # Already in the desired state — a replay, or a coalesced tap-untap. Deliberately **before**
    # the lock check: re-sending `withdrawn=True` for a question that was withdrawn and then
    # answered anyway is a harmless no-op, not something to reject.
    if (prompt.deleted_at is not None) == withdrawn:
        return prompt
    if is_locked(prompt):
        raise ConflictStateError(_LOCKED)
    if withdrawn:
        if prompt.state is PromptState.offered:
            # Back to the pile before it goes to the trash: otherwise Undo would restore a
            # second live `offered` prompt next to the one the cadence drew meanwhile — the
            # invariant `lifecycle._journal_offer_lock` protects.
            prompt.state = PromptState.pile
            prompt.offered_at = None
        soft_delete(prompt)
        prompt.deleted_by_person_id = person_id
    else:
        if prompt.deleted_by_person_id != person_id:
            raise ConflictStateError(_REMOVED_BY_WRITER)
        restore(prompt)
        prompt.deleted_by_person_id = None
    _commit_unless_answered(session, prompt)
    logger.info(
        "Asker %s %s prompt %s", person_id, "withdrew" if withdrawn else "restored", prompt.id
    )
    return prompt
