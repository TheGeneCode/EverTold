"""What an import would do, computed without doing any of it.

Every collection is classified against this instance's own rows, re-serialised through the
same `*_record` function the exporter used — reusing the writer's serializer is what makes
"identical" mean identical, rather than needing a second, driftable field list.

**Everything is compared in this instance's coordinates, never the archive's.** An archive's
person ids are its own: a Steward may map one onto a differently-id'd local person, or decline
to import them at all, and `apply` writes every row through that mapping (`_remap_person`).
Classifying an archive record as written would therefore report `apply`'s own re-resolution as
a divergence, and re-importing an archive already imported would flag half of it as a conflict
forever. So `build_plan` resolves the same `archive id -> local id` map `apply` will use — from
the caller's decisions, or from the suggested matches when the caller has none yet — looks
local rows up under the mapped id, and localises each record's instance-local references
before comparing. What survives that is real content divergence.

Per-collection disposition rules:

- Before anything is classified, every record — its claimed journal, each parent reference
  it carries, and any local row of the same id — must be bound to the archive's own journal
  (`importer/binding.py`, BACKLOG #29); one that is not refuses the whole archive.
- `entries`, `prompts`, `life_facts` (the three `SyncMixin` tables): equal (ignoring
  `rev`/`updated_at`) -> `identical`. Otherwise the newer-wins test decides `updated` vs
  `conflict` — by `rev` when the archive shares this instance's lineage, by `updated_at`
  otherwise (a `rev` is an instance-local counter and is meaningless across instances).
- `journal`: equal -> `identical`; different -> `conflict`. A journal's title/cadence
  diverging is a real decision a Steward should see, not something either side should win
  silently.
- `people`: matched to a local person -> `identical` unless their name differs. An import
  creates a person with their display name and nothing else — contact details and
  steward-ness are deliberately not carried over (see `apply._apply_people`) — so those
  fields can never be a divergence a Steward has to decide about.
- `grants`, `audiences`, `audience_members`, `entry_shares`: presence-only. These rows have
  no meaningful "newer" — a grant either exists locally or it doesn't — so once a local row
  exists the disposition is `identical`, never `conflict`.
"""

import logging
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.export.canonical import (
    CONTENT_EXCLUDED,
    Record,
    attachment_record,
    audience_member_record,
    audience_record,
    entry_record,
    entry_share_record,
    grant_record,
    journal_record,
    life_fact_record,
    person_record,
    prompt_record,
    reaction_record,
)
from evertold.export.manifest import DATA_MEMBERS
from evertold.importer.binding import assert_bound_to_journal
from evertold.importer.people import (
    ImportPlanError,
    PersonAction,
    PersonCandidate,
    PersonDecision,
    folded_name,
    match_people,
    resolve_id_map,
)
from evertold.importer.reader import Archive, key_of
from evertold.instance import get_instance_id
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
    ReservoirPrompt,
)
from evertold.models.base import Base

logger = logging.getLogger(__name__)

__all__ = [
    "Disposition",
    "ImportPlan",
    "ImportPlanError",
    "RecordPlan",
    "build_plan",
]


class Disposition(StrEnum):
    new = "new"
    updated = "updated"  # the archive is newer; it wins
    identical = "identical"
    conflict = "conflict"  # the local row is newer or equally-old-but-different; it is kept
    # and the archive's version is stored beside it


@dataclass(frozen=True)
class RecordPlan:
    collection: str  # a DATA_MEMBERS basename: "entries", "prompts", …
    key: str
    disposition: Disposition
    reason: str  # one plain sentence, shown in the diff


@dataclass(frozen=True)
class ImportPlan:
    archive_instance_id: str
    local_instance_id: str
    same_lineage: bool
    journal_id: str
    journal_title: str
    journaler_display_name: str
    records: list[RecordPlan]
    people: list[PersonCandidate]
    max_archive_rev: int
    #: Archive person id -> sorted names of the audiences they would newly join. Applied only
    #: for people whose restore box is ticked (BACKLOG #29).
    new_memberships: dict[str, list[str]] = field(default_factory=dict)

    def counts(self) -> dict[str, dict[str, int]]:
        """Per-collection disposition tallies, e.g. `{"entries": {"new": 3, ...}, ...}`."""
        result: dict[str, dict[str, int]] = {}
        for record in self.records:
            bucket = result.setdefault(
                record.collection, {"new": 0, "updated": 0, "identical": 0, "conflict": 0}
            )
            bucket[record.disposition.value] += 1
        return result

    def totals(self) -> dict[str, int]:
        """Disposition tallies across every collection."""
        totals = {"new": 0, "updated": 0, "identical": 0, "conflict": 0}
        for record in self.records:
            totals[record.disposition.value] += 1
        return totals


