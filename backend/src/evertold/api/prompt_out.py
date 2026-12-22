"""Turn prompt rows into `PromptOut` for one caller. The only place `also_asked_names` is filled.

`PromptOut.also_asked_names` is writer-only, and every response a Journaler's client writes into
its prompt mirror must carry it — a response without it would replace the mirror row and the
"was asked this too" line would silently vanish. Every Journaler-reachable prompt response calls
through here, so the "does this caller write this journal" rule lives once.
"""

from collections.abc import Sequence

from sqlalchemy.orm import Session

from evertold.api.schemas import PromptOut
from evertold.models import Prompt
from evertold.prompts.tellings import also_asked_names


def prompts_out(
    session: Session, prompts: Sequence[Prompt], *, own: frozenset[str]
) -> list[PromptOut]:
    """Serialise prompts, filling `also_asked_names` only for those in a journal in `own`.

    `own` is `journals_written_by(session, caller_id)`. One sibling query covers the whole
    batch, and none runs when the caller writes none of these journals. A writer's prompt
    outside any group gets `[]`, never `None`.
    """
    written = [p for p in prompts if p.journal_id in own]
    names = also_asked_names(session, written) if written else {}
    return [
        PromptOut.for_reader(
            p,
            sees_facts=p.journal_id in own,
            also_asked=names.get(p.id, []) if p.journal_id in own else None,
        )
        for p in prompts
    ]


def prompt_out(session: Session, prompt: Prompt, *, own: frozenset[str]) -> PromptOut:
    """`prompts_out` for a single prompt."""
    return prompts_out(session, [prompt], own=own)[0]
