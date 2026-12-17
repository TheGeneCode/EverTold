"""The sync protocol's two halves: cursor-paged pull, and idempotent op push.

Every write goes through `evertold.journals.service` or `evertold.prompts.service`, never
the ORM directly, so the push path inherits the journaler-only rule, the trash guard, and
share validation rather than restating them. Reads compose `visible_entry_filter`, exactly
as list/get/export do.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.facts import service as facts_service
from evertold.journals import service
from evertold.journals.visibility import journals_written_by, visible_entry_filter
from evertold.models import (
    Entry,
    EntryStatus,
    Grant,
    Journal,
    LifeFact,
    LifeFactKind,
    OccurredPrecision,
    Prompt,
    PromptVisibility,
    Reaction,
    Relation,
    SyncOp,
    Visibility,
)
from evertold.prompts import service as prompts_service
from evertold.reactions import service as reactions_service
from evertold.sync.ops import OpEnvelope
from evertold.sync.reach import reachable_journal_ids, reachable_journals_select, resync_rev_of

logger = logging.getLogger(__name__)


def _reachable_journal_ids(person_id: str) -> sa.ScalarSelect[str]:
    """`sync/reach.py::reachable_journals_select` as a subquery for the sweep's `IN (...)`."""
    return reachable_journals_select(person_id).scalar_subquery()


def _prompt_visible_to(person_id: str) -> sa.ColumnElement[bool]:
    """Whether `person_id` may read a prompt — the prompt half of `visible_entry_filter`.

    Three ways in, and only three:

    * they write the journal it belongs to;
    * they asked it themselves;
    * it is `public`, they hold a grant on the journal, and — when it hangs off an entry — that
      entry is one they may currently read.

    The entry leg composes `journals/visibility.py::visible_entry_filter` rather than restating
    it. A public follow-up names an entry by id, so sending one to somebody who cannot read that
    entry would leak that the entry exists and roughly what it is about. A free-standing public
    question (`about_entry_id IS NULL`) hangs off nothing, so the grant is the whole test.

    Correlated against `Prompt` and used in both the `pull` sweep's WHERE and its partition, so
    the same sentence decides what is sent and what is withdrawn.
    """
    is_journaler = (
        sa.select(Journal.id)
        .where(Journal.id == Prompt.journal_id, Journal.journaler_person_id == person_id)
        .exists()
    )
    is_author = Prompt.author_person_id == person_id
    has_grant = (
        sa.select(Grant.journal_id)
        .where(Grant.journal_id == Prompt.journal_id, Grant.person_id == person_id)
        .exists()
    )
    about_entry_readable = sa.or_(
        Prompt.about_entry_id.is_(None),
        sa.select(Entry.id)
        .where(Entry.id == Prompt.about_entry_id, visible_entry_filter(person_id))
        .exists(),
    )
    is_public_and_readable = sa.and_(
        Prompt.visibility == PromptVisibility.public,
        has_grant,
        about_entry_readable,
    )
    return sa.or_(is_journaler, is_author, is_public_and_readable)


@dataclass(frozen=True)
class Tombstone:
    """A row id the client must drop from its mirror, at the rev it was withdrawn."""

    id: str
    rev: int


@dataclass(frozen=True)
class PullPage:
    """One rev-ordered page of the merged entry/prompt/fact/reaction stream."""

    entries: list[Entry]
    prompts: list[Prompt]
    facts: list[LifeFact]
    reactions: list[Reaction]
    entry_tombstones: list[Tombstone]
    prompt_tombstones: list[Tombstone]
    fact_tombstones: list[Tombstone]
    reaction_tombstones: list[Tombstone]
    new_cursor: int
    has_more: bool
    journal_ids: list[str] = field(default_factory=list)
    resync: bool = False
    resync_rev: int = 0


