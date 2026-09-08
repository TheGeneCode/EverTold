"""Matching an archive's people to this instance's, so access is re-granted deliberately.

An archive carries display names and ids, never credentials. Matching an id is proof of the
same person (ids are UUIDv7 and instance-independent); matching a name is a *suggestion* a
Steward confirms, because two families both have a Ruth.
"""

from dataclasses import dataclass
from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.importer.reader import Archive
from evertold.models import Grant, Person


class PersonMatch(StrEnum):
    by_id = "by_id"  # the same id already exists locally — certainly the same person
    by_name = "by_name"  # exactly one local person has this display name (case-folded)
    ambiguous = "ambiguous"  # two or more local people share the name
    none = "none"  # nobody plausible


class PersonAction(StrEnum):
    map = "map"  # use an existing local person; the archive id is rewritten to theirs
    create = "create"  # insert an unclaimed person with the archive's id and display name
    skip = "skip"  # drop this person; their memberships, shares and grants drop with them


class ImportPlanError(Exception):
    """An import whose decisions cannot be honoured. The message is shown to the Steward.

    Defined here rather than in `importer.plan` because `plan.build_plan` imports from this
    module (for `match_people`/`PersonCandidate`); the reverse import would be circular.
    """


@dataclass(frozen=True)
class PersonCandidate:
    archive_person_id: str
    display_name: str
    match: PersonMatch
    local_person_id: str | None
    is_journaler: bool  # the journal's writer — cannot be skipped
    has_grant_in_archive: bool  # holds reading access in the archive
    suggested_action: PersonAction
    # True only for a `by_id` match who already holds, on this journal, a local grant with the
    # same role the archive assigns them — the one case where re-affirming access is a no-op
    # rather than a new decision. Not part of the plan's published dataclass shape but needed
    # by `default_decisions` below, which takes no session of its own.
    already_has_local_grant: bool = False


@dataclass(frozen=True)
class PersonDecision:
    archive_person_id: str
    action: PersonAction
    local_person_id: str | None = None
    restore_grant: bool = False


def folded_name(display_name: str) -> str:
    """A display name reduced to what "the same person" means here: case and surrounding
    whitespace carry no meaning, so `"  ruth "` and `"Ruth"` are one person. Anything
    comparing two people's names must use this, or matching and classification disagree."""
    return display_name.strip().casefold()


def match_people(session: Session, archive: Archive) -> list[PersonCandidate]:
    """Candidate matches for every person in `archive`, against this instance's people.

    Name matching case-folds and strips (`"  ruth "` matches `"Ruth"`), and counts every local
    person who has not been **removed** (`person.removed_at`,
    `plans/complete/18 - remove-people/`). A removed person is not a match candidate: an import
    that silently re-attached an archive's records to somebody the Steward took out of the
    family would resurrect them by the back door, and the Steward reviewing the import plan
    has no way to see that is what a "matched" row means. An archive person whose only
    local twin is removed therefore reads as new.
    """
    local_people = list(
        session.execute(sa.select(Person).where(Person.removed_at.is_(None))).scalars()
    )
    local_by_id = {person.id: person for person in local_people}
    name_groups: dict[str, list[Person]] = {}
    for person in local_people:
        name_groups.setdefault(folded_name(person.display_name), []).append(person)

    journaler_archive_id = archive.journal.get("journaler_person_id")
    archive_grants_by_person = {grant["person_id"]: grant["role"] for grant in archive.grants}

    local_grants = list(
        session.execute(sa.select(Grant).where(Grant.journal_id == archive.journal_id)).scalars()
    )
    local_grant_role_by_person = {grant.person_id: grant.role.value for grant in local_grants}

    candidates: list[PersonCandidate] = []
    for record in archive.people:
        archive_id = record["id"]
        display_name = record["display_name"]
        has_grant = archive_id in archive_grants_by_person

        local_id: str | None
        if archive_id in local_by_id:
            match = PersonMatch.by_id
            local_id = archive_id
        else:
            group = name_groups.get(folded_name(display_name), [])
            if len(group) == 1:
                match = PersonMatch.by_name
                local_id = group[0].id
            elif len(group) > 1:
                match = PersonMatch.ambiguous
                local_id = None
            else:
                match = PersonMatch.none
                local_id = None

        suggested_action = (
            PersonAction.map
            if match in (PersonMatch.by_id, PersonMatch.by_name)
            else PersonAction.create
        )

        already_has_local_grant = (
            match == PersonMatch.by_id
            and has_grant
            and local_grant_role_by_person.get(local_id) == archive_grants_by_person[archive_id]
        )

        candidates.append(
            PersonCandidate(
                archive_person_id=archive_id,
                display_name=display_name,
                match=match,
                local_person_id=local_id,
                is_journaler=archive_id == journaler_archive_id,
                has_grant_in_archive=has_grant,
                suggested_action=suggested_action,
                already_has_local_grant=already_has_local_grant,
            )
        )
    return candidates