#: Data member -> ORM model, for the local-row lookup.
_MEMBER_MODEL: dict[str, type[Base]] = {
    "data/journal.json": Journal,
    "data/people.json": Person,
    "data/grants.json": Grant,
    "data/audiences.json": Audience,
    "data/audience_members.json": AudienceMember,
    "data/life_facts.json": LifeFact,
    "data/entries.json": Entry,
    "data/attachments.json": Attachment,
    "data/prompts.json": Prompt,
    "data/entry_shares.json": EntryShare,
    "data/reactions.json": Reaction,
}

#: Data member -> the exporter's own serializer, so "identical" means byte-for-byte identical
#: to what a re-export would produce.
_MEMBER_RECORD_FN: dict[str, Any] = {
    "data/journal.json": journal_record,
    "data/people.json": person_record,
    "data/grants.json": grant_record,
    "data/audiences.json": audience_record,
    "data/audience_members.json": audience_member_record,
    "data/life_facts.json": life_fact_record,
    "data/entries.json": entry_record,
    "data/attachments.json": attachment_record,
    "data/prompts.json": prompt_record,
    "data/entry_shares.json": entry_share_record,
    "data/reactions.json": reaction_record,
}

#: Data member -> the `Archive` attribute holding its records.
_MEMBER_ARCHIVE_ATTR: dict[str, str] = {
    "data/journal.json": "journal",
    "data/people.json": "people",
    "data/grants.json": "grants",
    "data/audiences.json": "audiences",
    "data/audience_members.json": "audience_members",
    "data/life_facts.json": "life_facts",
    "data/entries.json": "entries",
    "data/attachments.json": "attachments",
    "data/prompts.json": "prompts",
    "data/entry_shares.json": "entry_shares",
    "data/reactions.json": "reactions",
}

#: The five `SyncMixin` collections: the only ones with a `rev`/`updated_at` to compare.
_REV_MEMBERS = frozenset(
    {
        "data/entries.json",
        "data/prompts.json",
        "data/life_facts.json",
        "data/reactions.json",
        "data/attachments.json",
    }
)

_MEMBER_JOURNAL = "data/journal.json"
_MEMBER_PEOPLE = "data/people.json"


def _collection_name(member: str) -> str:
    return member.removeprefix("data/").removesuffix(".json")


#: Data member -> the fields holding a person reference that `apply` re-resolves to a local id
#: (`apply._remap_person`). Localised before comparison so the re-resolution itself is never
#: mistaken for a change to the record.
_PERSON_REF_FIELDS: dict[str, tuple[str, ...]] = {
    "data/journal.json": ("journaler_person_id",),
    "data/life_facts.json": ("suggested_by_person_id",),
    "data/prompts.json": ("author_person_id",),
    "data/reactions.json": ("person_id",),
}

#: Rows whose primary key embeds a person id, so the local lookup has to use the mapped one.
_PERSON_KEYED_MEMBERS = frozenset(
    {"data/people.json", "data/grants.json", "data/audience_members.json"}
)


def _local_row(
    session: Session, member: str, record: dict[str, Any], id_map: dict[str, str]
) -> Base | None:
    """The local row this archive record would be written over, looked up under the *local*
    person id — an archive id keyed straight into `session.get` finds nothing once a Steward
    has mapped that person onto a differently-id'd local one."""
    model = _MEMBER_MODEL[member]
    if member in _PERSON_KEYED_MEMBERS:
        archive_person_id = record["id"] if member == _MEMBER_PEOPLE else record["person_id"]
        local_person_id = id_map.get(archive_person_id)
        if local_person_id is None:
            # Nobody local to own the row: apply will create the person (and with them this
            # row) or drop it, and either way there is nothing here to compare against.
            return None
        if member == _MEMBER_PEOPLE:
            return session.get(model, local_person_id)
        parent_id = record["journal_id"] if member == "data/grants.json" else record["audience_id"]
        return session.get(model, (parent_id, local_person_id))
    return session.get(model, record["id"])