def pull(
    session: Session,
    person_id: str,
    *,
    cursor: int = 0,
    limit: int = 200,
    resync_ok: bool = False,
    resync_seen: int = 0,
) -> PullPage:
    """Rows with `rev > cursor` across entries, prompts and facts, merged into one page.

    `rev` is a single global counter (ARCHITECTURE.md), so one cursor watermark can page all
    three tables as long as they are paged *together*: each is fetched separately (`limit + 1`
    rows, ordered by rev), the three results are tagged with their kind and merged by rev, and
    only then trimmed to `limit`. Paging them as independently-cursored queries would let each
    stop at a different rev, and any row between the stopping points would be skipped by the
    next cursor and never seen again — the same reasoning that keeps the entry-only pull to one
    query, extended across tables instead of within one.

    `limit + 1` is fetched from each table so truncation is detectable across the merged set;
    `new_cursor` is then pinned to the last row actually returned, never to a row that was cut.

    Entries are scoped to every journal the caller can reach (journaler or grant) and
    partitioned by `visible_entry_filter`, unchanged from the entry-only pull. A row that fails
    the filter is tombstoned only if this caller could ever have mirrored it: it sits in a
    journal they write, or it is `published`. Anything else (another person's draft or conflict
    copy) is dropped from the page silently (BACKLOG #37). It still advances `new_cursor`,
    because the cursor comes from the whole page, so the row is never fetched again.

    Prompts pull **Journaler, author, or public**: a Journaler mirrors every prompt in journals
    they write; anybody mirrors the questions they themselves asked, wherever they are; and
    anybody with a grant mirrors the journal's `public` questions — but only those whose
    `about_entry_id` names an entry they may currently read, so a follow-up never leaks the
    existence of an entry its reader cannot open. A `private` question a Viewer did not ask is
    never sent to them at all.

    The pile's ordering and what was skipped are still Journaler-only facts: a Viewer receives
    individual public rows, not the pile.

    The author arm deliberately does *not* consult `_reachable_journal_ids`: a person whose
    grant is revoked keeps mirroring the questions they themselves asked, which is their own
    text and tells them nothing new about the journal. The **public** arm does consult it, and
    is partitioned again below by `_prompt_visible_to`, so a revoked grant withdraws other
    people's questions on the next pull that touches them.

    Facts stay Journaler-only. Their only partition is retirement: a live row is
    `deleted_at is None`, a retired one is a tombstone, even for the Journaler who owns it.
    Unconfirmed *suggestions* are sent live (not tombstoned) so the Journaler can review them;
    the client's own `buildContext` filters `status === 'confirmed'` just as the server does,
    so a suggestion in the mirror never personalizes a prompt.

    Reactions are scoped by their entry's journal, exactly as the entry arm is, then
    partitioned by two things at once: the reaction's own tombstone, and whether its entry is
    still visible to this caller. A reaction on an entry that stops being visible therefore
    tombstones out of the mirror on the next pull that touches it — the same withdrawal the
    entry itself already gets, by the same predicate.

    Reach changes (a grant given, a group joined or left, a default group swapped) move no row's
    `rev`, so they are carried by a per-person marker instead (`sync/reach.py`). A client that
    can reset its cursor sends `resync_ok`; if its `cursor` predates the marker it gets an empty
    page with `resync=True`, `new_cursor=0` and `has_more=False`, and restarts from 0.

    Every page reports the marker it was judged against as `resync_rev` (0 without
    `resync_ok`), and the client echoes the last one it received as `resync_seen`. That echo is
    what lets a paged restart finish: every non-final page of a sweep from 0 ends below the
    marker (the marker belongs to no row), so judging on `cursor` alone would resync page 2
    forever. A client that has already seen this marker has restarted for it, so only a marker
    newer than `resync_seen` resyncs. A client that never echoes (`resync_seen=0`) is still
    resynced on any positive marker — the safe direction.

    Every page also reports `journal_ids`, every journal the caller can reach right now, so the
    client can prune mirror rows from a journal it has lost (a revoked grant marks nobody).
    """
    # Read the marker before sweeping. A rev below it was drawn by a write transaction that
    # committed before the marker's own (SQLite has one writer, and the counter UPDATE holds the
    # write lock to commit), so every row it could hide is already visible to the sweep below.
    floor = resync_rev_of(session, person_id) if resync_ok else 0
    journal_ids = reachable_journal_ids(session, person_id)
    if 0 < cursor < floor and resync_seen < floor:
        # `has_more=False` is deliberate: a client that misreads `resync` stops instead of
        # spinning on an empty page. `resync_rev=floor` is how the client learns which marker
        # it is restarting for, so its next pages echo it and are not resynced again.
        return PullPage(
            entries=[],
            prompts=[],
            facts=[],
            reactions=[],
            entry_tombstones=[],
            prompt_tombstones=[],
            fact_tombstones=[],
            reaction_tombstones=[],
            new_cursor=0,
            has_more=False,
            journal_ids=journal_ids,
            resync=True,
            resync_rev=floor,
        )

    entry_rows = list(
        session.execute(
            sa.select(Entry)
            .where(Entry.rev > cursor, Entry.journal_id.in_(_reachable_journal_ids(person_id)))
            .order_by(Entry.rev)
            .limit(limit + 1)
        ).scalars()
    )
    prompt_rows = list(
        session.execute(
            sa.select(Prompt)
            .join(Journal, Journal.id == Prompt.journal_id)
            .where(
                Prompt.rev > cursor,
                sa.or_(
                    Journal.journaler_person_id == person_id,
                    Prompt.author_person_id == person_id,
                    # The public leg is scoped by journal here and partitioned by
                    # `_prompt_visible_to` below, exactly as the reaction arm is: a row that
                    # stops being readable has to still be *fetched* or it can never be
                    # tombstoned out of a mirror that already holds it.
                    #
                    # This works only because `Prompt.visibility` is write-once. A public prompt
                    # stays public, so it keeps being swept and keeps getting the chance to be
                    # withdrawn; the withdrawal causes that remain are the prompt being trashed
                    # and the entry it hangs off becoming invisible, both of which this leg still
                    # catches. If visibility is ever made editable, this leg MUST widen to
                    # `Prompt.journal_id.in_(_reachable_journal_ids(person_id))` alone, or a
                    # question narrowed to private will sit in other people's mirrors forever.
                    sa.and_(
                        Prompt.visibility == PromptVisibility.public,
                        Prompt.journal_id.in_(_reachable_journal_ids(person_id)),
                    ),
                ),
            )
            .order_by(Prompt.rev)
            .limit(limit + 1)
        ).scalars()
    )
    fact_rows = list(
        session.execute(
            sa.select(LifeFact)
            .join(Journal, Journal.id == LifeFact.journal_id)
            .where(LifeFact.rev > cursor, Journal.journaler_person_id == person_id)
            .order_by(LifeFact.rev)
            .limit(limit + 1)
        ).scalars()
    )
    # Scoped by the entry's journal, exactly as the entry arm is: an id in a journal this
    # person has no relationship with is a (small) leak even as a tombstone. Whether the
    # *entry* is visible is decided below, with the same predicate and in the same query as
    # the entry arm's own partition.
    reaction_rows = list(
        session.execute(
            sa.select(Reaction)
            .join(Entry, Entry.id == Reaction.entry_id)
            .where(
                Reaction.rev > cursor,
                Entry.journal_id.in_(_reachable_journal_ids(person_id)),
            )
            .order_by(Reaction.rev)
            .limit(limit + 1)
        ).scalars()
    )

    tagged: list[tuple[str, Entry | Prompt | LifeFact | Reaction]] = (
        [("entry", row) for row in entry_rows]
        + [("prompt", row) for row in prompt_rows]
        + [("fact", row) for row in fact_rows]
        + [("reaction", row) for row in reaction_rows]
    )
    tagged.sort(key=lambda item: item[1].rev)
    has_more = len(tagged) > limit
    page = tagged[:limit]
    if not page:
        return PullPage(
            entries=[],
            prompts=[],
            facts=[],
            reactions=[],
            entry_tombstones=[],
            prompt_tombstones=[],
            fact_tombstones=[],
            reaction_tombstones=[],
            new_cursor=max(cursor, floor),
            has_more=False,
            journal_ids=journal_ids,
            resync_rev=floor,
        )

    new_cursor = page[-1][1].rev
    # `floor` belongs to no row. Without this, a client paging up from 0 would finish below it
    # and be told to resync again forever. Lifting the cursor to it is safe only on a final
    # page, where the sweep returned every in-scope row above `cursor`. `floor` is 0 when
    # `resync_ok` is false, so an old client's cursor is never lifted past a marker it never
    # honoured.
    if not has_more:
        new_cursor = max(new_cursor, floor)
    page_entries = [row for kind, row in page if kind == "entry"]
    page_prompts = [row for kind, row in page if kind == "prompt"]
    page_facts = [row for kind, row in page if kind == "fact"]
    page_reactions = [row for kind, row in page if kind == "reaction"]

    # One predicate, one query, two partitions. The entry arm needs visibility of the page's
    # own entries; the reaction arm needs visibility of the entries its reactions hang off,
    # which is a different id set. Asking twice would be a second copy of the same security
    # decision — and the set is already bounded by `limit`, which is what makes a single
    # `IN (...)` the cheap option.
    checked_entry_ids = {row.id for row in page_entries} | {row.entry_id for row in page_reactions}
    visible_ids = set(
        session.execute(
            sa.select(Entry.id).where(
                Entry.id.in_(checked_entry_ids), visible_entry_filter(person_id)
            )
        ).scalars()
    )

    live_entries = [row for row in page_entries if row.id in visible_ids]
    own = journals_written_by(session, person_id)
    # A row this caller could never have mirrored gets no tombstone (BACKLOG #37): its id,
    # count and edit timing are themselves information. Only two kinds can ever have been
    # visible to someone: anything in a journal they write, and a published entry (drafts —
    # conflict copies included — never pass `visible_entry_filter` for anyone but their
    # writer, and publishing is one-way: `journals/service.py::publish_entry` is the only
    # status write after creation). Erring wide is safe; erring narrow would strand a
    # withdrawn entry in a mirror. Residual, accepted: a published entry private from the
    # start still tombstones. A suppressed row still advances `new_cursor` (taken from `page`
    # above), so it is not re-fetched.
    entry_tombstones = [
        Tombstone(row.id, row.rev)
        for row in page_entries
        if row.id not in visible_ids
        and (row.journal_id in own or row.status == EntryStatus.published)
    ]

    # A prompt is live only if it is not itself tombstoned AND this person may still read it.
    # The second half is new in this phase and is the same shape as the reaction arm's: a
    # revoked grant, or an entry whose visibility narrows, withdraws the public questions
    # hanging off it by the same mechanism and with no second rule to keep in step.
    #
    # Re-resolved with one query over the page's own ids rather than trusting the sweep's WHERE,
    # because the WHERE is deliberately wider than the truth (see the public leg above).
    readable_prompt_ids = set(
        session.execute(
            sa.select(Prompt.id).where(
                Prompt.id.in_({row.id for row in page_prompts}),
                _prompt_visible_to(person_id),
            )
        ).scalars()
    )
    live_prompts = [
        row for row in page_prompts if row.deleted_at is None and row.id in readable_prompt_ids
    ]
    prompt_tombstones = [
        Tombstone(row.id, row.rev)
        for row in page_prompts
        if row.deleted_at is not None or row.id not in readable_prompt_ids
    ]

    live_facts = [row for row in page_facts if row.deleted_at is None]
    fact_tombstones = [
        Tombstone(row.id, row.rev) for row in page_facts if row.deleted_at is not None
    ]

    # A reaction is live only if it is not itself tombstoned AND its memory is still readable
    # by this person. A revoked grant therefore withdraws the reactions along with the entry,
    # by the same mechanism and with no second rule to keep in step.
    # Not narrowed like entry tombstones: a reaction only exists on an entry someone could read.
    live_reactions = [
        row for row in page_reactions if row.deleted_at is None and row.entry_id in visible_ids
    ]
    reaction_tombstones = [
        Tombstone(row.id, row.rev)
        for row in page_reactions
        if row.deleted_at is not None or row.entry_id not in visible_ids
    ]

    return PullPage(
        entries=live_entries,
        prompts=live_prompts,
        facts=live_facts,
        reactions=live_reactions,
        entry_tombstones=entry_tombstones,
        prompt_tombstones=prompt_tombstones,
        fact_tombstones=fact_tombstones,
        reaction_tombstones=reaction_tombstones,
        new_cursor=new_cursor,
        has_more=has_more,
        journal_ids=journal_ids,
        resync_rev=floor,
    )


