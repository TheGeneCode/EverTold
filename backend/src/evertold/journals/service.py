"""Journal and entry service: every write goes through here.

The MVP phase-5 sync push path reuses these functions, so the rules live here rather than
in the routers — soft-delete only, journaler-only writes, visibility-scoped reads. Nothing
in this module knows about HTTP; it raises domain exceptions the API layer maps to status
codes, which is what keeps it reusable.
"""

import logging
from dataclasses import dataclass
from datetime import date
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals import answer_audience
from evertold.journals.visibility import visible_entry_filter
from evertold.models import (
    Audience,
    Cadence,
    Entry,
    EntryShare,
    EntryStatus,
    Grant,
    GrantRole,
    Journal,
    OccurredPrecision,
    Person,
    Prompt,
    PromptState,
    Visibility,
)
from evertold.notifications import service as notifications
from evertold.sync.revision import restore, soft_delete, touch

logger = logging.getLogger(__name__)

# Fields a PATCH may touch. Status, visibility, and the trash flag each have their own
# endpoint because they carry rules a blind field-merge would skip.
_PATCHABLE_FIELDS = frozenset(
    {"title", "body", "occurred_precision", "occurred_start", "occurred_end", "era_label"}
)

# Public alias: the sync push path filters op payloads against the same set the router does.
PATCHABLE_FIELDS = _PATCHABLE_FIELDS


class NotFoundError(Exception):
    """The row does not exist, or the caller may not see it — deliberately the same case."""


class ForbiddenError(Exception):
    """The caller can see the row but may not change it."""


class ConflictStateError(Exception):
    """The row is in a state that forbids this operation (e.g. editing trash)."""


class InvalidShareTargetError(Exception):
    """A share names an audience or person that cannot receive this entry."""


def _get_visible_entry(session: Session, person_id: str, entry_id: str) -> Entry:
    """Fetch an entry the caller may see, or raise NotFoundError.

    Invisible and nonexistent are the same outcome on purpose: distinguishing them would
    let a stranger enumerate entry ids.
    """
    entry = session.execute(
        sa.select(Entry).where(Entry.id == entry_id, visible_entry_filter(person_id))
    ).scalar_one_or_none()
    if entry is None:
        raise NotFoundError("We couldn't find that entry.")
    return entry


def _has_grant(session: Session, journal_id: str, person_id: str) -> bool:
    return (
        session.execute(
            sa.select(Grant.journal_id).where(
                Grant.journal_id == journal_id, Grant.person_id == person_id
            )
        ).scalar_one_or_none()
        is not None
    )


def _require_journaler(session: Session, person_id: str, journal_id: str) -> Journal:
    """Load a journal and confirm the caller writes it.

    v1 entry writes are journaler-only: a Steward administers people and links, never
    entry content.

    Someone with no grant gets 404 rather than 403, because 403 on a real journal id and
    404 on a fake one is an existence oracle — a stranger could enumerate journals. Only
    a caller who can already see the journal is told that they merely lack write access.
    """
    journal = session.get(Journal, journal_id)
    if journal is None:
        raise NotFoundError("We couldn't find that journal.")
    if journal.journaler_person_id != person_id:
        if not _has_grant(session, journal_id, person_id):
            raise NotFoundError("We couldn't find that journal.")
        raise ForbiddenError("Only the journal's writer can change entries.")
    return journal


def _require_writable_entry(session: Session, person_id: str, entry_id: str) -> Entry:
    """The common write guard: visible, then journaler-owned, then not in the trash."""
    entry = _get_visible_entry(session, person_id, entry_id)
    _require_journaler(session, person_id, entry.journal_id)
    if entry.deleted_at is not None:
        raise ConflictStateError("This entry is in the trash — restore it first.")
    return entry