def _localise(session: Session, member: str, record: Record, id_map: dict[str, str]) -> Record:
    """`record` as `apply` would write it: every instance-local reference resolved the same
    way, so the comparison that follows measures content rather than re-resolution."""
    person_fields = _PERSON_REF_FIELDS.get(member, ())
    if not person_fields and member != "data/prompts.json":
        return record

    localised = dict(record)
    for person_field in person_fields:
        archive_person_id = localised[person_field]
        localised[person_field] = (
            None if archive_person_id is None else id_map.get(archive_person_id)
        )

    if member == "data/prompts.json":
        reservoir_prompt_id = localised["reservoir_prompt_id"]
        if (
            reservoir_prompt_id is not None
            and session.get(ReservoirPrompt, reservoir_prompt_id) is None
        ):
            # Mirrors `apply._prompt_row`: the reservoir is global product content, not archive
            # content, so a question this instance never seeded is dropped rather than imported.
            localised["reservoir_prompt_id"] = None

    return localised


#: Entry fields that decide who can read an entry; an import changing one is called out.
_ACCESS_FIELDS = ("visibility", "status", "deleted_at")


def _newer_field(same_lineage: bool) -> str:
    """The field newer-ness is judged on: `rev` within one lineage, else `updated_at`."""
    return "rev" if same_lineage else "updated_at"


def _classify_syncable(
    archive_rec: Record, local_rec: Record, *, same_lineage: bool
) -> tuple[Disposition, str]:
    stripped_archive = {k: v for k, v in archive_rec.items() if k not in CONTENT_EXCLUDED}
    stripped_local = {k: v for k, v in local_rec.items() if k not in CONTENT_EXCLUDED}
    if stripped_archive == stripped_local:
        return Disposition.identical, "Already here, unchanged."

    newer_field = _newer_field(same_lineage)
    if same_lineage:
        archive_is_newer = int(archive_rec["rev"]) > local_rec["rev"]
        local_is_newer = int(archive_rec["rev"]) < local_rec["rev"]
    else:
        archive_is_newer = archive_rec["updated_at"] > local_rec["updated_at"]
        local_is_newer = archive_rec["updated_at"] < local_rec["updated_at"]

    if archive_is_newer:
        return (
            Disposition.updated,
            f"The archive's {newer_field} is newer than this instance's; it will replace it.",
        )
    if local_is_newer:
        return (
            Disposition.conflict,
            "This instance has a newer version — the archive's copy will be kept beside it.",
        )
    return Disposition.conflict, "Both versions changed independently."


def _classify_journal(archive_rec: Record, local_rec: Record) -> tuple[Disposition, str]:
    if archive_rec == local_rec:
        return Disposition.identical, "Already here, unchanged."
    return (
        Disposition.conflict,
        "This instance's journal details differ from the archive's — review before importing.",
    )


def _classify_person(archive_rec: Record, local_rec: Record) -> tuple[Disposition, str]:
    # Only the display name is compared. Importing a person copies their name and nothing
    # else — `apply._apply_people` deliberately leaves email, phone and steward-ness off an
    # unclaimed row, and never touches a person who already exists — so a difference in any
    # of those is the design working, not a divergence for a Steward to resolve.
    #
    # Compared the way `match_people` matched them: it folds case and strips, so treating
    # "ruth" and "Ruth" as different here would mark the person it just matched as a conflict
    # on every single import, forever.
    if folded_name(archive_rec["display_name"]) == folded_name(local_rec["display_name"]):
        return Disposition.identical, "Already here, unchanged."
    return Disposition.conflict, "This instance records a different name for them."


def _classify_join() -> tuple[Disposition, str]:
    # Presence already resolved `new` before this is called; a row that exists locally has
    # nothing to be "newer" than.
    return Disposition.identical, "Already here, unchanged."


def _classify(
    member: str, archive_rec: Record, local_rec: Record, *, same_lineage: bool
) -> tuple[Disposition, str]:
    if member in _REV_MEMBERS:
        return _classify_syncable(archive_rec, local_rec, same_lineage=same_lineage)
    if member == _MEMBER_JOURNAL:
        return _classify_journal(archive_rec, local_rec)
    if member == _MEMBER_PEOPLE:
        return _classify_person(archive_rec, local_rec)
    return _classify_join()


def _suggested_id_map(candidates: list[PersonCandidate]) -> dict[str, str]:
    """The `archive id -> local id` map a preview goes on, before the Steward has decided
    anything.

    Deliberately not `resolve_id_map(candidates, default_decisions(candidates))`: that raises
    when two archive people would land on one local person, which happens for an entirely
    ordinary archive — two family members sharing a first name both match the one local person
    of that name. Refusing to render the diff is the wrong answer to a question the Steward's
    own screen exists to settle, so a contested local person is claimed by nobody here. Both
    read as `new` until a decision arrives, and `resolve_id_map` still refuses the merge at
    apply time if one really is submitted.
    """
    claims: dict[str, list[str]] = {}
    for candidate in candidates:
        local_id = (
            candidate.local_person_id
            if candidate.suggested_action == PersonAction.map and candidate.local_person_id
            else candidate.archive_person_id
        )
        claims.setdefault(local_id, []).append(candidate.archive_person_id)

    return {
        archive_ids[0]: local_id
        for local_id, archive_ids in claims.items()
        if len(archive_ids) == 1
    }