# Payload keys `create` accepts, mapped onto create_entry's keyword arguments.
_CREATE_FIELDS = frozenset(
    {
        "title",
        "body",
        "visibility",
        "occurred_precision",
        "occurred_start",
        "occurred_end",
        "era_label",
        "answered_prompt_id",
    }
)

_TEXT_FIELDS = frozenset({"title", "body", "era_label", "answered_prompt_id"})
_DATE_FIELDS = frozenset({"occurred_start", "occurred_end"})
_ENUM_FIELDS: dict[str, type[StrEnum]] = {
    "visibility": Visibility,
    "occurred_precision": OccurredPrecision,
}
# NOT NULL columns. `EntryPatch` guards these for the REST path; the sync payload is a
# free-form dict, so an explicit null would otherwise reach flush as an IntegrityError 500.
# `visibility` is deliberately absent: post `create_entry(visibility: Visibility | None = None)`
# a null is a legal, meaningful value there ("not chosen" -> derive from the answered prompt),
# so an explicit null and an absent key must behave identically — and do, because `_coerce`
# short-circuits a null before `_ENUM_FIELDS`, passing `None` straight through to that default.
_NON_NULLABLE = frozenset({"body", "occurred_precision"})

# Verbs legal per entity. `_apply_one` rejects any op whose action falls outside its
# entity's set before dispatch — without this, an unmatched action would otherwise fall
# through to whichever branch happens to be last (a latent trap once both entities share one
# `SyncAction` literal).
_ENTRY_ACTIONS = frozenset({"create", "update", "publish", "trash", "restore", "set_visibility"})
# A Viewer may push `create`, `update` and `withdraw`: `update`/`withdraw` go through
# `authoring._require_own_question` (author + live grant), and every other verb goes through
# `_require_prompt` -> `_require_journaler`, which still turns a Viewer into NotFound ->
# `rejected`.
_PROMPT_ACTIONS = frozenset(
    {"create", "update", "withdraw", "skip", "snooze", "reorder", "answer", "retire"}
)
# `suggest` is deliberately absent: only Viewers suggest and only Journalers push, so a
# `suggest` op could never be legal on this path (see the plan's Approach section).
_FACT_ACTIONS = frozenset({"create", "update", "trash", "restore", "confirm"})
# One verb, deliberately. The client's outbox coalesces on `[entity+entity_id+action]` and
# replaces the payload wholesale, so a desired-state payload settles a tap-untap-tap correctly
# while a `set`/`clear` pair would queue two rows whose relative order decides the outcome.
_REACTION_ACTIONS = frozenset({"set"})