def list_journals(session: Session, person_id: str) -> list[Journal]:
    """Journals the person writes or has been granted access to, excluding retired ones.

    Retirement's whole effect lives here. `GET /api/journals` is what the Viewer's header
    switcher, `session.ts::landingRouteFor` and the journal mirror all read, and
    `sync/mirror.ts::putJournals` **replaces** that mirror rather than merging into it — so
    dropping a retired journal from this list prunes it from the client cache, and
    `viewer/feed.ts::feedItems` then drops its entries because their journal is no longer
    cached. One clause, and the journal is gone from every Viewer's app.

    Deliberately NOT extended to `journals/visibility.py::visible_entry_filter`,
    `sync/service.py::pull` or `export/scope.py`. That predicate is the single place entry
    visibility is decided (pinned by `tests/test_visibility_property.py`), and export must always
    work — a family walking away with their archive is a v1 invariant. A deep-linked entry in a
    retired journal therefore still reads, which is the honest answer: the memories are still
    there, the journal has simply stopped being one of this family's live journals.
    """
    has_grant = (
        sa.select(Grant.journal_id)
        .where(Grant.journal_id == Journal.id, Grant.person_id == person_id)
        .exists()
    )
    journals = session.execute(
        sa.select(Journal)
        .where(
            sa.or_(Journal.journaler_person_id == person_id, has_grant),
            Journal.retired_at.is_(None),
        )
        .order_by(Journal.created_at)
    ).scalars()
    return list(journals)


def list_journal_audiences(session: Session, person_id: str, journal_id: str) -> list[Audience]:
    """Audiences the Journaler may name when overriding an entry's visibility.

    The Steward's `/admin` listing is privilege-gated, so the Journaler — the only person
    who ever sets entry visibility — cannot use it. This is the read-only counterpart:
    same journaler guard as every entry write, names only, no membership.
    """
    _require_journaler(session, person_id, journal_id)
    audiences = session.execute(
        sa.select(Audience).where(Audience.journal_id == journal_id).order_by(Audience.name)
    ).scalars()
    return list(audiences)


def list_journal_readers(session: Session, person_id: str, journal_id: str) -> list[Person]:
    """People the Journaler may share a single entry with directly.

    Only `viewer` grants: the Steward holds a grant to administer the journal, not to read
    it, and offering them as a share target in the elder's picker would misrepresent what
    the Steward is for.

    Removed people are left out too. This list is the elder's own share picker
    (`EntryEditor`'s visibility control) — offering a name the Steward removed would invite the
    Journaler to share a memory with somebody who can never open it, and the elder has no way
    to know that.
    """
    _require_journaler(session, person_id, journal_id)
    readers = session.execute(
        sa.select(Person)
        .join(Grant, Grant.person_id == Person.id)
        .where(
            Grant.journal_id == journal_id,
            Grant.role == GrantRole.viewer,
            Person.removed_at.is_(None),
        )
        .order_by(Person.display_name)
    ).scalars()
    return list(readers)


