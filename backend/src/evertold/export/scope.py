"""What an archive contains, decided in exactly one place.

Prompts and facts are scoped by composing the rule that already governs the equivalent read
(the sync pull's journaler-or-author rule for prompts, its journaler-only rule for facts).
Entries are the one deliberate exception: `visible_entry_filter` governs every other read
path (list, feed, search, sync) and keeps drafts/private entries journaler-only with no
Steward branch, but an export the Steward runs is not one of those reads — it is the family's
walk-away archive, and per `docs/ARCHITECTURE.md` §Export/Import a Journaler or Steward's
archive is the *whole* journal, private entries and drafts and trash included, even though
neither can read those entries through any other path. `resolve()` is the only place that
carve-out is allowed to exist; do not add a matching branch to `visible_entry_filter` itself,
and do not let a non-owner caller (a Viewer) reach it.

A non-owner archive is exactly what that Viewer can already read: entries under
`visible_entry_filter`, live attachments and reactions only (tombstones are owner-only, as in
`attachments/service.py::readable_attachment`), only their own grant, audience memberships
and the audiences they belong to, only entry shares naming them or one of their audiences,
and people as names only (the writer withholds contact details). Otherwise a Viewer's export
leaks removed photos, the family's contact details and the sharing graph (BACKLOG #32).
"""

import logging
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals.service import NotFoundError
from evertold.journals.visibility import visible_entry_filter
from evertold.models import (
    Attachment,
    Audience,
    AudienceMember,
    Entry,
    EntryShare,
    Grant,
    Journal,
    LifeFact,
    Person,
    Prompt,
    Reaction,
)

logger = logging.getLogger(__name__)


class ScopeKind(StrEnum):
    journal = "journal"
    selection = "selection"
    entry = "entry"


@dataclass(frozen=True)
class ExportScope:
    kind: ScopeKind
    journal_id: str
    entry_ids: tuple[str, ...] = ()
    occurred_from: date | None = None
    occurred_to: date | None = None
    era_label: str | None = None


@dataclass(frozen=True)
class ScopedRows:
    journal: Journal
    journaler_display_name: str
    entries: list[Entry]
    attachments: list[Attachment]
    entry_shares: list[EntryShare]
    prompts: list[Prompt]
    life_facts: list[LifeFact]
    audiences: list[Audience]
    audience_members: list[AudienceMember]
    people: list[Person]
    grants: list[Grant]
    reactions: list[Reaction]
    questions: dict[str, str]
    is_owner: bool


