"""Prompt domain service: pile ordering, drawing, and every state transition.

Pure functions over a `Session`, no HTTP and no scheduler — exactly the shape of
`journals/service.py`, and for the same reason: phase 3's REST endpoints and phase 4's sync
push path both reuse this, so the rules (journaler-only writes, no hard deletes, no-repeat
draws) live here rather than in a router where sync would skip them.

Two kinds of function live here:

* **System functions** — `list_pile`, `current_offered`, `offer_next`, `draw_reservoir`,
  `wake_due_snoozes` — take no `person_id` and apply no guard. The cadence scheduler (phase 3)
  runs them with no person in scope, and shuffling/offering is a system decision about what to
  surface, not a per-caller write.
* **Journaler actions** — answer / skip / snooze / return-to-pile / compose / reorder / retire
  and the `shuffle_current` composite — take `person_id` and go through `_require_journaler`,
  the same 404-vs-403 oracle guard entry writes use. (The plan sketches these without a
  `person_id`; it is required to honour `test_non_journaler_forbidden`, and matches the entry
  service that phases 3–4 wire alongside this one.)
"""

import logging
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.facts.service import confirmed_facts
from evertold.journals.service import (
    ConflictStateError,
    NotFoundError,
    _has_grant,
    _require_journaler,
    get_entry,
)
from evertold.journals.visibility import visible_entry_filter
from evertold.models import (
    Entry,
    Journal,
    Prompt,
    PromptSource,
    PromptState,
    PromptVisibility,
    ReservoirPrompt,
    utcnow,
)
from evertold.notifications import service as notifications
from evertold.paging import DEFAULT_PAGE_SIZE, Page, clamp_page_args, paginate
from evertold.prompts.agemath import era_range, is_plausible_birth_year
from evertold.prompts.facts import FactContext, build_context
from evertold.prompts.template import FanoutInstance, RenderResult, expand, is_fanout, render
from evertold.sync.revision import soft_delete

logger = logging.getLogger(__name__)

# A never-offered category sorts as "oldest" in the rotation; this aware sentinel lets a
# datetime `min()` compare a real `offered_at` against "never" without a None branch.
_NEVER_OFFERED = datetime.min.replace(tzinfo=UTC)

# States that consume a reservoir prompt for good in a journal. A `pile`/`snoozed` reservoir
# prompt (e.g. one shuffled back) is deliberately not here — it can still be offered again.
_USED_RESERVOIR_STATES = (PromptState.offered, PromptState.answered, PromptState.skipped)

# Serializes the "is one already offered? if not, offer one" gap per journal. The cadence
# tick and an on-demand draw (or shuffle) both read `current_offered` and then decide whether
# to write — two callers on separate threads/sessions can both see "nothing offered yet"
# before either commits, landing two live offered prompts on one journal. `draw_reservoir`
# and `offer_next` deliberately stay unguarded (existing tests call `draw_reservoir`
# back-to-back to exercise no-repeat/rotation logic in isolation), so the lock lives here,
# around the check-then-act callers actually need serialized. In-process only, which is
# sufficient because Evertold runs as a single app container (see docs/ARCHITECTURE.md) — the
# scheduler thread and every FastAPI request thread that could race each other share this
# process. Locks are created lazily and never removed; one per journal that has ever
# contended for a few hundred bytes is immaterial at family scale.
_journal_offer_locks: dict[str, threading.Lock] = {}
_journal_offer_locks_guard = threading.Lock()


def _journal_offer_lock(journal_id: str) -> threading.Lock:
    with _journal_offer_locks_guard:
        return _journal_offer_locks.setdefault(journal_id, threading.Lock())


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


def current_offered(session: Session, journal_id: str) -> Prompt | None:
    """Today's question: the newest live `offered` prompt, or None.

    A future `snooze_until` hides it (an offered prompt snoozed away is not "today's"); a
    null or past `snooze_until` is live.
    """
    now = utcnow()
    query = (
        sa.select(Prompt)
        .where(
            Prompt.journal_id == journal_id,
            Prompt.state == PromptState.offered,
            Prompt.deleted_at.is_(None),
            sa.or_(Prompt.snooze_until.is_(None), Prompt.snooze_until <= now),
        )
        .order_by(Prompt.offered_at.desc())
        .limit(1)
    )
    return session.execute(query).scalar_one_or_none()


def _category_last_offered(session: Session, journal_id: str) -> dict[str, datetime]:
    """Most recent `offered_at` per category in this journal (categorised prompts only)."""
    rows = session.execute(
        sa.select(Prompt.category, sa.func.max(Prompt.offered_at))
        .where(
            Prompt.journal_id == journal_id,
            Prompt.category.is_not(None),
            Prompt.offered_at.is_not(None),
        )
        .group_by(Prompt.category)
    ).all()
    return {category: last for category, last in rows if category is not None}