def create_entry(
    session: Session,
    person_id: str,
    journal_id: str,
    *,
    entry_id: str | None = None,
    title: str | None = None,
    body: str = "",
    visibility: Visibility | None = None,
    occurred_precision: OccurredPrecision = OccurredPrecision.unknown,
    occurred_start: date | None = None,
    occurred_end: date | None = None,
    era_label: str | None = None,
    answered_prompt_id: str | None = None,
) -> Entry:
    """Create a draft entry. Entries always start as drafts; publishing is explicit.

    `answered_prompt_id`, when given, flips that prompt to `answered` in the same commit as
    the entry create (D7: the answer link is atomic) — no separate op can lose it, and no
    partial state (entry created, prompt still offered, or vice versa) is ever observable.
    The prompt must belong to this journal; naming one from elsewhere is rejected rather than
    silently ignored, since the answer link would otherwise point across journals. It must
    also not be trashed — every other prompt mutation (`prompts.service._require_prompt`)
    rejects a trashed target unless it is `retire` itself, and this door must not be the one
    exception that lets a retired prompt end up `answered`.

    `visibility=None` means the writer did not choose, and the audience is then derived from the
    question being answered (`journals/answer_audience.py`): an answer to a **private** question
    from a family member starts shared with that one person, not with the journal's usual share.
    An explicit `visibility` always wins. The narrowing is a starting point the writer can widen
    from the composer — `SaveBar.svelte` says so in plain words and mounts `VisibilityOverride`
    beside it.
    """
    _require_journaler(session, person_id, journal_id)
    answered_prompt: Prompt | None = None
    if answered_prompt_id is not None:
        answered_prompt = session.get(Prompt, answered_prompt_id)
        if answered_prompt is None or answered_prompt.journal_id != journal_id:
            raise InvalidShareTargetError("That question isn't part of this journal.")
        if answered_prompt.deleted_at is not None:
            raise ConflictStateError("This question is in the trash — restore it first.")
    # `None` means "the writer did not choose", which is the common case: the client omits the
    # key entirely when the visibility control was never touched. An *explicit* value that
    # disagrees with the derivation always wins — a writer who picked private before the first
    # save must not be widened by a question they happen to be answering.
    #
    # An explicit value that *agrees* with the derivation is not a competing choice, though: the
    # client seeds exactly this value (EntryEditor.svelte) so the composer's own optimistic
    # mirror row is right offline, before any save. `EntryCreate` carries no audience_ids /
    # person_ids field, so there is no create-time path where an explicit `custom` ever means
    # anything other than "the client mirrored the server's own narrowing" — VisibilityOverride's
    # genuinely deliberate custom choices always go through `set_visibility` on an
    # already-created entry, never through here. Falling back to the "explicit wins" branch in
    # that case would create a `custom` entry with no share rows at all: unreadable by the very
    # asker the narrowing was supposed to share it with.
    derived = answer_audience.audience_for_answer(session, answered_prompt_id)
    if visibility is None or visibility is derived.visibility:
        audience = derived
    else:
        audience = answer_audience.AnswerAudience(visibility=visibility, share_person_ids=())
    entry = Entry(
        # Phase-5 clients mint a UUIDv7 offline and the server accepts it as-is, so a row
        # keeps one identity from the first keystroke through the sync that lands it (see
        # models/base.py:new_id). None falls through to the column default.
        **({"id": entry_id} if entry_id is not None else {}),
        journal_id=journal_id,
        title=title,
        body=body,
        status=EntryStatus.draft,
        visibility=audience.visibility,
        occurred_precision=occurred_precision,
        occurred_start=occurred_start,
        occurred_end=occurred_end,
        era_label=era_label,
        answered_prompt_id=answered_prompt_id,
    )
    session.add(entry)
    if audience.share_person_ids:
        # `session.flush()` first: `EntryShare.entry_id` is a real FK, and a client-minted id is
        # not yet a row until the entry is flushed. Same flush-before-dependent-write ordering
        # `create_journal_with_starter_audience` uses.
        session.flush()
        session.add_all(
            [
                EntryShare(entry_id=entry.id, person_id=person)
                for person in audience.share_person_ids
            ]
        )
    if answered_prompt is not None:
        answered_prompt.state = PromptState.answered
    session.commit()
    logger.info("Created entry %s in journal %s", entry.id, journal_id)
    # Deliberately no `notifications.record_answer` here: an entry is born a draft that only
    # its writer can read, so announcing an answer now would ring a bell for something nobody
    # else can open. The notification is raised at `publish_entry` / `set_visibility` instead.
    return entry


def get_entry(session: Session, person_id: str, entry_id: str) -> Entry:
    return _get_visible_entry(session, person_id, entry_id)


def get_writable_entry(session: Session, person_id: str, entry_id: str) -> Entry:
    """Public form of the write guard, for callers that must check before they decide.

    The REST routers never need this — every one of them calls a write function that
    guards internally. The sync push path does: it has to know whether the caller may
    write *before* it chooses between applying an update and storing a conflict copy,
    and a conflict copy is itself a write into the journaler's journal.
    """
    return _require_writable_entry(session, person_id, entry_id)


def update_entry(
    session: Session, person_id: str, entry_id: str, *, fields: dict[str, Any]
) -> Entry:
    """Apply only the fields the caller actually sent.

    `fields` must already be filtered to set-only keys (the router uses
    `model_dump(exclude_unset=True)`), so an absent key means "leave alone" rather than
    "set to null" — the difference between editing a title and silently erasing one.
    """
    entry = _require_writable_entry(session, person_id, entry_id)
    unknown = set(fields) - _PATCHABLE_FIELDS
    if unknown:
        # The schema should have rejected these; failing loudly beats writing them.
        raise InvalidShareTargetError(f"Unknown fields: {', '.join(sorted(unknown))}")

    for name, value in fields.items():
        setattr(entry, name, value)
    session.commit()
    logger.info("Updated entry %s (fields=%s)", entry.id, sorted(fields))
    return entry