def default_decisions(candidates: list[PersonCandidate]) -> list[PersonDecision]:
    """The decisions a Steward sees before touching anything: map or create, never skip.

    `restore_grant` starts `False` for everyone except a `by_id` match who already holds an
    identical grant locally — re-affirming access somebody already has is not a new decision.
    """
    decisions: list[PersonDecision] = []
    for candidate in candidates:
        if candidate.suggested_action == PersonAction.map:
            decisions.append(
                PersonDecision(
                    archive_person_id=candidate.archive_person_id,
                    action=PersonAction.map,
                    local_person_id=candidate.local_person_id,
                    restore_grant=candidate.already_has_local_grant,
                )
            )
        else:
            decisions.append(
                PersonDecision(
                    archive_person_id=candidate.archive_person_id,
                    action=PersonAction.create,
                )
            )
    return decisions


def resolve_id_map(
    candidates: list[PersonCandidate], decisions: list[PersonDecision]
) -> tuple[dict[str, str], set[str], set[str]]:
    """Turn a Steward's decisions into `(archive_id -> local_id, skipped ids, grant-restore ids)`.

    Validates as it goes: a `map` naming a `local_person_id` this plan never surfaced, a
    `skip` on the journaler, or two archive people landing on the same local id (which would
    silently merge two family members) all raise `ImportPlanError` rather than resolving to
    something apply-time code would have to guess about.
    """
    candidates_by_id = {candidate.archive_person_id: candidate for candidate in candidates}
    known_local_ids = {
        candidate.local_person_id
        for candidate in candidates
        if candidate.local_person_id is not None
    }
    journaler_archive_id = next(
        (candidate.archive_person_id for candidate in candidates if candidate.is_journaler),
        None,
    )

    id_map: dict[str, str] = {}
    skipped: set[str] = set()
    restore_grants: set[str] = set()
    claimed_local_ids: dict[str, str] = {}

    for decision in decisions:
        if decision.archive_person_id not in candidates_by_id:
            raise ImportPlanError("That import plan names a person who isn't in the archive.")

        if decision.action == PersonAction.skip:
            if decision.archive_person_id == journaler_archive_id:
                raise ImportPlanError("The journal's writer can't be skipped.")
            skipped.add(decision.archive_person_id)
            continue

        if decision.action == PersonAction.map:
            if decision.local_person_id is None or decision.local_person_id not in known_local_ids:
                raise ImportPlanError("That import plan maps a person who doesn't exist locally.")
            local_id = decision.local_person_id
        else:
            local_id = decision.archive_person_id

        if local_id in claimed_local_ids:
            raise ImportPlanError(
                "That import plan would merge two family members into one person."
            )
        claimed_local_ids[local_id] = decision.archive_person_id
        id_map[decision.archive_person_id] = local_id
        if decision.restore_grant:
            restore_grants.add(decision.archive_person_id)

    return id_map, skipped, restore_grants
