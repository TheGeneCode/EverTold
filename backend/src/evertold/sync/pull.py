"""The sync protocol's pull half: one cursor-paged sweep over entries, prompts, facts and reactions.

Reads compose `visible_entry_filter`, exactly as list/get/export do; push lives in
`sync/push.py`.
"""

from dataclasses import dataclass, field

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals.visibility import journals_written_by, visible_entry_filter
from evertold.models import (
    Entry,
    EntryStatus,
    Grant,
    Journal,
    LifeFact,
    Prompt,
    PromptVisibility,
    Reaction,
)
from evertold.sync.reach import reachable_journal_ids, reachable_journals_select, resync_rev_of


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
    copy) is dropped from the page silently. It still advances `new_cursor`,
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
    # A row this caller could never have mirrored gets no tombstone: its id,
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