def publish_entry(session: Session, person_id: str, entry_id: str) -> Entry:
    """Publish a draft. Idempotent: re-publishing burns no rev (the flush guard sees no change)."""
    entry = _require_writable_entry(session, person_id, entry_id)
    entry.status = EntryStatus.published
    session.commit()
    logger.info("Published entry %s", entry.id)
    # Publishing is the first moment an entry can be read by anyone but its writer, so it is
    # where an answered question turns into a bell. `record_answer` is a no-op when the entry
    # answers nothing, or answers a question the Journaler wrote themselves.
    notifications.record_answer(session, entry)
    return entry


def _validate_share_targets(
    session: Session, entry: Entry, audience_ids: list[str], person_ids: list[str]
) -> None:
    """Every audience must belong to this journal; every person must hold a grant on it.

    The audience check mirrors the guard inside `visible_entry_filter`: a share naming a
    foreign journal's audience would otherwise expose this entry to that journal's members.
    """
    if audience_ids:
        owned = set(
            session.execute(
                sa.select(Audience.id).where(
                    Audience.id.in_(audience_ids), Audience.journal_id == entry.journal_id
                )
            ).scalars()
        )
        missing = set(audience_ids) - owned
        if missing:
            raise InvalidShareTargetError(
                "Those audiences don't belong to this journal: " + ", ".join(sorted(missing))
            )

    if person_ids:
        granted = set(
            session.execute(
                sa.select(Grant.person_id).where(
                    Grant.person_id.in_(person_ids), Grant.journal_id == entry.journal_id
                )
            ).scalars()
        )
        missing = set(person_ids) - granted
        if missing:
            raise InvalidShareTargetError(
                "Those people can't see this journal: " + ", ".join(sorted(missing))
            )


def set_visibility(
    session: Session,
    person_id: str,
    entry_id: str,
    *,
    visibility: Visibility,
    audience_ids: list[str] | None = None,
    person_ids: list[str] | None = None,
) -> Entry:
    """Set visibility, replacing the entry's share rows wholesale.

    Replace-all rather than merge: the caller sends the complete intended audience, so a
    removed target actually loses access. Share rows carry no `rev` (entry_share is not a
    synced table), so deleting them outright is safe — unlike entries, which are never
    hard-deleted.

    That same missing `rev` is why a changed share set has to `touch` the entry. `pull` pages
    by `rev`, and assigning `entry.visibility` a value it already holds is not a change the
    flush listener stamps — so widening an already-`custom` entry to one more person would
    move nothing, and their next pull would never carry the memory it was just widened to
    them. The comparison is what keeps a replayed outbox op a genuine no-op.
    """
    audience_ids = list(audience_ids or [])
    person_ids = list(person_ids or [])
    entry = _require_writable_entry(session, person_id, entry_id)

    if visibility is not Visibility.custom and (audience_ids or person_ids):
        # The Pydantic schema rejects this first; this is the safety net for the sync path.
        raise InvalidShareTargetError("Only custom visibility can name audiences or people.")

    _validate_share_targets(session, entry, audience_ids, person_ids)

    existing_targets = {
        (row.audience_id, row.person_id)
        for row in session.execute(
            sa.select(EntryShare).where(EntryShare.entry_id == entry.id)
        ).scalars()
    }
    # Sets, not lists: a caller naming the same person twice asks for the audience it already
    # has, and `audience_ids`/`person_ids` are two halves of one target set either way.
    intended_targets = (
        {(aid, None) for aid in audience_ids} | {(None, pid) for pid in person_ids}
        if visibility is Visibility.custom
        else set()
    )

    session.execute(sa.delete(EntryShare).where(EntryShare.entry_id == entry.id))
    if visibility is Visibility.custom:
        session.add_all(
            [EntryShare(entry_id=entry.id, audience_id=aid) for aid in audience_ids]
            + [EntryShare(entry_id=entry.id, person_id=pid) for pid in person_ids]
        )
    entry.visibility = visibility
    if existing_targets != intended_targets:
        touch(entry)
    session.commit()
    logger.info(
        "Set entry %s visibility=%s (audiences=%d, people=%d)",
        entry.id,
        visibility,
        len(audience_ids),
        len(person_ids),
    )
    # Widening visibility can make an already-published answer readable by the asker for the
    # first time. `record_answer` is idempotent on (person, kind, entry), so narrowing and
    # re-widening cannot produce a second bell.
    notifications.record_answer(session, entry)
    return entry


