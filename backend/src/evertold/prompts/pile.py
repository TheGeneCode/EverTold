"""Reading the pile, and the one write that only reorders it.

Split out of `prompts/service.py`. Everything here is a query except `reorder_custom`;
`list_asks` is the Viewer's own asked-questions list, which is a read over prompts and so
belongs with the other listings rather than with the composer that creates them.
"""

import logging
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals.service import ConflictStateError, NotFoundError
from evertold.journals.visibility import visible_entry_filter
from evertold.models import Entry, Journal, Prompt, PromptSource, PromptState
from evertold.paging import DEFAULT_PAGE_SIZE, Page, clamp_page_args, paginate
from evertold.prompts.guards import _require_prompt

logger = logging.getLogger(__name__)


def list_pile(session: Session, journal_id: str) -> list[Prompt]:
    """The waiting pile: custom questions (by position) above reservoir ones (by age).

    Includes `pile` and `snoozed` (the caller flags a snoozed one); excludes `offered` —
    the current question is surfaced separately by `current_offered` — and never shows
    answered, skipped, or trashed prompts. The single order_by expresses "custom first":
    custom rows share group 0 and sort by their `position`; reservoir rows sit in group 1
    where `position` is always its 0 default, so they collapse to `created_at` order.
    """
    query = (
        sa.select(Prompt)
        .where(
            Prompt.journal_id == journal_id,
            Prompt.deleted_at.is_(None),
            # `template` fan-out parents are already excluded by this `pile`/`snoozed` filter
            # (a parent is never in either state) — do not widen this `.in_` to admit one.
            Prompt.state.in_((PromptState.pile, PromptState.snoozed)),
        )
        .order_by(
            sa.case((Prompt.source == PromptSource.custom, 0), else_=1),
            Prompt.position,
            Prompt.created_at,
        )
    )
    return list(session.execute(query).scalars())


def list_all_prompts(
    session: Session, journal_id: str, *, limit: int = DEFAULT_PAGE_SIZE, offset: int = 0
) -> Page[Prompt]:
    """Every live prompt in a journal, in whatever state — the Steward's admin view.

    Deliberately wider than `list_pile`, which shows a Journaler only what is still waiting.
    A Steward curating the pile needs to see the whole picture: what is offered right now,
    what was answered, what was skipped or snoozed away. Trashed prompts stay hidden here
    too — retiring is the Steward's own action, and a retired question reappearing in the
    control panel would read as a failed retire.

    Ordering matches `list_pile`'s "custom first" rule so the two screens agree, then groups
    by state so the pile a Steward reorders is contiguous rather than interleaved with
    answered history.

    A `template` fan-out parent is excluded: it is scaffolding that holds the template behind a
    set of questions, not a question a Steward curates. Its children (the concrete questions)
    show here in their own right; the parent never does.

    Bounded, because this list grows for the life of the journal: every cadence offer, every
    viewer ask and every fan-out child lands in it and only trashing removes one. The ordering
    contract above is unchanged — paging is applied after it, so the Steward's first page is
    still "custom first, then grouped by state".
    """
    query = (
        sa.select(Prompt)
        .where(
            Prompt.journal_id == journal_id,
            Prompt.deleted_at.is_(None),
            Prompt.state != PromptState.template,
        )
        .order_by(
            sa.case((Prompt.source == PromptSource.custom, 0), else_=1),
            Prompt.state,
            Prompt.position,
            Prompt.created_at,
            # Reservoir rows share `position == 0`, so two drawn in the same second still tie
            # without this — the phase-1 lesson (see this plan's top-of-file note): an
            # under-determined sort silently drops or duplicates a row once paging spans more
            # than one request.
            Prompt.id,
        )
    )
    limit, offset = clamp_page_args(limit, offset)
    rows = list(session.execute(query.limit(limit + 1).offset(offset)).scalars())
    return paginate(rows, limit=limit, offset=offset)