# Fact payload coercions. Kept fact-specific rather than folded into `_coerce`/`_ENUM_FIELDS`
# because facts carry their own enums and a year field that must reject a JSON boolean.
_FACT_ENUM_FIELDS: dict[str, type[StrEnum]] = {"kind": LifeFactKind, "relation": Relation}
_FACT_YEAR_FIELDS = frozenset({"birth_year", "death_year", "start_year", "end_year"})
_FACT_TEXT_FIELDS = frozenset({"name", "role"})
# Everything `create` may hand `upsert_fact` beyond the separately-guarded `name`.
_FACT_CREATE_FIELDS = frozenset(
    {"kind", "role", "relation", "birth_year", "death_year", "start_year", "end_year", "details"}
)
# Everything `update` may patch. Matches `facts.service._PATCHABLE_FIELDS`, which rejects any
# key outside it — so coercing against the same set keeps the two in lockstep.
_FACT_PATCH_FIELDS = frozenset(
    {
        "kind",
        "name",
        "role",
        "relation",
        "birth_year",
        "death_year",
        "start_year",
        "end_year",
        "details",
    }
)

_REJECTABLE = (
    service.NotFoundError,
    service.ForbiddenError,
    service.ConflictStateError,
    service.InvalidShareTargetError,
    reactions_service.InvalidEmojiError,
    reactions_service.TooManyReactionsError,
)


class OpPayloadError(ValueError):
    """A payload value this op could never apply: bad date, unknown enum, null on NOT NULL.

    Its own type because it must reject exactly one op. The REST routers get this
    conversion from `EntryCreate` / `EntryPatch`, but a schema-level failure there is a
    422 for the whole request — which in a push would take the valid ops down with it.
    """


@dataclass(frozen=True)
class OpOutcome:
    """What one op did, before the router turns it into a `SyncOpResult`.

    Exactly one of `entry`/`prompt`/`fact`/`reaction` is ever set, matching the op's `entity`
    — except `reaction`, which is also null on an applied clear that had nothing to clear.
    """

    status: str
    entry: Entry | None = None
    prompt: Prompt | None = None
    fact: LifeFact | None = None
    reaction: Reaction | None = None
    conflict_entry: Entry | None = None
    detail: str | None = None