def trash_entry(session: Session, person_id: str, entry_id: str) -> Entry:
    """Soft-delete an entry. Idempotent; nothing is ever hard-deleted in v1."""
    entry = _get_visible_entry(session, person_id, entry_id)
    _require_journaler(session, person_id, entry.journal_id)
    if entry.deleted_at is None:
        soft_delete(entry)
        session.commit()
        logger.info("Trashed entry %s", entry.id)
    return entry


def restore_entry(session: Session, person_id: str, entry_id: str) -> Entry:
    """Restore an entry from the trash. Idempotent."""
    entry = _get_visible_entry(session, person_id, entry_id)
    _require_journaler(session, person_id, entry.journal_id)
    if entry.deleted_at is not None:
        restore(entry)
        session.commit()
        logger.info("Restored entry %s", entry.id)
    return entry


#: How many entries one list page returns when the caller does not ask for a size. A screen's
#: worth with room to spare, not a whole journal: the point of this number is that the cost of
#: rendering a journal's tenth year is the same as its first.
DEFAULT_PAGE_SIZE = 100

#: The largest page a caller may ask for. `api/entries.py` rejects anything above this with a
#: 422 rather than silently clamping — the same boundary rule `api/search.py::MAX_QUERY_LEN`
#: applies to an oversized query. The clamp below is for direct callers (tests, jobs), which do
#: not pass through that validation.
MAX_PAGE_SIZE = 500


@dataclass(frozen=True)
class EntryPage:
    """One page of a journal's visible entries, and whether more follow.

    `has_more` is a fact about the query, not an inference from a full page: the query fetches
    `limit + 1` rows and this is set from whether that extra row existed. A caller cannot
    distinguish "exactly one page of results" from "the first of many" any other way, and
    guessing wrong means a screen quietly stops at an arbitrary memory.
    """

    #: Named `items` rather than `entries` on purpose: phase 2 of this strategy extracts the
    #: identical shape into a generic `Page[T]` once a third list needs it, and a domain-specific
    #: field name would make that extraction a rename across call sites.
    items: list[Entry]
    has_more: bool
    #: The `offset` that fetches the next page, or None when this page is the last one.
    next_offset: int | None


def list_entries(
    session: Session,
    person_id: str,
    journal_id: str,
    *,
    status: str | None = None,
    visibility: Visibility | None = None,
    occurred_from: date | None = None,
    occurred_to: date | None = None,
    order: str = "occurred",
    limit: int = DEFAULT_PAGE_SIZE,
    offset: int = 0,
) -> EntryPage:
    """List visible entries in a journal.

    Date bounds filter on `occurred_start` — *when the memory happened*, not when it was
    typed — and entries with no `occurred_start` are excluded once either bound is given,
    since an undated memory cannot be said to fall inside a range. Each bound applies
    independently and is inclusive.

    `status` is a lifecycle selector, not a column filter: None means "everything except
    the trash", an explicit status means that status and not trashed, and "trashed" means
    only the trash (which the predicate already restricts to the journaler).

    `order` picks the sort. "occurred" (the default) is a memory timeline: dated entries
    newest-first, undated last. "written" is newest-typed-first, which is what My Journal
    shows — `occurred_precision` defaults to `unknown`, so under "occurred" the entry
    someone just wrote would sort below every dated one.

    `limit` and `offset` bound the page. Pagination is applied *after* `visible_entry_filter`,
    never instead of it: a page is a window onto what this person may already read, so no
    combination of `limit`/`offset` can surface an entry the predicate excludes. Both are
    clamped rather than rejected here — the router validates them at the boundary and a direct
    caller passing something absurd should get a sane page, not a 500.
    """
    journal = session.get(Journal, journal_id)
    if journal is None:
        raise NotFoundError("We couldn't find that journal.")
    if journal.journaler_person_id != person_id and not _has_grant(session, journal_id, person_id):
        # No oracle: a journal you cannot read is indistinguishable from one that
        # does not exist.
        raise NotFoundError("We couldn't find that journal.")

    query = sa.select(Entry).where(Entry.journal_id == journal_id, visible_entry_filter(person_id))

    if status == "trashed":
        query = query.where(Entry.deleted_at.is_not(None))
    else:
        query = query.where(Entry.deleted_at.is_(None))
        if status is not None:
            query = query.where(Entry.status == EntryStatus(status))

    if visibility is not None:
        query = query.where(Entry.visibility == visibility)
    if occurred_from is not None:
        query = query.where(
            Entry.occurred_start.is_not(None), Entry.occurred_start >= occurred_from
        )
    if occurred_to is not None:
        query = query.where(Entry.occurred_start.is_not(None), Entry.occurred_start <= occurred_to)

    if order == "written":
        # The Entry.id tiebreak matters: created_at is second-resolution, and two entries
        # written in the same second must still have a stable order across requests.
        query = query.order_by(Entry.created_at.desc(), Entry.id.desc())
    else:
        # Same tiebreak requirement as the "written" branch above, for the same reason:
        # undated entries (occurred_start IS NULL — common for a bulk import) or entries
        # sharing an occurred_start tie all the way through to created_at, and without a
        # final Entry.id tiebreak the sort is under-determined once paging spans more than
        # one query. An under-determined sort is not just cosmetic here: LIMIT/OFFSET pages
        # over an under-determined order can duplicate or skip a row across requests.
        query = query.order_by(
            sa.case((Entry.occurred_start.is_(None), 1), else_=0),
            Entry.occurred_start.desc(),
            Entry.created_at.desc(),
            Entry.id.desc(),
        )

    limit = max(1, min(limit, MAX_PAGE_SIZE))
    offset = max(0, offset)

    # limit + 1, so truncation is detectable rather than guessed — the same trick
    # `sync/service.py::pull` uses to set `has_more` across the merged pull page.
    rows = list(session.execute(query.limit(limit + 1).offset(offset)).scalars())
    has_more = len(rows) > limit
    entries = rows[:limit]
    return EntryPage(
        items=entries,
        has_more=has_more,
        next_offset=offset + len(entries) if has_more else None,
    )


