"""Shared questions: one question asked of several Journalers, answered as linked tellings."""

from collections import defaultdict
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals.service import ConflictStateError, NotFoundError
from evertold.models import Journal, Person, Prompt

MAX_SHARED_RECIPIENTS = 12


def also_asked_names(session: Session, prompts: Sequence[Prompt]) -> dict[str, list[str]]:
    """Map prompt id -> sorted display names of the *other* Journalers in its group.

    One query for the whole batch, none when no prompt is in a group. A sibling that was
    withdrawn (`deleted_at`) or whose journal is retired is left out. Prompts outside any
    group are absent from the result (callers treat absent as "nobody else").
    """
    groups = {p.telling_group_id for p in prompts if p.telling_group_id}
    if not groups:
        return {}
    rows = session.execute(
        sa.select(Prompt.id, Prompt.telling_group_id, Person.display_name)
        .join(Journal, Journal.id == Prompt.journal_id)
        .join(Person, Person.id == Journal.journaler_person_id)
        .where(
            Prompt.telling_group_id.in_(groups),
            Prompt.deleted_at.is_(None),
            Journal.retired_at.is_(None),
        )
    ).all()
    buckets: defaultdict[str, list[tuple[str, str]]] = defaultdict(list)
    for prompt_id, group_id, name in rows:
        if group_id is not None:
            buckets[group_id].append((prompt_id, name))
    return {
        p.id: sorted(name for pid, name in buckets[group] if pid != p.id)
        for p in prompts
        if (group := p.telling_group_id)
    }


def require_joinable_group(
    session: Session, person_id: str, journal_id: str, group_id: str
) -> None:
    """Refuse a group id this caller may not add a question to.

    Admitted: a group nobody has used yet, or one whose every prompt (trashed included) the
    caller authored — that is how the ordered ops of one shared ask build it up. Refused:
    * any prompt in the group authored by somebody else -> NotFoundError, worded exactly like
      an unreadable journal, so a group id seen on a public prompt is useless to anyone but
      its asker;
    * a prompt in the group already in `journal_id` -> ConflictStateError: one shared
      question reaches each Journaler once.

    Foreign authorship is checked first, over every row, before any same-journal check, so a
    stranger never learns which journals a group reaches.
    """
    rows = session.execute(
        sa.select(Prompt.author_person_id, Prompt.journal_id).where(
            Prompt.telling_group_id == group_id
        )
    ).all()
    if any(author != person_id for author, _ in rows):
        raise NotFoundError("We couldn't save that question.")
    if any(jid == journal_id for _, jid in rows):
        raise ConflictStateError("That question is already waiting for them.")
