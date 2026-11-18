"""Journaler state transitions on one prompt: answer, skip, snooze, return, retire.

Split out of `prompts/service.py`. Every function here takes a `person_id` and goes through
`guards._require_prompt` — these are the per-caller writes, as opposed to the system functions
in `prompts/lifecycle.py` that decide what to surface with no person in scope. No hard deletes:
`retire_prompt` soft-deletes into the 30-day trash.
"""

import logging
from datetime import datetime

from sqlalchemy.orm import Session

from evertold.journals.service import ConflictStateError
from evertold.models import Prompt, PromptState, utcnow
from evertold.prompts.guards import _require_prompt
from evertold.sync.revision import soft_delete

logger = logging.getLogger(__name__)


def answer_prompt(
    session: Session, person_id: str, journal_id: str, prompt_id: str, entry_id: str
) -> Prompt:
    """Mark a prompt answered. Idempotent; the entry->prompt link lives on the entry.

    `entry_id` is the entry that answered it — recorded on the entry's `answered_prompt_id` by
    the entry service (phase 4), logged here for traceability.
    """
    prompt = _require_prompt(session, person_id, journal_id, prompt_id)
    if prompt.state is not PromptState.answered:
        prompt.state = PromptState.answered
        session.commit()
        logger.info("Answered prompt %s with entry %s", prompt.id, entry_id)
    return prompt


def skip_prompt(session: Session, person_id: str, journal_id: str, prompt_id: str) -> Prompt:
    """Skip a prompt for good. Idempotent."""
    prompt = _require_prompt(session, person_id, journal_id, prompt_id)
    if prompt.state is not PromptState.skipped:
        prompt.state = PromptState.skipped
        session.commit()
        logger.info("Skipped prompt %s", prompt.id)
    return prompt


def snooze_prompt(
    session: Session, person_id: str, journal_id: str, prompt_id: str, *, until: datetime
) -> Prompt:
    """Snooze a prompt until a future, timezone-aware time.

    A naive or past `until` is rejected as a `ConflictStateError` rather than trusted: a naive
    value would raise deep in the flush (UTCDateTime forbids them), and a past one would wake
    instantly on the next cadence tick, which is never what a snooze means.
    """
    prompt = _require_prompt(session, person_id, journal_id, prompt_id)
    if until.tzinfo is None:
        raise ConflictStateError("A snooze needs a time with a timezone.")
    if until <= utcnow():
        raise ConflictStateError("A snooze has to be for a time in the future.")
    prompt.state = PromptState.snoozed
    prompt.snooze_until = until
    session.commit()
    logger.info("Snoozed prompt %s until %s", prompt.id, until)
    return prompt


def return_to_pile(session: Session, person_id: str, journal_id: str, prompt_id: str) -> Prompt:
    """Drop a question back onto the pile — the move behind "a different question".

    Clears `offered_at` so it is no longer "today's", but leaves it eligible to resurface on a
    later draw rather than skipping it away.
    """
    prompt = _require_prompt(session, person_id, journal_id, prompt_id)
    prompt.state = PromptState.pile
    prompt.offered_at = None
    session.commit()
    logger.info("Returned prompt %s to the pile", prompt.id)
    return prompt


def retire_prompt(session: Session, person_id: str, journal_id: str, prompt_id: str) -> Prompt:
    """Retire a prompt to the 30-day trash (soft delete). Idempotent; never a hard delete.

    Stamps `deleted_by_person_id` with `person_id`. The admin path passes the journal's
    Journaler id, so a Steward's retire counts as the writer's: the asker cannot undo it.
    """
    prompt = _require_prompt(session, person_id, journal_id, prompt_id, allow_trashed=True)
    if prompt.deleted_at is None:
        soft_delete(prompt)
        prompt.deleted_by_person_id = person_id
        session.commit()
        logger.info("Retired prompt %s", prompt.id)
    return prompt
