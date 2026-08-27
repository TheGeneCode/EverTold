"""The offer lifecycle: what question to surface next, and when.

Split out of `prompts/service.py`. These are the **system functions** — no `person_id`, no
guard — that the cadence scheduler and the on-demand draw share, plus the one composite
(`shuffle_current`) that does take a `person_id`. It is the only module in this package that
reaches sideways: `shuffle_current` calls `actions.return_to_pile`, so the import edge runs
lifecycle -> actions and never back.
"""

import logging
import threading
from collections.abc import Iterable
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals.service import _require_journaler
from evertold.models import Prompt, PromptSource, PromptState, ReservoirPrompt, utcnow
from evertold.prompts.actions import return_to_pile
from evertold.prompts.render import _drawable, _era_for, _provenance, journal_context
from evertold.prompts.template import RenderResult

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