def _coerce(payload: dict[str, Any], keys: frozenset[str]) -> dict[str, Any]:
    """Keep only the keys this action may set, converting JSON scalars to domain types.

    Pydantic validated the envelope, not the free-form payload, so an unexpected key must
    be dropped here rather than reach `setattr` on the model — and a date that arrived as
    the ISO string JSON can carry must become a `date` before SQLAlchemy sees it.
    """
    fields: dict[str, Any] = {}
    for key, value in payload.items():
        if key not in keys:
            continue
        if value is None:
            if key in _NON_NULLABLE:
                raise OpPayloadError(f"'{key}' can't be emptied.")
            fields[key] = None
            continue
        try:
            if key in _DATE_FIELDS:
                fields[key] = value if isinstance(value, date) else date.fromisoformat(value)
            elif key in _ENUM_FIELDS:
                fields[key] = _ENUM_FIELDS[key](value)
            elif key in _TEXT_FIELDS and not isinstance(value, str):
                raise OpPayloadError(f"We couldn't read the '{key}' field.")
            else:
                fields[key] = value
        except (TypeError, ValueError) as exc:
            raise OpPayloadError(f"We couldn't read the '{key}' field.") from exc
    return fields


def _coerce_fact(payload: dict[str, Any], keys: frozenset[str]) -> dict[str, Any]:
    """Fact twin of `_coerce`: keep the keys this action may set, convert JSON scalars.

    A year field must reject a JSON boolean explicitly — `isinstance(True, int)` is `True` in
    Python, so a bare int check would silently store `true` as the year 1. Enums are coerced
    through their type (an unknown value raises), and `name`/`role` must arrive as strings.
    """
    fields: dict[str, Any] = {}
    for key, value in payload.items():
        if key not in keys:
            continue
        if value is None:
            fields[key] = None
        elif key in _FACT_ENUM_FIELDS:
            try:
                fields[key] = _FACT_ENUM_FIELDS[key](value)
            except (TypeError, ValueError) as exc:
                raise OpPayloadError(f"We couldn't read the '{key}' field.") from exc
        elif key in _FACT_YEAR_FIELDS:
            if isinstance(value, bool) or not isinstance(value, int):
                raise OpPayloadError(f"We couldn't read the '{key}' field.")
            fields[key] = value
        elif key in _FACT_TEXT_FIELDS:
            if not isinstance(value, str):
                raise OpPayloadError(f"We couldn't read the '{key}' field.")
            fields[key] = value
        elif key == "details":
            if not isinstance(value, dict):
                raise OpPayloadError("We couldn't read that detail.")
            fields[key] = value
        else:
            fields[key] = value
    return fields


