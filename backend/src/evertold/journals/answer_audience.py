"""What a question implies about the audience of the entry that answers it."""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from evertold.models import Journal, Prompt, PromptVisibility, Visibility


@dataclass(frozen=True)
class AnswerAudience:
    """The visibility an answering entry starts at, and who it is shared with."""

    visibility: Visibility
    share_person_ids: tuple[str, ...]


#: What an entry that answers nothing in particular starts at: the journal's usual share.
STANDING = AnswerAudience(visibility=Visibility.standing, share_person_ids=())


def audience_for_answer(session: Session, answered_prompt_id: str | None) -> AnswerAudience:
    """The starting audience for an entry answering `answered_prompt_id`.

    A **private** question asked by somebody other than this journal's own Journaler narrows the
    answer to that one asker: `custom`, shared with them alone. Everything else — a public
    question, a reservoir draw, a question the Journaler wrote themselves, a Steward's
    `compose_custom`, or no question at all — starts `standing`, which is exactly today's
    behaviour.

    This is a *starting* audience, never a locked one. `SaveBar.svelte` states it in plain words
    on the composer and mounts `VisibilityOverride.svelte` beside it, because the elder who wrote
    the memory is the one person entitled to decide who keeps it (UX-PRINCIPLES 3, 13).

    The asker-is-the-journaler check is not defensive noise: `give_journal` means one person can
    hold both roles, and narrowing an entry to its own writer would produce a memory nobody can
    read — a share row pointing at the person the `is_journaler` branch already covers.

    The asker-is-a-Steward check exists for the same reason, reached a different way: a
    Steward's `compose_custom` question is administrative, not a family member asking in
    confidence, and `GrantRole.steward` is never actually issued anywhere in this codebase — a
    Steward holds no `Grant` on the journal they administer. Narrowing to them would produce a
    share nobody but the Journaler can read, exactly the "memory nobody can read" failure the
    journaler check above already guards against.
    """
    if answered_prompt_id is None:
        return STANDING
    prompt = session.get(Prompt, answered_prompt_id)
    if prompt is None or prompt.visibility is not PromptVisibility.private:
        return STANDING
    author_id = prompt.author_person_id
    if author_id is None:
        return STANDING
    journal = session.get(Journal, prompt.journal_id)
    if journal is None or journal.journaler_person_id == author_id:
        return STANDING
    if prompt.author_is_steward:
        return STANDING
    return AnswerAudience(visibility=Visibility.custom, share_person_ids=(author_id,))