def journal_for_prompt(session: Session, prompt_id: str) -> Journal:
    """Resolve the journal a prompt belongs to — the Steward's way in to a per-prompt action.

    Every journaler action in this module guards on the *journaler's* person id, because v1
    prompt writes belong to the journal's writer. A Steward administering someone else's pile
    goes through the admin router, which has already proved they are a Steward, and needs the
    journal (and through it its journaler) to satisfy those same guards rather than bypass
    them. An unknown prompt id is the same plain-language NotFound the journaler path gives.
    """
    prompt = session.get(Prompt, prompt_id)
    if prompt is None:
        raise NotFoundError("We couldn't find that question.")
    journal = session.get(Journal, prompt.journal_id)
    if journal is None:
        raise NotFoundError("We couldn't find that question.")
    return journal


@dataclass(frozen=True)
class Ask:
    """One question the caller asked, and the answer if they may read it."""

    prompt: Prompt
    journal_title: str
    journaler_display_name: str
    answer_entry_id: str | None
    answer_entry_title: str | None


def list_asks(
    session: Session, person_id: str, *, limit: int = DEFAULT_PAGE_SIZE, offset: int = 0
) -> Page[Ask]:
    """Every live question this person asked, newest first, with its answer *if visible*.

    The answer is looked up through `visible_entry_filter`, never by id alone. A follow-up
    answered by a `private` entry, by an entry shared with somebody else, or in a journal whose
    grant has since been revoked reports `answer_entry_id is None` — the asker is told nothing,
    not even that an answer exists. That is the phase-8 requirement "if the answer's visibility
    excludes the asker, they simply never hear more", expressed as a property of this query
    rather than as a check a future caller has to remember.

    Trashed and `template` prompts are excluded, matching `list_pile`/`list_all_prompts`.

    Bounded, for the same reason `list_all_prompts` is: an asker's own question list grows for
    as long as they keep asking. The prompt query is fetched at `limit + 1`; the answer lookups
    below run against that same set (a page's worth, not the asker's lifetime), and `paginate`
    trims the finished `Ask` list at the end.
    """
    limit, offset = clamp_page_args(limit, offset)
    prompts = list(
        session.execute(
            sa.select(Prompt)
            .where(
                Prompt.author_person_id == person_id,
                Prompt.deleted_at.is_(None),
                Prompt.state != PromptState.template,
            )
            .order_by(Prompt.created_at.desc(), Prompt.id.desc())
            .limit(limit + 1)
            .offset(offset)
        ).scalars()
    )
    if not prompts:
        return paginate([], limit=limit, offset=offset)

    prompt_by_id = {p.id: p for p in prompts}
    journals = {
        journal.id: journal
        for journal in session.execute(
            sa.select(Journal).where(Journal.id.in_({p.journal_id for p in prompts}))
        ).scalars()
    }
    # One predicate-filtered lookup for the whole page rather than one per prompt. The entry must
    # also live in the *same journal* as the prompt it claims to answer: `answered_prompt_id`
    # carries no FK, so a forged or corrupted value could name a prompt in another journal, and
    # without this an entry the caller may otherwise see would be mislabelled as their answer.
    answers = {
        entry.answered_prompt_id: entry
        for entry in session.execute(
            sa.select(Entry).where(
                Entry.answered_prompt_id.in_([p.id for p in prompts]),
                visible_entry_filter(person_id),
            )
        ).scalars()
        if entry.journal_id == prompt_by_id[entry.answered_prompt_id].journal_id
    }
    asks = [
        Ask(
            prompt=prompt,
            journal_title=journals[prompt.journal_id].title,
            journaler_display_name=journals[prompt.journal_id].journaler_display_name,
            answer_entry_id=answers[prompt.id].id if prompt.id in answers else None,
            answer_entry_title=answers[prompt.id].title if prompt.id in answers else None,
        )
        for prompt in prompts
        if prompt.journal_id in journals
    ]
    return paginate(asks, limit=limit, offset=offset)


def reorder_custom(
    session: Session, person_id: str, journal_id: str, prompt_id: str, *, position: int
) -> Prompt:
    """Move a custom question to a new pile position. Reservoir prompts cannot be reordered."""
    prompt = _require_prompt(session, person_id, journal_id, prompt_id)
    if prompt.source is not PromptSource.custom:
        raise ConflictStateError("Only questions you wrote can be reordered.")
    prompt.position = position
    session.commit()
    logger.info("Reordered prompt %s to position %d", prompt.id, position)
    return prompt