# `requires_facts` vocabulary in reservoir_seed.json -> the context attribute that satisfies
# it. Kept as a map rather than matching attribute names directly so the seed's human-facing
# wording ("spouse_name") never has to track a refactor of `FactContext`.
_REQUIRED_FACT_FIELDS: dict[str, str] = {
    "name": "name",
    "birth_year": "birth_year",
    "hometown": "hometown",
    "spouse": "spouse",
    "spouse_name": "spouse",
}
_REQUIRED_FACT_COLLECTIONS: dict[str, str] = {
    "sibling": "sibling",
    "siblings": "sibling",
    "child": "child",
    "children": "child",
}


def _fact_present(token: str, context: FactContext) -> bool:
    """Whether a `requires_facts` token is satisfied by this journal's context.

    An unknown token is treated as *unsatisfied* rather than raising: the seed lint pins the
    vocabulary (`test_seed_requires_facts_vocabulary`), so a token that reaches here at all is
    a fixture bug, and quietly dropping the prompt from the draw beats a 500 mid-draw.
    """
    field = _REQUIRED_FACT_FIELDS.get(token)
    if field is not None:
        return getattr(context, field) is not None
    collection = _REQUIRED_FACT_COLLECTIONS.get(token)
    if collection is not None:
        return bool(context.collection(collection))
    return False


def journal_context(session: Session, journal_id: str) -> FactContext:
    """The `FactContext` for one journal. The single place facts become a render input.

    Every render in this module goes through here — the draw, the plain composer, and the
    fan-out preview alike — so "which facts may personalize a prompt" is decided once, by
    `confirmed_facts` (a Viewer's unconfirmed suggestion never reaches an elder's question).
    """
    return build_context(confirmed_facts(session, journal_id))


def _era_for(reservoir: ReservoirPrompt, context: FactContext) -> tuple[int, int] | None:
    """The calendar band this prompt's age tags name for this journal, if computable."""
    if context.birth_year is None or not is_plausible_birth_year(context.birth_year):
        return None
    return era_range(context.birth_year, reservoir.era_min_age, reservoir.era_max_age)


def _drawable(reservoir: ReservoirPrompt, context: FactContext) -> RenderResult | None:
    """The render to queue, or None when this prompt is not drawable for this journal.

    Three gates, cheapest first:

    1. Every name in `requires_facts` is satisfied by the context. This is the seed author's
       explicit declaration and it is checked even when the text happens to render without
       it — "tell me about your sisters" needs sisters whether or not it interpolates one.
    2. A `{era}` token needs a computable band. An era-tagged row without a birth year to
       anchor it stays out of the draw rather than shedding its band to a bare question.
    3. A trial render comes back `resolved`. This is the honest gate: it runs the exact code
       that will produce the stored text, so nothing can pass here and render badly later.

    Fan-out templates never appear in the reservoir and are refused outright — a draw offers
    one question, not four.
    """
    if is_fanout(reservoir.text):
        return None
    if not all(_fact_present(token, context) for token in reservoir.requires_facts):
        return None
    era = _era_for(reservoir, context)
    if "{era}" in reservoir.text and era is None:
        return None
    result = render(reservoir.text, context, era=era)
    if not result.resolved:
        return None
    return result


def _provenance(result: RenderResult, era: tuple[int, int] | None) -> dict[str, Any]:
    """The frozen `render_context`: what fed the text, what stayed unresolved, the era band.

    Written once at queue time and never rewritten, so a fact edited later changes future
    draws and nothing already asked. `engine` is the render engine version, bumped if the
    grammar ever changes in a way a re-render would need to reason about.
    """
    return {
        "fact_ids": list(result.used_fact_ids),
        "missing": sorted(result.missing),
        "era": list(era) if era is not None else None,
        "engine": 1,
    }