def resolve(session: Session, person_id: str, scope: ExportScope) -> ScopedRows:
    """Turn `scope` into the concrete rows a caller may archive.

    Every collection here mirrors an existing read path exactly (see module docstring); this
    function's job is composing those rules for one journal, not inventing new ones.
    """
    journal = session.get(Journal, scope.journal_id)
    if journal is None:
        raise NotFoundError("We couldn't find that journal.")

    person = session.get(Person, person_id)
    is_journaler = journal.journaler_person_id == person_id
    is_owner = is_journaler or (person is not None and person.is_steward)

    has_grant = (
        session.execute(
            sa.select(Grant.journal_id).where(
                Grant.journal_id == journal.id, Grant.person_id == person_id
            )
        ).scalar_one_or_none()
        is not None
    )
    if not is_owner and not has_grant:
        # No oracle: a journal you cannot reach is indistinguishable from one that does not
        # exist, matching `list_entries` / `_require_journaler`.
        raise NotFoundError("We couldn't find that journal.")

    if is_owner:
        # The export carve-out (module docstring): a Journaler already reaches every one of
        # their own entries through `visible_entry_filter`'s `is_journaler` branch, so this
        # only *widens* anything for a Steward — who gets the whole journal here, unlike any
        # other read path.
        entry_query = sa.select(Entry).where(Entry.journal_id == journal.id)
    else:
        entry_query = sa.select(Entry).where(
            Entry.journal_id == journal.id, visible_entry_filter(person_id)
        )
    if scope.kind == ScopeKind.entry:
        if not scope.entry_ids:
            # A malformed request, not a permission question — but the same "not found"
            # copy as an id that names nothing keeps this from becoming a second oracle.
            raise NotFoundError("We couldn't find that memory.")
        entry_query = entry_query.where(Entry.id == scope.entry_ids[0])
    elif scope.kind == ScopeKind.selection:
        if scope.entry_ids:
            entry_query = entry_query.where(Entry.id.in_(scope.entry_ids))
        if scope.occurred_from is not None:
            entry_query = entry_query.where(
                Entry.occurred_start.is_not(None), Entry.occurred_start >= scope.occurred_from
            )
        if scope.occurred_to is not None:
            entry_query = entry_query.where(
                Entry.occurred_start.is_not(None), Entry.occurred_start <= scope.occurred_to
            )
        if scope.era_label is not None:
            entry_query = entry_query.where(Entry.era_label == scope.era_label)
    # ScopeKind.journal narrows nothing further.

    entries = list(session.execute(entry_query.order_by(Entry.id)).scalars())
    if scope.kind == ScopeKind.entry and not entries:
        raise NotFoundError("We couldn't find that memory.")

    entry_ids_found = [entry.id for entry in entries]

    # Audiences this caller belongs to; only consulted for non-owners.
    my_audience_ids = sa.select(AudienceMember.audience_id).where(
        AudienceMember.person_id == person_id
    )

    # Scoped by the already-resolved entry set, so it inherits the visibility decision rather
    # than making a new one — same reasoning as `reactions` below. Owners get tombstoned rows
    # too (see `canonical.py::attachment_record`'s note): the archive is the family's whole
    # history. A non-owner gets live rows only, mirroring `readable_attachment`.
    attachment_query = sa.select(Attachment).where(Attachment.entry_id.in_(entry_ids_found))
    if not is_owner:
        attachment_query = attachment_query.where(Attachment.deleted_at.is_(None))
    attachments = list(
        session.execute(
            attachment_query.order_by(
                Attachment.entry_id, Attachment.position, Attachment.created_at
            )
        ).scalars()
    )

    share_query = sa.select(EntryShare).where(EntryShare.entry_id.in_(entry_ids_found))
    if not is_owner:
        share_query = share_query.where(
            sa.or_(EntryShare.person_id == person_id, EntryShare.audience_id.in_(my_audience_ids))
        )
    entry_shares = list(session.execute(share_query.order_by(EntryShare.id)).scalars())

    # Owners get live and tombstoned: "export must always work" (CLAUDE.md), so a withdrawn
    # reaction still belongs in an owner's archive data even though it will not appear in
    # journal.md's sentences (export/markdown.py handles that filter). Non-owners: live only.
    reaction_query = sa.select(Reaction).where(Reaction.entry_id.in_(entry_ids_found))
    if not is_owner:
        reaction_query = reaction_query.where(Reaction.deleted_at.is_(None))
    reactions = list(
        session.execute(reaction_query.order_by(Reaction.created_at, Reaction.id)).scalars()
    )

    if is_journaler or (person is not None and person.is_steward):
        prompt_query = sa.select(Prompt).where(Prompt.journal_id == journal.id)
    else:
        prompt_query = sa.select(Prompt).where(
            Prompt.journal_id == journal.id, Prompt.author_person_id == person_id
        )
    prompts_by_id = {
        prompt.id: prompt for prompt in session.execute(prompt_query.order_by(Prompt.id)).scalars()
    }

    # An answered prompt outside the journaler/author set above (e.g. a reservoir-drawn
    # prompt a Viewer did not author, answered by an entry the Viewer can see) still owes
    # `journal.md` its question text — the entry is visible, so the question that sparked it
    # is not new information. Scoped to this journal, mirroring `Entry.answered_prompt`'s own
    # join condition, so a forged cross-journal id cannot pull in a foreign prompt.
    missing_prompt_ids = {
        entry.answered_prompt_id
        for entry in entries
        if entry.answered_prompt_id is not None and entry.answered_prompt_id not in prompts_by_id
    }
    if missing_prompt_ids:
        extra_prompts = session.execute(
            sa.select(Prompt).where(
                Prompt.id.in_(missing_prompt_ids), Prompt.journal_id == journal.id
            )
        ).scalars()
        for prompt in extra_prompts:
            prompts_by_id[prompt.id] = prompt

    prompts = [prompts_by_id[key] for key in sorted(prompts_by_id)]

    questions = {
        entry.id: prompts_by_id[entry.answered_prompt_id].rendered_text
        for entry in entries
        if entry.answered_prompt_id is not None and entry.answered_prompt_id in prompts_by_id
    }

    life_facts = (
        list(
            session.execute(
                sa.select(LifeFact).where(LifeFact.journal_id == journal.id).order_by(LifeFact.id)
            ).scalars()
        )
        if is_owner
        else []
    )

    audience_query = sa.select(Audience).where(Audience.journal_id == journal.id)
    if not is_owner:
        audience_query = audience_query.where(Audience.id.in_(my_audience_ids))
    audiences = list(session.execute(audience_query.order_by(Audience.id)).scalars())
    audience_ids = [audience.id for audience in audiences]
    member_query = sa.select(AudienceMember).where(AudienceMember.audience_id.in_(audience_ids))
    grant_query = sa.select(Grant).where(Grant.journal_id == journal.id)
    if not is_owner:
        member_query = member_query.where(AudienceMember.person_id == person_id)
        grant_query = grant_query.where(Grant.person_id == person_id)
    audience_members = list(
        session.execute(
            member_query.order_by(AudienceMember.audience_id, AudienceMember.person_id)
        ).scalars()
    )
    grants = list(
        session.execute(grant_query.order_by(Grant.journal_id, Grant.person_id)).scalars()
    )

    referenced_person_ids: set[str] = {journal.journaler_person_id}
    referenced_person_ids.update(grant.person_id for grant in grants)
    referenced_person_ids.update(member.person_id for member in audience_members)
    referenced_person_ids.update(
        share.person_id for share in entry_shares if share.person_id is not None
    )
    referenced_person_ids.update(
        prompt.author_person_id for prompt in prompts if prompt.author_person_id is not None
    )
    referenced_person_ids.update(
        fact.suggested_by_person_id
        for fact in life_facts
        if fact.suggested_by_person_id is not None
    )
    # Reactors join the people set explicitly. `people` is otherwise built from grants,
    # audiences and prompt authors — and a family member who reacted and whose grant was later
    # revoked appears in none of the three, which would leave `reactions.json` naming a
    # `person_id` that `people.json` does not contain. Same reasoning that already unions
    # prompt authors.
    referenced_person_ids.update(reaction.person_id for reaction in reactions)

    people = list(
        session.execute(
            sa.select(Person).where(Person.id.in_(referenced_person_ids)).order_by(Person.id)
        ).scalars()
    )
    found_person_ids = {found.id for found in people}
    for missing_id in sorted(referenced_person_ids - found_person_ids):
        logger.warning(
            "Export %s references a person that no longer exists: %s", journal.id, missing_id
        )

    return ScopedRows(
        journal=journal,
        journaler_display_name=journal.journaler_display_name,
        entries=entries,
        attachments=attachments,
        entry_shares=entry_shares,
        prompts=prompts,
        life_facts=life_facts,
        audiences=audiences,
        audience_members=audience_members,
        people=people,
        grants=grants,
        reactions=reactions,
        questions=questions,
        is_owner=is_owner,
    )