def _guard_journal_identity(
    session: Session, archive: Archive, candidates: list[PersonCandidate]
) -> None:
    """Refuse an archive bound to any other journal — see `importer/binding.py`; warn (but
    still allow) a new journal whose writer already has one locally — two journals for one
    person is legal."""
    assert_bound_to_journal(session, archive)

    if session.get(Journal, archive.journal_id) is not None:
        return  # Existing journal: never rewrite its id.

    journaler = next((candidate for candidate in candidates if candidate.is_journaler), None)
    if journaler is None or journaler.local_person_id is None:
        return

    existing = session.execute(
        sa.select(Journal.id).where(Journal.journaler_person_id == journaler.local_person_id)
    ).first()
    if existing is not None:
        logger.warning(
            "Archive journal %s is new, but its journaler (local person %s) already has a "
            "local journal %s",
            archive.journal_id,
            journaler.local_person_id,
            existing[0],
        )


def build_plan(
    session: Session, archive: Archive, decisions: list[PersonDecision] | None = None
) -> ImportPlan:
    """Classify every record in `archive` against this instance's own rows. Writes nothing.

    `decisions` are the Steward's choices about the archive's people; the resulting
    `archive id -> local id` map is what makes the classification reflect what `apply` would
    actually write. A preview has no decisions yet and passes none, falling back to
    `_suggested_id_map` — the matches the Steward's screen opens on.
    """
    local_instance_id = get_instance_id()
    same_lineage = archive.instance_id == local_instance_id

    candidates = match_people(session, archive)
    _guard_journal_identity(session, archive, candidates)
    id_map = (
        resolve_id_map(candidates, decisions)[0]
        if decisions is not None
        else _suggested_id_map(candidates)
    )

    records: list[RecordPlan] = []
    max_archive_rev = 0
    audience_names = {a["id"]: a["name"] for a in archive.audiences}
    new_memberships: dict[str, list[str]] = {}

    for member in DATA_MEMBERS:
        attr = _MEMBER_ARCHIVE_ATTR[member]
        archive_records: list[Record] = (
            [archive.journal] if member == _MEMBER_JOURNAL else getattr(archive, attr)
        )
        collection = _collection_name(member)

        for archive_rec in archive_records:
            # The key stays in the archive's own coordinates: `apply` looks its dispositions
            # up by `key_of` on the same unmodified record.
            key = key_of(member, archive_rec)
            local_row = _local_row(session, member, archive_rec, id_map)

            if local_row is None:
                disposition, reason = Disposition.new, "Not in this instance yet."
            else:
                local_rec = _MEMBER_RECORD_FN[member](local_row)
                localised = _localise(session, member, archive_rec, id_map)
                disposition, reason = _classify(
                    member, localised, local_rec, same_lineage=same_lineage
                )
                if (
                    member == "data/entries.json"
                    and disposition == Disposition.updated
                    and any(localised[f] != local_rec[f] for f in _ACCESS_FIELDS)
                ):
                    reason = (
                        f"The archive's {_newer_field(same_lineage)} is newer than this "
                        "instance's; it will replace it and change who can read it."
                    )

            records.append(
                RecordPlan(collection=collection, key=key, disposition=disposition, reason=reason)
            )
            if member == "data/audience_members.json" and disposition == Disposition.new:
                name = audience_names.get(archive_rec["audience_id"])
                if name is None:
                    local_audience = session.get(Audience, archive_rec["audience_id"])
                    name = local_audience.name if local_audience is not None else None
                if name is not None:
                    new_memberships.setdefault(archive_rec["person_id"], []).append(name)

            if member in _REV_MEMBERS:
                max_archive_rev = max(max_archive_rev, int(archive_rec["rev"]))

    return ImportPlan(
        archive_instance_id=archive.instance_id,
        local_instance_id=local_instance_id,
        same_lineage=same_lineage,
        journal_id=archive.journal_id,
        journal_title=archive.manifest["journal"]["title"],
        journaler_display_name=archive.manifest["journal"]["journaler_display_name"],
        records=records,
        people=candidates,
        max_archive_rev=max_archive_rev,
        new_memberships={pid: sorted(names) for pid, names in new_memberships.items()},
    )
