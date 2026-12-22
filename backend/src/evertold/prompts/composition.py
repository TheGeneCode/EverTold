"""Every path that creates a question: the Steward's, the Journaler's, the Viewer's, fan-out.

Split out of `prompts/service.py`. `compose_question` remains the single door REST and sync
push share; `compose_custom` stays separate as the Steward path, where the author is somebody
other than the caller. `_next_custom_position` lives here because only these composers use it —
see the patching caveat in `prompts/service.py`'s docstring for why the concurrency tests must
patch it on *this* module.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals.service import (
    ConflictStateError,
    NotFoundError,
    _require_journaler,
    get_entry,
)
from evertold.models import Journal, Prompt, PromptSource, PromptState, PromptVisibility
from evertold.models.base import new_id
from evertold.notifications import service as notifications
from evertold.prompts.guards import _require_reader
from evertold.prompts.render import _provenance, journal_context
from evertold.prompts.tellings import require_joinable_group
from evertold.prompts.template import FanoutInstance, RenderResult, expand, is_fanout, render

logger = logging.getLogger(__name__)

#: Matches `ViewerAskIn.text` (api/schemas/prompts.py) and PromptComposer.svelte's MAX_LENGTH.
QUESTION_MAX_LENGTH = 280


def clean_question_text(text: str) -> str:
    """A self-composed question's words, stripped, or a refusal.

    The REST route gets this rule from `ViewerAskIn`; the sync `create` and `update` ops carry a
    free-form payload that no schema validates, so without this a 5,000-character or
    whitespace-only question could reach an elder's pile through the outbox. The length check
    is on the raw string, matching `ViewerAskIn`'s `max_length`, which Pydantic applies before
    the strip validator.

    `ConflictStateError`, not a new type: every sync-rejectable domain error is in
    `sync/push.py::_REJECTABLE`, and a bad text must reject exactly one op, not the batch.
    """
    if len(text) > QUESTION_MAX_LENGTH:
        raise ConflictStateError("That question is too long — try saying it in fewer words.")
    cleaned = text.strip()
    if not cleaned:
        raise ConflictStateError("A question needs some words in it.")
    return cleaned


def _next_custom_position(session: Session, journal_id: str) -> int:
    """One past the bottom of this journal's live custom pile — where a new question lands.

    Shared by `compose_custom` and `compose_fanout` so "added questions go to the bottom" is
    one rule with one query, not two that could drift apart.
    """
    max_position = session.execute(
        sa.select(sa.func.max(Prompt.position)).where(
            Prompt.journal_id == journal_id,
            Prompt.source == PromptSource.custom,
            Prompt.deleted_at.is_(None),
        )
    ).scalar_one_or_none()
    return 0 if max_position is None else max_position + 1


def _build_custom_prompt(
    session: Session,
    journal_id: str,
    *,
    text: str,
    author_person_id: str,
    prompt_id: str | None = None,
    telling_group_id: str | None = None,
) -> Prompt:
    """Render, position and `session.add` one custom prompt. No guard, no commit, no notice."""
    result = render(text, journal_context(session, journal_id))
    prompt = Prompt(
        **({"id": prompt_id} if prompt_id is not None else {}),
        journal_id=journal_id,
        author_person_id=author_person_id,
        source=PromptSource.custom,
        state=PromptState.pile,
        template_text=text,
        rendered_text=result.text,
        render_context=_provenance(result, era=None),
        position=_next_custom_position(session, journal_id),
        telling_group_id=telling_group_id,
    )
    session.add(prompt)
    return prompt


def compose_custom(
    session: Session,
    person_id: str,
    journal_id: str,
    *,
    text: str,
    author_person_id: str,
    prompt_id: str | None = None,
) -> Prompt:
    """Add a journaler-written question to the bottom of the custom pile.

    The text is rendered against the journal's own facts, so a Steward's `{name}` or
    `{hometown}` in a hand-written question becomes concrete: `template_text` keeps the
    authored token, `rendered_text` keeps the sentence, and `render_context` records the
    provenance. When a token cannot resolve the **degraded** text is stored anyway with the
    unmet tokens recorded in `render_context["missing"]` — the words were deliberately typed
    and must never be thrown away (CLAUDE.md "a local unsynced draft must never be silently
    lost"); the composer surfaces the gap rather than the service refusing the write.

    A fan-out template (`{each sibling}`) is rejected here: one composed question cannot become
    four rows down this path. Phase 6's preview/queue endpoint is the answer, and the copy says
    so. The new position is one past the highest existing custom position so it lands last.
    `prompt_id` lets the sync push path use the client-minted id (see
    `journals.service.create_entry`'s `entry_id`), so a row keeps one identity from the first
    keystroke through the sync that lands it; the caller (sync push) is responsible for the
    replay-duplicate check, since a colliding id here would otherwise raise an IntegrityError
    instead of a clean `duplicate`.
    """
    _require_journaler(session, person_id, journal_id)
    if is_fanout(text):
        raise ConflictStateError(
            "That question asks about each person — use the preview to add them."
        )
    prompt = _build_custom_prompt(
        session, journal_id, text=text, author_person_id=author_person_id, prompt_id=prompt_id
    )
    session.commit()
    logger.info(
        "Composed custom prompt %s in journal %s (position %d)",
        prompt.id,
        journal_id,
        prompt.position,
    )
    # After the commit, not before: the notification is a record that the question exists, and
    # a row pointing at a prompt that rolled back would be a row `list_for` can never resolve.
    notifications.record_question(session, prompt)
    return prompt


def compose_shared(
    session: Session, journals: Sequence[Journal], *, text: str, author_person_id: str
) -> list[Prompt]:
    """One Steward question into several Journalers' piles, linked as one shared question.

    All-or-nothing: one commit, so a family never ends up with the question in two of three
    piles. Each copy renders against its own journal's facts, so `{name}` reads correctly in
    each. Fan-out is refused — a preview is per journal, and four journals' siblings in one
    unpreviewed action is the surprise the preview exists to prevent.
    """
    if len({journal.id for journal in journals}) < 2:
        raise ConflictStateError("Choose at least two people to ask.")
    if is_fanout(text):
        raise ConflictStateError(
            "That question asks about each person — ask it on each journal's own page."
        )
    for journal in journals:
        _require_journaler(session, journal.journaler_person_id, journal.id)
    group_id = new_id()
    prompts = [
        _build_custom_prompt(
            session,
            journal.id,
            text=text,
            author_person_id=author_person_id,
            telling_group_id=group_id,
        )
        for journal in journals
    ]
    session.commit()
    logger.info("Composed shared question %s into %d journals", group_id, len(prompts))
    for prompt in prompts:
        notifications.record_question(session, prompt)
    return prompts


def render_asked_text(session: Session, journal_id: str, text: str) -> RenderResult:
    """How a family member's question will read in the pile, or a refusal if it fans out.

    Shared by `compose_viewer_prompt` and `authoring.edit_own_question`, so a reworded question
    obeys the rules the original did: no fan-out (a Viewer has no preview), and a degraded
    render is stored rather than refused.
    """
    if is_fanout(text):
        raise ConflictStateError("That question asks about each person — ask about one at a time.")
    return render(text, journal_context(session, journal_id))


def compose_viewer_prompt(
    session: Session,
    person_id: str,
    journal_id: str,
    *,
    text: str,
    about_entry_id: str | None = None,
    prompt_id: str | None = None,
    visibility: PromptVisibility = PromptVisibility.public,
    telling_group_id: str | None = None,
) -> Prompt:
    """A question a family member asks — free-standing, or a follow-up on one entry.

    The Viewer counterpart to `compose_custom`, sharing its render/position/provenance rules so
    a question from Ruth sits in the same pile, in the same order, rendered by the same engine
    as one the Journaler wrote. Three things differ, and only three:

    * **The guard is `_require_reader`, not `_require_journaler`.** Asking is what a grant is
      *for*; writing entries is not.
    * **`source` is derived, never trusted.** `about_entry_id` present -> `followup`, absent ->
      `custom`. A client cannot declare itself a follow-up without naming an entry.
    * **A follow-up's entry must be one the asker can currently see**, resolved through
      `journals.service.get_entry` so the visibility predicate decides. An entry in another
      journal, a private one, a draft, or a trashed one is the same NotFound as a nonexistent
      id — otherwise this endpoint would be an existence oracle for entries.

    The text renders against the *journal's* facts (`journal_context`), so a `{name}` a Viewer
    happens to type still resolves even though Viewers cannot read life facts and get no
    preview. As in `compose_custom`, a degraded render is stored rather than refused: the
    words were deliberately typed and must never be thrown away.

    Fan-out is refused. A Viewer has no preview, and turning one unpreviewed box into four
    questions in an elder's pile is precisely the surprise the preview exists to prevent.

    * **A Viewer's question carries a visibility, and it defaults to `public`.** The column
      default is `private` (see `models/prompt.py::PromptVisibility`) precisely so that every
      *other* creation path stays invisible to Viewers; this door is the one place a family
      member is choosing an audience, and public is what stops three grandchildren asking the
      same thing in the same week. The choice is made once, at ask time, and never changes.
    * A shared question carries `telling_group_id`; `prompts/tellings.py::require_joinable_group`
      decides who may reuse one.

    The text is cleaned (`clean_question_text`) on this door, so the outbox path obeys the same
    1–280 rule as REST.
    """
    _require_reader(session, person_id, journal_id)
    text = clean_question_text(text)
    if telling_group_id is not None:
        if about_entry_id is not None:
            raise ConflictStateError("A question about one story goes to the person who wrote it.")
        require_joinable_group(session, person_id, journal_id, telling_group_id)
    result = render_asked_text(session, journal_id, text)
    if about_entry_id is not None:
        entry = get_entry(session, person_id, about_entry_id)
        if entry.journal_id != journal_id:
            # Same outcome as an unreadable entry on purpose: telling a caller "that entry is
            # real but lives elsewhere" leaks which ids exist.
            raise NotFoundError("We couldn't find that entry.")
    position = _next_custom_position(session, journal_id)
    prompt = Prompt(
        **({"id": prompt_id} if prompt_id is not None else {}),
        journal_id=journal_id,
        author_person_id=person_id,
        source=PromptSource.followup if about_entry_id is not None else PromptSource.custom,
        state=PromptState.pile,
        visibility=visibility,
        about_entry_id=about_entry_id,
        telling_group_id=telling_group_id,
        template_text=text,
        rendered_text=result.text,
        render_context=_provenance(result, era=None),
        position=position,
    )
    session.add(prompt)
    session.commit()
    logger.info(
        "Composed %s prompt %s in journal %s by %s (%s)",
        prompt.source,
        prompt.id,
        journal_id,
        person_id,
        prompt.visibility,
    )
    # After the commit, not before: the notification is a record that the question exists, and
    # a row pointing at a prompt that rolled back would be a row `list_for` can never resolve.
    notifications.record_question(session, prompt)
    return prompt


def compose_question(
    session: Session,
    person_id: str,
    journal_id: str,
    *,
    text: str,
    about_entry_id: str | None = None,
    prompt_id: str | None = None,
    visibility: PromptVisibility = PromptVisibility.public,
    telling_group_id: str | None = None,
) -> Prompt:
    """The one door every self-composed question goes through — REST and sync push alike.

    Journaler and Viewer land in the same place because `compose_viewer_prompt`'s guard admits
    both; this alias exists so phase 4's sync `create` op has a single call site and cannot
    drift from what the REST route does. `compose_custom` stays separate: it is the *Steward*
    path, where the author is somebody other than the caller.
    """
    return compose_viewer_prompt(
        session,
        person_id,
        journal_id,
        text=text,
        about_entry_id=about_entry_id,
        prompt_id=prompt_id,
        visibility=visibility,
        telling_group_id=telling_group_id,
    )


@dataclass(frozen=True)
class FanoutPreview:
    """What a fan-out would queue, ready to serialize. Writes nothing.

    A superset of the phase-2 `FanoutPlan`: it also answers "was this a fan-out at all?" and
    carries the plain render for when it was not, because the composer types into one text box
    and shows one preview panel regardless of which kind of template came out of it.
    """

    is_fanout: bool
    relation: str | None
    count: int
    instances: tuple[FanoutInstance, ...]
    resolved: bool
    missing: frozenset[str]
    # The plain render, for a template that turns out not to be a fan-out at all — the
    # composer shows one preview box either way. Empty for a real fan-out, where the
    # per-instance texts are the preview and a plain render (which would strip `{each …}`
    # and leave "A memory of?") would be actively misleading.
    rendered_text: str


def preview_fanout(session: Session, journal_id: str, *, template_text: str) -> FanoutPreview:
    """Plan a composition without writing anything. Safe to call on every keystroke.

    Fan-out is the one composer action that creates more than it shows, so the preview is
    what keeps it from surprising anyone: it says exactly how many questions and exactly
    which ones, before a single row lands in an elder's pile.

    System function with no guard: the routers guard, exactly as `list_pile` and
    `draw_reservoir` do.
    """
    context = journal_context(session, journal_id)
    if not is_fanout(template_text):
        # Not a fan-out: report the plain render's own resolution, not `expand`'s
        # "no `{each …}` here" `resolved=False`, which would read to the composer as a
        # broken template rather than an ordinary one-question compose.
        result = render(template_text, context)
        return FanoutPreview(
            is_fanout=False,
            relation=None,
            count=0,
            instances=(),
            resolved=result.resolved,
            missing=result.missing,
            rendered_text=result.text,
        )
    plan = expand(template_text, context)
    return FanoutPreview(
        is_fanout=True,
        relation=plan.relation,
        count=plan.count,
        instances=plan.instances,
        resolved=plan.resolved,
        missing=plan.missing,
        rendered_text="",
    )


def compose_fanout(
    session: Session,
    person_id: str,
    journal_id: str,
    *,
    template_text: str,
    author_person_id: str,
) -> list[Prompt]:
    """Queue one question per collection member, plus the parent that produced them.

    A non-fan-out template falls through to `compose_custom`, which returns a single-item
    list — the composer calls one endpoint regardless of what was typed. Erroring on that
    common case would be a trap, since the same text box produces both kinds.

    Everything lands in one transaction: an interrupted fan-out that queued two of four
    siblings would be a pile an elder cannot make sense of and a Steward cannot repair.

    Each child freezes `rendered_text` at this instant and records its source fact, so a
    sibling added tomorrow appears in tomorrow's fan-out and nowhere else. That is the whole
    of "collections update later fan-outs, not already-queued ones" — there is no
    re-rendering path to guard.
    """
    _require_journaler(session, person_id, journal_id)
    plan = preview_fanout(session, journal_id, template_text=template_text)

    if not plan.is_fanout:
        return [
            compose_custom(
                session,
                person_id,
                journal_id,
                text=template_text,
                author_person_id=author_person_id,
            )
        ]
    if plan.relation is None and plan.missing == {"multiple_collections"}:
        raise ConflictStateError(
            "A question can ask about one group at a time — try just siblings, or just children."
        )
    if plan.count == 0:
        raise ConflictStateError(
            "We don't know about anyone in that group yet — add them first and try again."
        )

    base_position = _next_custom_position(session, journal_id)
    frozen_missing = sorted(plan.missing)
    try:
        parent = Prompt(
            journal_id=journal_id,
            author_person_id=author_person_id,
            source=PromptSource.custom,
            state=PromptState.template,
            template_text=template_text,
            # A template is its own display text; never blank. The parent is hidden from
            # every list, but a blank `rendered_text` would still be a lie in an export.
            rendered_text=template_text,
            position=0,
            render_context={"relation": plan.relation, "count": plan.count, "engine": 1},
        )
        session.add(parent)
        # Flush for the parent's id before the children reference it. The `before_flush`
        # rev-stamping listener gives every row its own rev (see `test_sync_conventions.py::
        # test_multi_object_flush_gets_distinct_revs`), so parent and children page correctly
        # through the sync cursor — do not try to batch them into one insert.
        session.flush()
        children = [
            Prompt(
                journal_id=journal_id,
                author_person_id=author_person_id,
                source=PromptSource.custom,
                state=PromptState.pile,
                parent_prompt_id=parent.id,
                source_fact_id=instance.fact_id,
                template_text=template_text,
                rendered_text=instance.text,
                position=base_position + index,
                render_context={
                    "fact_ids": list(instance.used_fact_ids),
                    "missing": frozen_missing,
                    "engine": 1,
                },
            )
            for index, instance in enumerate(plan.instances)
        ]
        for child in children:
            session.add(child)
        session.commit()
    except Exception:
        # Four questions or none. Without the rollback a flushed-but-uncommitted parent
        # would still be visible to this session, which is exactly the half-built pile the
        # single transaction exists to prevent.
        session.rollback()
        raise

    logger.info(
        "Composed fan-out parent %s over %d %s in journal %s",
        parent.id,
        plan.count,
        plan.relation,
        journal_id,
    )
    return [parent, *children]