def create_conflict_copy(session: Session, entry: Entry, *, fields: dict[str, Any]) -> Entry:
    """Store a losing offline edit beside the winner instead of merging it away.

    CLAUDE.md: "Nothing in sync may overwrite an entry body destructively." The server row
    the client raced is left completely untouched — this only *adds* a row.

    The copy is `private` and `draft` on purpose, and that is load-bearing rather than
    cautious: `visible_entry_filter` has no steward branch, and its viewer branch excludes
    both drafts and private entries, so a conflict copy is reachable by the Journaler alone
    through the `is_journaler` leg. Half-finished text never reaches a reader because two
    devices disagreed.
    """
    copy = Entry(
        journal_id=entry.journal_id,
        title=fields.get("title", entry.title),
        body=fields.get("body", entry.body),
        status=EntryStatus.draft,
        visibility=Visibility.private,
        occurred_precision=fields.get("occurred_precision", entry.occurred_precision),
        occurred_start=fields.get("occurred_start", entry.occurred_start),
        occurred_end=fields.get("occurred_end", entry.occurred_end),
        era_label=fields.get("era_label", entry.era_label),
        answered_prompt_id=entry.answered_prompt_id,
        conflict_of_entry_id=entry.id,
    )
    session.add(copy)
    session.commit()
    logger.info("Stored conflict copy %s of entry %s", copy.id, entry.id)
    return copy


def set_cadence(
    session: Session,
    *,
    journal_id: str,
    cadence: Cadence,
    cadence_n: int | None = None,
    timezone: str = "UTC",
) -> Journal:
    """Set how often this journal surfaces a question — mirrors `people.set_default_audience`.

    A Steward action (the admin router guards it), so there is no journaler check here. The
    `CadenceUpdate` schema has already checked that `every_n_days` carries a positive
    `cadence_n` and that `timezone` names a real zone; `cadence_n` is stored only for
    `every_n_days` so a stale count left over from a previous mode cannot leak back in.
    """
    journal = session.get(Journal, journal_id)
    if journal is None:
        raise NotFoundError("We couldn't find that journal.")
    journal.cadence = cadence
    journal.cadence_n = cadence_n if cadence is Cadence.every_n_days else None
    journal.timezone = timezone
    session.commit()
    logger.info(
        "Journal %s cadence set to %s (n=%s, tz=%s)",
        journal.id,
        cadence,
        journal.cadence_n,
        timezone,
    )
    return journal
