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
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals.service import (
    ConflictStateError,
    NotFoundError,
    _require_journaler,
)
from evertold.models import Journal, Prompt, PromptSource, PromptState, ReservoirPrompt, utcnow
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
    return prompt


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
            Prompt.state.in_((PromptState.pile, PromptState.snoozed)),
        )
        .order_by(
            sa.case((Prompt.source == PromptSource.custom, 0), else_=1),
            Prompt.position,
            Prompt.created_at,
        )
    )
    return list(session.execute(query).scalars())


def list_all_prompts(session: Session, journal_id: str) -> list[Prompt]:
    """Every live prompt in a journal, in whatever state — the Steward's admin view.

    Deliberately wider than `list_pile`, which shows a Journaler only what is still waiting.
    A Steward curating the pile needs to see the whole picture: what is offered right now,
    what was answered, what was skipped or snoozed away. Trashed prompts stay hidden here
    too — retiring is the Steward's own action, and a retired question reappearing in the
    control panel would read as a failed retire.

    Ordering matches `list_pile`'s "custom first" rule so the two screens agree, then groups
    by state so the pile a Steward reorders is contiguous rather than interleaved with
    answered history.
    """
    query = (
        sa.select(Prompt)
        .where(Prompt.journal_id == journal_id, Prompt.deleted_at.is_(None))
        .order_by(
            sa.case((Prompt.source == PromptSource.custom, 0), else_=1),
            Prompt.state,
            Prompt.position,
            Prompt.created_at,
        )
    )
    return list(session.execute(query).scalars())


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


def _is_variable_bearing(reservoir: ReservoirPrompt) -> bool:
    """Whether a reservoir prompt needs the phase-7 template engine.

    Excluded from the draw until then: a non-empty `requires_facts`, or a `{…}` token in the
    text that would otherwise surface to an elder unresolved.
    """
    return bool(reservoir.requires_facts) or "{" in reservoir.text


def draw_reservoir(
    session: Session, journal_id: str, *, exclude_ids: Iterable[str] = ()
) -> Prompt | None:
    """Offer a fresh reservoir question, respecting no-repeat and category rotation.

    Skips any reservoir prompt already used up in this journal (offered/answered/skipped),
    anything in `exclude_ids`, and every variable-bearing prompt (phase 7). Among what
    remains it rotates categories — drawing from the category whose last question in this
    journal is oldest, or which has never been offered — then picks the lowest reservoir id
    in that category, so a test can pin the result. Returns the created `offered` Prompt, or
    None when nothing is drawable.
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

    candidates = [
        reservoir
        for reservoir in session.execute(sa.select(ReservoirPrompt)).scalars()
        if reservoir.id not in excluded and not _is_variable_bearing(reservoir)
    ]
    if not candidates:
        return None

    last_offered = _category_last_offered(session, journal_id)
    categories = {reservoir.category for reservoir in candidates}
    chosen_category = min(
        categories,
        key=lambda category: (last_offered.get(category, _NEVER_OFFERED), category),
    )
    chosen = min(
        (reservoir for reservoir in candidates if reservoir.category == chosen_category),
        key=lambda reservoir: reservoir.id,
    )

    prompt = Prompt(
        journal_id=journal_id,
        source=PromptSource.reservoir,
        state=PromptState.offered,
        offered_at=utcnow(),
        reservoir_prompt_id=chosen.id,
        category=chosen.category,
        template_text=chosen.text,
        rendered_text=chosen.text,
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

    `rendered_text` mirrors `template_text` verbatim in v1 (no personalization yet). The new
    position is one past the highest existing custom position so it lands last. `prompt_id`
    lets the sync push path use the client-minted id (see `journals.service.create_entry`'s
    `entry_id`), so a row keeps one identity from the first keystroke through the sync that
    lands it; the caller (sync push) is responsible for the replay-duplicate check, since a
    colliding id here would otherwise raise an IntegrityError instead of a clean `duplicate`.
    """
    _require_journaler(session, person_id, journal_id)
    max_position = session.execute(
        sa.select(sa.func.max(Prompt.position)).where(
            Prompt.journal_id == journal_id,
            Prompt.source == PromptSource.custom,
            Prompt.deleted_at.is_(None),
        )
    ).scalar_one_or_none()
    position = 0 if max_position is None else max_position + 1
    prompt = Prompt(
        **({"id": prompt_id} if prompt_id is not None else {}),
        journal_id=journal_id,
        author_person_id=author_person_id,
        source=PromptSource.custom,
        state=PromptState.pile,
        template_text=text,
        rendered_text=text,
        position=position,
    )
    session.add(prompt)
    session.commit()
    logger.info(
        "Composed custom prompt %s in journal %s (position %d)", prompt.id, journal_id, position
    )
    return prompt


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