def draw_reservoir(
    session: Session, journal_id: str, *, exclude_ids: Iterable[str] = ()
) -> Prompt | None:
    """Offer a fresh reservoir question, personalized and frozen, honouring no-repeat/rotation.

    Skips any reservoir prompt already used up in this journal (offered/answered/skipped) and
    anything in `exclude_ids`. What remains is filtered through `_drawable`, which builds this
    journal's `FactContext` once and keeps only prompts whose required facts are present, whose
    era band resolves if the text asks for one, and which trial-render `resolved` — so an elder
    is never asked about siblings they do not have and never shown a raw `{token}`. Among the
    survivors it rotates categories (the one whose last question here is oldest, or never
    offered) then picks the lowest reservoir id, so a test can pin the result.

    `rendered_text` is **frozen here**: the concrete sentence and the `render_context`
    provenance are written once and never rewritten, so a life fact edited later changes future
    draws and nothing already asked (the "memories are sacred" invariant, applied to the
    personalization engine itself). Returns the created `offered` Prompt, or None when nothing
    is drawable.
    """
    excluded = set(exclude_ids)

    used = set(
        session.execute(
            sa.select(Prompt.reservoir_prompt_id).where(
                Prompt.journal_id == journal_id,
                Prompt.reservoir_prompt_id.is_not(None),
                Prompt.deleted_at.is_(None),
                Prompt.state.in_(_USED_RESERVOIR_STATES),
            )
        ).scalars()
    )
    excluded |= used

    context = journal_context(session, journal_id)
    candidates: list[tuple[ReservoirPrompt, RenderResult]] = [
        (reservoir, result)
        for reservoir in session.execute(sa.select(ReservoirPrompt)).scalars()
        if reservoir.id not in excluded and (result := _drawable(reservoir, context)) is not None
    ]
    if not candidates:
        return None

    last_offered = _category_last_offered(session, journal_id)
    categories = {reservoir.category for reservoir, _ in candidates}
    chosen_category = min(
        categories,
        key=lambda category: (last_offered.get(category, _NEVER_OFFERED), category),
    )
    chosen, result = min(
        (pair for pair in candidates if pair[0].category == chosen_category),
        key=lambda pair: pair[0].id,
    )
    era = _era_for(chosen, context)

    prompt = Prompt(
        journal_id=journal_id,
        source=PromptSource.reservoir,
        state=PromptState.offered,
        offered_at=utcnow(),
        reservoir_prompt_id=chosen.id,
        category=chosen.category,
        template_text=chosen.text,
        rendered_text=result.text,
        render_context=_provenance(result, era),
        position=0,
    )
    session.add(prompt)
    session.commit()
    logger.info(
        "Drew reservoir prompt %s (%s) for journal %s", chosen.id, chosen.category, journal_id
    )
    return prompt


def ensure_offered(session: Session, journal_id: str) -> Prompt | None:
    """Today's question, drawing a fresh one if none is live yet — atomically.

    The choke point behind the on-demand draw: "give me today's question, offering one if
    there isn't one" needs to be a single atomic step, not a `current_offered` read followed
    by a separate `offer_next` write, or a concurrent cadence tick on the same journal could
    interleave between them and offer a second question. See `_journal_offer_lock`.
    """
    with _journal_offer_lock(journal_id):
        current = current_offered(session, journal_id)
        if current is not None:
            return current
        return offer_next(session, journal_id)


def _offer_existing(
    session: Session, journal_id: str, *, source: PromptSource, excluded: set[str]
) -> Prompt | None:
    """Flip the frontmost `pile` prompt of one source to `offered`, or None if there is none."""
    query = (
        sa.select(Prompt)
        .where(
            Prompt.journal_id == journal_id,
            Prompt.source == source,
            Prompt.state == PromptState.pile,
            Prompt.deleted_at.is_(None),
        )
        .order_by(Prompt.position, Prompt.created_at)
        .limit(1)
    )
    if excluded:
        query = query.where(Prompt.id.not_in(excluded))
    prompt = session.execute(query).scalar_one_or_none()
    if prompt is None:
        return None
    prompt.state = PromptState.offered
    prompt.offered_at = utcnow()
    session.commit()
    logger.info("Offered %s pile prompt %s for journal %s", source, prompt.id, journal_id)
    return prompt


def offer_next(
    session: Session,
    journal_id: str,
    *,
    exclude_ids: Iterable[str] = (),
    exclude_reservoir_ids: Iterable[str] = (),
) -> Prompt | None:
    """Choose and offer the next question by precedence: custom pile, reservoir pile, draw.

    A custom question the journaler wrote always beats a reservoir one already waiting, which
    in turn beats drawing a brand-new reservoir prompt. Returns the newly `offered` prompt, or
    None when the pile is empty and the reservoir is exhausted.

    `exclude_ids` are *Prompt* ids skipped by the pile steps; `exclude_reservoir_ids` are
    *ReservoirPrompt* ids skipped by the draw. They are separate id spaces — passing a Prompt
    id as a reservoir exclusion (or vice versa) would silently do nothing — so `shuffle_current`
    supplies each from the right space to honour "a different question, please".
    """
    excluded = set(exclude_ids)
    offered = _offer_existing(session, journal_id, source=PromptSource.custom, excluded=excluded)
    if offered is not None:
        return offered
    offered = _offer_existing(session, journal_id, source=PromptSource.reservoir, excluded=excluded)
    if offered is not None:
        return offered
    return draw_reservoir(session, journal_id, exclude_ids=exclude_reservoir_ids)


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
    result = render(text, journal_context(session, journal_id))
    position = _next_custom_position(session, journal_id)
    prompt = Prompt(
        **({"id": prompt_id} if prompt_id is not None else {}),
        journal_id=journal_id,
        author_person_id=author_person_id,
        source=PromptSource.custom,
        state=PromptState.pile,
        template_text=text,
        rendered_text=result.text,
        render_context=_provenance(result, era=None),
        position=position,
    )
    session.add(prompt)
    session.commit()
    logger.info(
        "Composed custom prompt %s in journal %s (position %d)", prompt.id, journal_id, position
    )
    # After the commit, not before: the notification is a record that the question exists, and
    # a row pointing at a prompt that rolled back would be a row `list_for` can never resolve.
    notifications.record_question(session, prompt)
    return prompt


