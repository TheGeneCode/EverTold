"""Schemas for importing an archive back into an instance."""

from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal, Self

from pydantic import BaseModel

from evertold.importer.plan import Disposition
from evertold.importer.reader import key_of

if TYPE_CHECKING:
    # Type-only: schemas describe the wire, and importing a domain service at runtime would
    # invert that layering (every router imports schemas, not the other way round).
    from evertold.importer.apply import ImportResult
    from evertold.importer.plan import ImportPlan, PersonCandidate, RecordPlan
    from evertold.importer.reader import Archive


class ImportPersonOut(BaseModel):
    """One archive person and how the Steward's screen suggests handling them."""

    archive_person_id: str
    display_name: str
    match: str
    local_person_id: str | None
    is_journaler: bool
    has_grant_in_archive: bool
    suggested_action: str
    suggested_restore_grant: bool
    new_audiences: list[str]


class ImportCountsOut(BaseModel):
    new: int
    updated: int
    identical: int
    conflict: int


class ImportConflictOut(BaseModel):
    """One record named for the diff screen — a conflict or a replacement."""

    collection: str
    key: str
    title: str | None
    reason: str


#: The archive field a conflict's display title is drawn from, per collection. Collections
#: with no natural title (grants, audiences, audience_members, entry_shares) never produce a
#: `conflict` disposition in the first place (see `importer/plan.py`), so they need none.
_CONFLICT_TITLE_FIELD: dict[str, str] = {
    "journal": "title",
    "people": "display_name",
    "life_facts": "name",
    "entries": "title",
    "attachments": "original_filename",
    "prompts": "rendered_text",
}


def _conflict_title(collection: str, record: dict[str, Any] | None) -> str | None:
    if record is None:
        return None
    field = _CONFLICT_TITLE_FIELD.get(collection)
    if field is None:
        return None
    value = record.get(field)
    return value if isinstance(value, str) and value else None


def _record_rows(
    plan: "ImportPlan",
    records_by_key: dict[str, dict[str, dict[str, Any]]],
    predicate: Callable[["RecordPlan"], bool],
) -> list[ImportConflictOut]:
    """Plan records matching `predicate`, named for the diff screen.

    Capped at 50: a diff screen a Steward can actually read, not a dump of every row a
    heavily-diverged archive disagrees about.
    """
    return [
        ImportConflictOut(
            collection=record.collection,
            key=record.key,
            title=_conflict_title(
                record.collection, records_by_key[record.collection].get(record.key)
            ),
            reason=record.reason,
        )
        for record in plan.records
        if predicate(record)
    ][:50]


def _person_out(candidate: "PersonCandidate", new_audiences: list[str]) -> ImportPersonOut:
    """A person row; anyone the archive would add to a new audience is not pre-ticked."""
    return ImportPersonOut(
        archive_person_id=candidate.archive_person_id,
        display_name=candidate.display_name,
        match=candidate.match.value,
        local_person_id=candidate.local_person_id,
        is_journaler=candidate.is_journaler,
        has_grant_in_archive=candidate.has_grant_in_archive,
        suggested_action=candidate.suggested_action.value,
        suggested_restore_grant=candidate.already_has_local_grant and not new_audiences,
        new_audiences=new_audiences,
    )


class ImportPlanOut(BaseModel):
    """What an import would do, for the Steward's review screen before anything is written."""

    format_version: int
    archive_instance_id: str
    local_instance_id: str
    same_lineage: bool
    journal_id: str
    journal_title: str
    journaler_display_name: str
    generated_at: datetime
    totals: ImportCountsOut
    by_collection: dict[str, ImportCountsOut]
    conflicts: list[ImportConflictOut]
    replacements: list[ImportConflictOut]
    people: list[ImportPersonOut]

    @classmethod
    def from_plan(cls, plan: "ImportPlan", archive: "Archive") -> Self:
        archive_records: dict[str, list[dict[str, Any]]] = {
            "journal": [archive.journal],
            "people": archive.people,
            "grants": archive.grants,
            "audiences": archive.audiences,
            "audience_members": archive.audience_members,
            "life_facts": archive.life_facts,
            "entries": archive.entries,
            "attachments": archive.attachments,
            "prompts": archive.prompts,
            "entry_shares": archive.entry_shares,
        }
        records_by_key = {
            collection: {key_of(f"data/{collection}.json", record): record for record in records}
            for collection, records in archive_records.items()
        }

        conflicts = _record_rows(
            plan, records_by_key, lambda record: record.disposition == Disposition.conflict
        )
        replacements = _record_rows(
            plan,
            records_by_key,
            lambda record: (
                record.collection == "entries" and record.disposition == Disposition.updated
            ),
        )

        counts = plan.counts()
        return cls(
            format_version=archive.manifest["format_version"],
            archive_instance_id=plan.archive_instance_id,
            local_instance_id=plan.local_instance_id,
            same_lineage=plan.same_lineage,
            journal_id=plan.journal_id,
            journal_title=plan.journal_title,
            journaler_display_name=plan.journaler_display_name,
            generated_at=archive.manifest["generated_at"],
            totals=ImportCountsOut(**plan.totals()),
            by_collection={
                collection: ImportCountsOut(**tally) for collection, tally in counts.items()
            },
            conflicts=conflicts,
            replacements=replacements,
            people=[
                _person_out(candidate, plan.new_memberships.get(candidate.archive_person_id, []))
                for candidate in plan.people
            ],
        )


class ImportDecisionIn(BaseModel):
    """One of the Steward's choices about an archive person, submitted back with `/apply`."""

    archive_person_id: str
    action: Literal["map", "create", "skip"]
    local_person_id: str | None = None
    restore_grant: bool = False


class ImportResultOut(BaseModel):
    applied: dict[str, ImportCountsOut]
    totals: ImportCountsOut
    conflict_copy_ids: list[str]
    created_person_ids: list[str]
    restored_grant_person_ids: list[str]
    skipped_person_ids: list[str]
    dropped_references: int
    imported_blob_count: int
    preserved_copy_ids: list[str]
    withheld_memberships: int

    @classmethod
    def from_result(cls, result: "ImportResult") -> Self:
        applied = {
            collection: ImportCountsOut(**tally) for collection, tally in result.applied.items()
        }
        totals = ImportCountsOut(
            new=sum(tally.new for tally in applied.values()),
            updated=sum(tally.updated for tally in applied.values()),
            identical=sum(tally.identical for tally in applied.values()),
            conflict=sum(tally.conflict for tally in applied.values()),
        )
        return cls(
            applied=applied,
            totals=totals,
            conflict_copy_ids=result.conflict_copy_ids,
            created_person_ids=result.created_person_ids,
            restored_grant_person_ids=result.restored_grant_person_ids,
            skipped_person_ids=result.skipped_person_ids,
            dropped_references=result.dropped_references,
            imported_blob_count=result.imported_blob_count,
            preserved_copy_ids=result.preserved_copy_ids,
            withheld_memberships=result.withheld_memberships,
        )
