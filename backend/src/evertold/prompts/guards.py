"""Shared guards for every prompt write: who may act, and on which prompt.

Split out of `prompts/service.py` so both `prompts/actions.py` (answer / skip / snooze /
return / retire) and `prompts/pile.py` (`reorder_custom`) can share one `_require_prompt`
without either importing the other. The 404-vs-403 oracle reasoning lives in the docstrings
below and in `journals.service._require_journaler`.
"""

from sqlalchemy.orm import Session

from evertold.journals.service import (
    ConflictStateError,
    NotFoundError,
    _has_grant,
    _require_journaler,
)
from evertold.models import Journal, Prompt, PromptState


def _require_prompt(
    session: Session,
    person_id: str,
    journal_id: str,
    prompt_id: str,
    *,
    allow_trashed: bool = False,
) -> Prompt:
    """Guard the caller writes this journal, then load a prompt that belongs to it.

    A prompt whose id is unknown *or* lives in another journal is the same NotFound outcome:
    telling them apart would let a journaler probe another journal's prompt ids. Trashed
    prompts are rejected for mutation (mirroring `_require_writable_entry`); only `retire`
    passes `allow_trashed` so it can stay idempotent.
    """
    _require_journaler(session, person_id, journal_id)
    prompt = session.get(Prompt, prompt_id)
    if prompt is None or prompt.journal_id != journal_id:
        raise NotFoundError("We couldn't find that question.")
    if prompt.deleted_at is not None and not allow_trashed:
        raise ConflictStateError("This question is in the trash — restore it first.")
    # A fan-out parent is scaffolding, never a question the Journaler answers/skips/snoozes.
    # It is hidden from every list, so a journaler action can only reach one by a hand-crafted
    # id — refuse it rather than letting the template row be answered or retired.
    if prompt.state is PromptState.template:
        raise ConflictStateError("That's the template behind a set of questions, not a question.")
    return prompt


def _require_reader(session: Session, person_id: str, journal_id: str) -> Journal:
    """Guard that the caller may *read* this journal — the read-side twin of `_require_journaler`.

    Journaler or grant-holder passes; anyone else gets NotFound, never Forbidden. A 403 on a
    real journal id next to a 404 on a fake one is an existence oracle, exactly the reasoning
    in `_require_journaler`'s docstring — a stranger must not be able to enumerate journals by
    asking questions of them.

    Grant *role* is deliberately not checked, matching `visible_entry_filter`: a Steward's
    grant reads like a Viewer's, and a Steward composing into a pile is an established path
    (`/api/admin/...`) rather than something to forbid here.
    """
    journal = session.get(Journal, journal_id)
    if journal is None:
        raise NotFoundError("We couldn't find that journal.")
    if journal.journaler_person_id != person_id and not _has_grant(session, journal_id, person_id):
        raise NotFoundError("We couldn't find that journal.")
    return journal