def _string_list(value: Any) -> list[str]:  # noqa: ANN401 -- raw JSON payload scalar, shape checked at runtime
    """Share targets, or a rejection. A non-list would reach `IN (...)` as anything at all."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise OpPayloadError("We couldn't read who that entry is for.")
    return value


def _parse_snooze_until(value: Any) -> datetime:  # noqa: ANN401 -- raw JSON payload scalar, shape checked at runtime
    """A snooze deadline arrives as an ISO-8601 string; anything else is a reject.

    `snooze_prompt` itself rejects a naive or past value — this only gets the payload from
    "JSON scalar" to "datetime" so that check can run at all.
    """
    if not isinstance(value, str):
        raise OpPayloadError("We couldn't read that time.")
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise OpPayloadError("We couldn't read that time.") from exc


def _visible_or_none(session: Session, person_id: str, entry_id: str) -> Entry | None:
    """The caller's own view of an entry, or nothing.

    Every `duplicate` result echoes a row back to the client, so the lookup has to go
    through the visibility predicate: `session.get` would happily return an entry the
    caller has no right to read if they guessed (or replayed) its id.
    """
    try:
        return service.get_entry(session, person_id, entry_id)
    except service.NotFoundError:
        return None


def _visible_prompt_or_none(session: Session, person_id: str, prompt_id: str) -> Prompt | None:
    """The caller's own view of a prompt, or nothing — the prompt half of `_visible_or_none`.

    "Visible" means what `pull` means by it: this journal's Journaler, **or** the person who
    asked the question. A Viewer replaying their own `create` op must get their row back (that
    is what makes a `duplicate` result useful), while a Viewer replaying somebody else's prompt
    id must still get nothing rather than a leak.

    Deliberately **not** widened to public readers by phase 4. "Visible" here means something
    narrower than it does in `pull`: this function decides whether a `create` op may echo an
    existing row back to its pusher as a `duplicate`. A reader of a public question has no create
    op to replay, and letting them name somebody else's prompt id and receive the row would turn
    this into an id oracle. Reading a public question is a `pull` concern; every write remains
    journaler-or-author.
    """
    prompt = session.get(Prompt, prompt_id)
    if prompt is None:
        return None
    if prompt.author_person_id == person_id:
        return prompt
    try:
        service._require_journaler(session, person_id, prompt.journal_id)
    except (service.NotFoundError, service.ForbiddenError):
        return None
    return prompt


def _apply_prompt_op(session: Session, person_id: str, op: OpEnvelope) -> OpOutcome:
    """Dispatch one prompt op onto `prompts.service`. The prompt half of `_apply_one`.

    Every non-create action targets an existing prompt, so its `journal_id` is read off the
    row itself rather than trusted from the payload — exactly how the entry path derives an
    entry's journal from the entry rather than from client input.
    """
    if op.action == "create":
        # A create whose row already exists is a replay whose ledger row was lost, mirroring
        # the entry create's same guard.
        if session.get(Prompt, op.entity_id) is not None:
            existing = _visible_prompt_or_none(session, person_id, op.entity_id)
            if existing is None:
                return OpOutcome("rejected", detail="We couldn't save that question.")
            return OpOutcome("duplicate", prompt=existing)
        journal_id = op.payload.get("journal_id")
        text = op.payload.get("text")
        about_entry_id = op.payload.get("about_entry_id")
        if not isinstance(journal_id, str) or not isinstance(text, str):
            return OpOutcome("rejected", detail="We couldn't read that question.")
        if about_entry_id is not None and not isinstance(about_entry_id, str):
            return OpOutcome("rejected", detail="We couldn't read that question.")
        # An **absent** key means an older client that predates the choice, and public is
        # what its user would have got from the composer, so the default matches the REST
        # route rather than the column.
        raw_visibility = op.payload.get("visibility", PromptVisibility.public.value)
        if not isinstance(raw_visibility, str) or raw_visibility not in {
            member.value for member in PromptVisibility
        }:
            return OpOutcome("rejected", detail="We couldn't read that question.")
        visibility = PromptVisibility(raw_visibility)
        # One door for every self-composed question, REST and outbox alike (phase 8): the guard
        # admits Journaler and grant-holder, and `source` is derived from `about_entry_id`
        # rather than trusted from the payload. `compose_custom` stays the Steward's path,
        # where the author is somebody other than the caller.
        prompt = prompts_service.compose_question(
            session,
            person_id,
            journal_id,
            text=text,
            about_entry_id=about_entry_id,
            prompt_id=op.entity_id,
            visibility=visibility,
        )
        return OpOutcome("applied", prompt=prompt)

    prompt = session.get(Prompt, op.entity_id)
    if prompt is None:
        raise service.NotFoundError("We couldn't find that question.")
    journal_id = prompt.journal_id

    if op.action == "update":
        text = op.payload.get("text")
        if not isinstance(text, str):
            raise OpPayloadError("We couldn't read that question.")
        result = prompts_service.edit_own_question(session, person_id, op.entity_id, text=text)
    elif op.action == "withdraw":
        withdrawn = op.payload.get("withdrawn")
        if not isinstance(withdrawn, bool):
            raise OpPayloadError("We couldn't read that change.")
        result = prompts_service.set_own_question_withdrawn(
            session, person_id, op.entity_id, withdrawn=withdrawn
        )
    elif op.action == "skip":
        result = prompts_service.skip_prompt(session, person_id, journal_id, op.entity_id)
    elif op.action == "snooze":
        until = _parse_snooze_until(op.payload.get("snooze_until"))
        result = prompts_service.snooze_prompt(
            session, person_id, journal_id, op.entity_id, until=until
        )
    elif op.action == "reorder":
        position = op.payload.get("position")
        if not isinstance(position, int) or isinstance(position, bool):
            raise OpPayloadError("We couldn't read that position.")
        result = prompts_service.reorder_custom(
            session, person_id, journal_id, op.entity_id, position=position
        )
    elif op.action == "answer":
        entry_id = op.payload.get("entry_id")
        if not isinstance(entry_id, str):
            raise OpPayloadError("We couldn't read that entry.")
        result = prompts_service.answer_prompt(
            session, person_id, journal_id, op.entity_id, entry_id=entry_id
        )
    else:  # "retire" — the only action left once _apply_one's _PROMPT_ACTIONS guard applies
        result = prompts_service.retire_prompt(session, person_id, journal_id, op.entity_id)

    return OpOutcome("applied", prompt=result)


def _visible_fact_or_none(session: Session, person_id: str, fact_id: str) -> LifeFact | None:
    """The caller's own view of a fact, or nothing — the fact twin of `_visible_prompt_or_none`.

    Facts pull Journaler-only (see `pull`), so "visible" means "this journal's Journaler"; a
    viewer replaying a fact op id, or a client that minted an id already taken by another
    journal's fact, must get nothing back rather than a leak.
    """
    fact = session.get(LifeFact, fact_id)
    if fact is None:
        return None
    try:
        service._require_journaler(session, person_id, fact.journal_id)
    except (service.NotFoundError, service.ForbiddenError):
        return None
    return fact


def _apply_fact_op(session: Session, person_id: str, op: OpEnvelope) -> OpOutcome:
    """Dispatch one fact op onto `facts.service`. The fact half of `_apply_one`.

    Every write routes through the fact service (never a raw `LifeFact`), so the singleton
    `role` guard, the name/year sanity checks, and the journaler-only rule all apply here
    exactly as they do on the REST path. Every non-create action derives its `journal_id` from
    the row rather than trusting the payload, mirroring the entry and prompt paths.
    """
    if op.action == "create":
        # A create whose row already exists is a replay whose ledger row was lost, mirroring
        # the entry/prompt create guards.
        if session.get(LifeFact, op.entity_id) is not None:
            existing = _visible_fact_or_none(session, person_id, op.entity_id)
            if existing is None:
                # The id is taken by a fact this caller cannot see (another journal's). Echoing
                # it back would leak it; a UUIDv7 collision is not a real case.
                return OpOutcome("rejected", detail="We couldn't save that detail.")
            return OpOutcome("duplicate", fact=existing)
        journal_id = op.payload.get("journal_id")
        kind = op.payload.get("kind")
        name = op.payload.get("name")
        if not (isinstance(journal_id, str) and isinstance(name, str) and isinstance(kind, str)):
            return OpOutcome("rejected", detail="We couldn't read that detail.")
        fact = facts_service.upsert_fact(
            session,
            person_id,
            journal_id,
            name=name,
            fact_id=op.entity_id,
            **_coerce_fact(op.payload, _FACT_CREATE_FIELDS),
        )
        return OpOutcome("applied", fact=fact)

    fact = session.get(LifeFact, op.entity_id)
    if fact is None:
        raise service.NotFoundError("We couldn't find that detail.")
    journal_id = fact.journal_id

    if op.action == "update":
        result = facts_service.update_fact(
            session,
            person_id,
            journal_id,
            op.entity_id,
            fields=_coerce_fact(op.payload, _FACT_PATCH_FIELDS),
        )
    elif op.action == "trash":
        result = facts_service.trash_fact(session, person_id, journal_id, op.entity_id)
    elif op.action == "restore":
        result = facts_service.restore_fact(session, person_id, journal_id, op.entity_id)
    else:  # "confirm" — the only action left once _apply_one's _FACT_ACTIONS guard applies
        result = facts_service.confirm_fact(session, person_id, journal_id, op.entity_id)

    return OpOutcome("applied", fact=result)


def _visible_reaction_or_none(session: Session, person_id: str, op: OpEnvelope) -> Reaction | None:
    """The caller's own view of a reaction, or nothing — the reaction twin of
    `_visible_fact_or_none`, used for a replayed op's `duplicate` result.

    Looked up by the `(entry_id, person_id, emoji)` triple from the payload rather than
    `op.entity_id`: a reaction's id is a hint, not an identity (see `_apply_reaction_op`), so
    the row a replay must echo back is whichever one actually holds the triple, tombstoned or
    not — matching `set_reaction`/`clear_reaction`'s own lookup.
    """
    entry_id = op.payload.get("entry_id")
    emoji = op.payload.get("emoji")
    if not isinstance(entry_id, str) or not isinstance(emoji, str):
        return None
    return session.execute(
        sa.select(Reaction).where(
            Reaction.entry_id == entry_id,
            Reaction.person_id == person_id,
            Reaction.emoji == emoji,
        )
    ).scalar_one_or_none()


def _apply_reaction_op(session: Session, person_id: str, op: OpEnvelope) -> OpOutcome:
    """Dispatch one reaction op onto `reactions.service`. The reaction half of `_apply_one`.

    `op.entity_id` is a *hint*, not an identity. A reaction is keyed by
    `(entry_id, person_id, emoji)` under a UNIQUE index, so the row that ends up holding this
    triple may be one another of this person's devices minted first. That is `applied`, not a
    conflict: the authoritative row rides back in the result and the client reconciles the id
    it guessed. `_visible_or_none`'s "echo the caller's own view back" concern does not arise —
    the row returned is by construction this person's own reaction on an entry the service has
    already checked they may reach.
    """
    entry_id = op.payload.get("entry_id")
    emoji = op.payload.get("emoji")
    on = op.payload.get("on", True)
    if not isinstance(entry_id, str) or not isinstance(emoji, str):
        return OpOutcome("rejected", detail="We couldn't read that reaction.")
    if not isinstance(on, bool):
        raise OpPayloadError("We couldn't read that reaction.")

    if on:
        # `entity_id` is trusted as a *hint* only when it does not already name a row for a
        # different triple: every other entity's `create` checks `session.get(Model,
        # op.entity_id)` before inserting (see the fact/prompt/entry branches above), and a
        # reaction needs the same guard — without it, an id that happens to collide with an
        # unrelated reaction's primary key would reach `set_reaction`'s insert and hit the
        # UNIQUE-by-id constraint as an unhandled `IntegrityError` instead of a clean reject.
        colliding = session.get(Reaction, op.entity_id)
        if colliding is not None and (
            colliding.entry_id != entry_id
            or colliding.person_id != person_id
            or colliding.emoji != emoji
        ):
            return OpOutcome("rejected", detail="We couldn't save that reaction.")
        reaction = reactions_service.set_reaction(
            session, person_id, entry_id, emoji, reaction_id=op.entity_id
        )
        return OpOutcome("applied", reaction=reaction)

    # A clear with nothing to clear is `applied` with no row: the caller's intent is already
    # true on the server, and the client has already removed it locally. Rejecting would put a
    # detail string in a log for something that is not a failure.
    cleared = reactions_service.clear_reaction(session, person_id, entry_id, emoji)
    return OpOutcome("applied", reaction=cleared)


def _apply_one(session: Session, person_id: str, op: OpEnvelope) -> OpOutcome:
    """Dispatch one op onto the shared service layer. Caller owns the SyncOp ledger row."""
    if op.entity == "prompt":
        if op.action not in _PROMPT_ACTIONS:
            return OpOutcome("rejected", detail="That isn't something we can do to a question.")
        return _apply_prompt_op(session, person_id, op)

    if op.entity == "fact":
        if op.action not in _FACT_ACTIONS:
            return OpOutcome("rejected", detail="That isn't something we can do to a detail.")
        return _apply_fact_op(session, person_id, op)

    if op.entity == "reaction":
        if op.action not in _REACTION_ACTIONS:
            return OpOutcome("rejected", detail="That isn't something we can do to a reaction.")
        return _apply_reaction_op(session, person_id, op)

    if op.action not in _ENTRY_ACTIONS:
        return OpOutcome("rejected", detail="That isn't something we can do to an entry.")

    if op.action == "create":
        # A create whose row already exists is a replay whose ledger row was lost (or a
        # client retrying under a fresh op_id after a dropped response). Returning the
        # existing row is the only answer that cannot produce two entries for one memory.
        if session.get(Entry, op.entity_id) is not None:
            existing = _visible_or_none(session, person_id, op.entity_id)
            if existing is None:
                # The id is taken by a row this caller cannot see. Echoing it back would
                # leak somebody else's entry; a UUIDv7 collision is not a real case, so
                # this is a client that sent an id it had no business sending.
                return OpOutcome("rejected", detail="We couldn't save that entry.")
            return OpOutcome("duplicate", existing)
        journal_id = op.payload.get("journal_id")
        if not isinstance(journal_id, str):
            return OpOutcome("rejected", detail="We couldn't find that journal.")
        entry = service.create_entry(
            session,
            person_id,
            journal_id,
            entry_id=op.entity_id,
            **_coerce(op.payload, _CREATE_FIELDS),
        )
        return OpOutcome("applied", entry)

    if op.action == "update":
        # The full write guard, not just visibility: a conflict copy is a write into the
        # journaler's journal, so a viewer who can *read* this entry must not be able to
        # provoke one by pushing a stale base_rev.
        entry = service.get_writable_entry(session, person_id, op.entity_id)
        fields = _coerce(op.payload, service.PATCHABLE_FIELDS)
        # The conflict rule, and the only place base_rev matters. publish/trash/restore/
        # visibility are idempotent state-sets, so a stale rev tells us nothing there.
        if op.base_rev is not None and entry.rev != op.base_rev:
            copy = service.create_conflict_copy(session, entry, fields=fields)
            logger.info(
                "Conflict on entry %s (base_rev=%s, server rev=%s) -> copy %s",
                entry.id,
                op.base_rev,
                entry.rev,
                copy.id,
            )
            return OpOutcome("conflict", entry=entry, conflict_entry=copy)
        return OpOutcome(
            "applied", service.update_entry(session, person_id, op.entity_id, fields=fields)
        )

    if op.action == "publish":
        return OpOutcome("applied", service.publish_entry(session, person_id, op.entity_id))

    if op.action == "trash":
        return OpOutcome("applied", service.trash_entry(session, person_id, op.entity_id))

    if op.action == "restore":
        return OpOutcome("applied", service.restore_entry(session, person_id, op.entity_id))

    # op.action == "set_visibility" — the only entry action left once _ENTRY_ACTIONS applies.
    entry = service.set_visibility(
        session,
        person_id,
        op.entity_id,
        visibility=_coerce(op.payload, frozenset({"visibility"})).get(
            "visibility", Visibility.standing
        ),
        audience_ids=_string_list(op.payload.get("audience_ids")),
        person_ids=_string_list(op.payload.get("person_ids")),
    )
    return OpOutcome("applied", entry)


def push(
    session: Session, person_id: str, device_session_id: str, ops: Sequence[OpEnvelope]
) -> list[OpOutcome]:
    """Apply ops in order, recording every op id in `sync_op`.

    Per-op rather than one batch transaction: an op that can never succeed must not roll
    back the ops around it, and the client is told about each independently.

    `ops` is a `Sequence` rather than a `list` on purpose: `list` is invariant, so the
    router's `list[SyncOpIn]` only satisfies the covariant `Sequence[OpEnvelope]`.
    """
    outcomes: list[OpOutcome] = []
    for op in ops:
        if session.get(SyncOp, op.op_id) is not None:
            # Replay-safe forever (ARCHITECTURE §Sync): the ledger is never purged, so an
            # op the client keeps retrying after a lost response is a no-op, not a second
            # row. Entity-aware, since the ledger is shared across both.
            if op.entity == "prompt":
                known_prompt = _visible_prompt_or_none(session, person_id, op.entity_id)
                outcomes.append(OpOutcome("duplicate", prompt=known_prompt))
            elif op.entity == "fact":
                known_fact = _visible_fact_or_none(session, person_id, op.entity_id)
                outcomes.append(OpOutcome("duplicate", fact=known_fact))
            elif op.entity == "reaction":
                known_reaction = _visible_reaction_or_none(session, person_id, op)
                outcomes.append(OpOutcome("duplicate", reaction=known_reaction))
            else:
                outcomes.append(
                    OpOutcome("duplicate", entry=_visible_or_none(session, person_id, op.entity_id))
                )
            continue

        try:
            outcome = _apply_one(session, person_id, op)
        except (*_REJECTABLE, OpPayloadError) as exc:
            session.rollback()
            logger.info("Rejected op %s (%s): %s", op.op_id, type(exc).__name__, exc)
            outcome = OpOutcome("rejected", detail=str(exc))

        # Ledger every settled op, rejected ones included: re-running a rejection on the
        # next push would only produce the same rejection, and the client has already
        # dropped it.
        session.add(SyncOp(id=op.op_id, device_session_id=device_session_id))
        session.commit()
        outcomes.append(outcome)

    return outcomes