def compose_viewer_prompt(
    session: Session,
    person_id: str,
    journal_id: str,
    *,
    text: str,
    about_entry_id: str | None = None,
    prompt_id: str | None = None,
    visibility: PromptVisibility = PromptVisibility.public,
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
    """
    _require_reader(session, person_id, journal_id)
    if is_fanout(text):
        raise ConflictStateError("That question asks about each person — ask about one at a time.")
    if about_entry_id is not None:
        entry = get_entry(session, person_id, about_entry_id)
        if entry.journal_id != journal_id:
            # Same outcome as an unreadable entry on purpose: telling a caller "that entry is
            # real but lives elsewhere" leaks which ids exist.
            raise NotFoundError("We couldn't find that entry.")
    result = render(text, journal_context(session, journal_id))
    position = _next_custom_position(session, journal_id)
    prompt = Prompt(
        **({"id": prompt_id} if prompt_id is not None else {}),
        journal_id=journal_id,
        author_person_id=person_id,
        source=PromptSource.followup if about_entry_id is not None else PromptSource.custom,
        state=PromptState.pile,
        visibility=visibility,
        about_entry_id=about_entry_id,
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
    )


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


def retire_prompt(session: Session, person_id: str, journal_id: str, prompt_id: str) -> Prompt:
    """Retire a prompt to the 30-day trash (soft delete). Idempotent; never a hard delete."""
    prompt = _require_prompt(session, person_id, journal_id, prompt_id, allow_trashed=True)
    if prompt.deleted_at is None:
        soft_delete(prompt)
        session.commit()
        logger.info("Retired prompt %s", prompt.id)
    return prompt


def wake_due_snoozes(session: Session, *, journal_id: str | None = None) -> int:
    """Return snoozed prompts whose `snooze_until` has passed to the pile. Returns the count.

    System function (the cadence job calls it): each prompt is woken through the ORM so the
    rev/updated_at stamping listener fires — a bulk `UPDATE` would bypass it and leave every
    synced client blind to the change.
    """
    now = utcnow()
    query = sa.select(Prompt).where(
        Prompt.state == PromptState.snoozed,
        Prompt.snooze_until.is_not(None),
        Prompt.snooze_until <= now,
        Prompt.deleted_at.is_(None),
    )
    if journal_id is not None:
        query = query.where(Prompt.journal_id == journal_id)
    due = list(session.execute(query).scalars())
    for prompt in due:
        prompt.state = PromptState.pile
        prompt.snooze_until = None
    if due:
        session.commit()
        logger.info("Woke %d snoozed prompt(s)", len(due))
    return len(due)


def shuffle_current(session: Session, person_id: str, journal_id: str) -> Prompt | None:
    """ "A different question, please": return today's question and offer a genuinely new one.

    The current question drops back to the pile and the replacing `offer_next` excludes its id,
    so "different" is honoured this turn — but it can still resurface on a future draw. With no
    current question this is a plain `offer_next`.
    """
    _require_journaler(session, person_id, journal_id)
    with _journal_offer_lock(journal_id):
        current = current_offered(session, journal_id)
        if current is None:
            return offer_next(session, journal_id)
        # Exclude the returned prompt from the pile steps *and*, when it was a reservoir draw,
        # its source ReservoirPrompt from the draw — otherwise a fresh draw would re-offer the
        # identical question (a Prompt id means nothing to the reservoir-id filter). May yield
        # None when it was the only drawable question; that honest "nothing different" beats
        # repeating the same one.
        reservoir_exclude = (
            (current.reservoir_prompt_id,) if current.reservoir_prompt_id is not None else ()
        )
        return_to_pile(session, person_id, journal_id, current.id)
        return offer_next(
            session,
            journal_id,
            exclude_ids=(current.id,),
            exclude_reservoir_ids=reservoir_exclude,
        )
