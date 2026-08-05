"""What an import would do, computed without doing any of it.

Every collection is classified against this instance's own rows, re-serialised through the
same `*_record` function the exporter used — reusing the writer's serializer is what makes
"identical" mean identical, rather than needing a second, driftable field list.

Per-collection disposition rules:

- `entries`, `prompts`, `life_facts` (the three `SyncMixin` tables): equal (ignoring
  `rev`/`updated_at`) -> `identical`. Otherwise the newer-wins test decides `updated` vs
  `conflict` — by `rev` when the archive shares this instance's lineage, by `updated_at`
  otherwise (a `rev` is an instance-local counter and is meaningless across instances).
- `journal`: equal -> `identical`; different -> `conflict`. A journal's title/cadence
  diverging is a real decision a Steward should see, not something either side should win
  silently.
- `people`: equal ignoring only `created_at` -> `identical` (two instances legitimately
  disagree about when a row was first seen); any other field differing -> `conflict`, named.
- `grants`, `audiences`, `audience_members`, `entry_shares`: presence-only. These rows have
  no meaningful "newer" — a grant either exists locally or it doesn't — so once a local row
  exists the disposition is `identical`, never `conflict`.
"""

import logging
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.export.canonical import (
    CONTENT_EXCLUDED,
    Record,
    audience_member_record,
    audience_record,
    entry_record,
    entry_share_record,
    grant_record,
    journal_record,
    life_fact_record,
    person_record,
    prompt_record,
)
from evertold.export.manifest import DATA_MEMBERS
from evertold.importer.people import ImportPlanError, PersonCandidate, match_people
from evertold.importer.reader import Archive, key_of
from evertold.instance import get_instance_id
from evertold.models import (
    Audience,
    AudienceMember,
    Entry,
    EntryShare,
    Grant,
    Journal,
    LifeFact,
    Person,
    Prompt,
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
    "data/prompts.json": Prompt,
    "data/entry_shares.json": EntryShare,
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
    "data/prompts.json": prompt_record,
    "data/entry_shares.json": entry_share_record,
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
    "data/prompts.json": "prompts",
    "data/entry_shares.json": "entry_shares",
}

#: The three `SyncMixin` collections: the only ones with a `rev`/`updated_at` to compare.
_REV_MEMBERS = frozenset({"data/entries.json", "data/prompts.json", "data/life_facts.json"})

_MEMBER_JOURNAL = "data/journal.json"
_MEMBER_PEOPLE = "data/people.json"


def _collection_name(member: str) -> str:
    return member.removeprefix("data/").removesuffix(".json")


def _local_row(session: Session, member: str, record: dict[str, Any]) -> Base | None:
    model = _MEMBER_MODEL[member]
    if member == "data/grants.json":
        return session.get(model, (record["journal_id"], record["person_id"]))
    if member == "data/audience_members.json":
        return session.get(model, (record["audience_id"], record["person_id"]))
    return session.get(model, record["id"])


def _classify_syncable(
    archive_rec: Record, local_rec: Record, *, same_lineage: bool
) -> tuple[Disposition, str]:
    stripped_archive = {k: v for k, v in archive_rec.items() if k not in CONTENT_EXCLUDED}
    stripped_local = {k: v for k, v in local_rec.items() if k not in CONTENT_EXCLUDED}
    if stripped_archive == stripped_local:
        return Disposition.identical, "Already here, unchanged."

    if same_lineage:
        archive_is_newer = int(archive_rec["rev"]) > local_rec["rev"]
        local_is_newer = int(archive_rec["rev"]) < local_rec["rev"]
        newer_field = "rev"
    else:
        archive_is_newer = archive_rec["updated_at"] > local_rec["updated_at"]
        local_is_newer = archive_rec["updated_at"] < local_rec["updated_at"]
        newer_field = "updated_at"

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
    archive_cmp = {k: v for k, v in archive_rec.items() if k != "created_at"}
    local_cmp = {k: v for k, v in local_rec.items() if k != "created_at"}
    if archive_cmp == local_cmp:
        return Disposition.identical, "Already here, unchanged."
    differing = sorted(k for k in archive_cmp if archive_cmp[k] != local_cmp.get(k))
    field = differing[0] if differing else "details"
    return Disposition.conflict, f"This instance's {field} differs from the archive's."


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


def _guard_journal_identity(
    session: Session, archive: Archive, candidates: list[PersonCandidate]
) -> None:
    """Refuse an archive that mixes journals; warn (but still allow) a new journal whose
    writer already has one locally — two journals for one person is legal."""
    for entry in archive.entries:
        if entry["journal_id"] != archive.journal_id:
            raise ImportPlanError("That archive mixes memories from more than one journal.")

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


def build_plan(session: Session, archive: Archive) -> ImportPlan:
    """Classify every record in `archive` against this instance's own rows. Writes nothing."""
    local_instance_id = get_instance_id()
    same_lineage = archive.instance_id == local_instance_id

    candidates = match_people(session, archive)
    _guard_journal_identity(session, archive, candidates)

    records: list[RecordPlan] = []
    max_archive_rev = 0

    for member in DATA_MEMBERS:
        attr = _MEMBER_ARCHIVE_ATTR[member]
        archive_records: list[Record] = (
            [archive.journal] if member == _MEMBER_JOURNAL else getattr(archive, attr)
        )
        collection = _collection_name(member)

        for archive_rec in archive_records:
            key = key_of(member, archive_rec)
            local_row = _local_row(session, member, archive_rec)

            if local_row is None:
                disposition, reason = Disposition.new, "Not in this instance yet."
            else:
                local_rec = _MEMBER_RECORD_FN[member](local_row)
                disposition, reason = _classify(
                    member, archive_rec, local_rec, same_lineage=same_lineage
                )

            records.append(
                RecordPlan(collection=collection, key=key, disposition=disposition, reason=reason)
            )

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
    )
