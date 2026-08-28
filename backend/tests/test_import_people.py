"""Matching an archive's people against local people, and resolving a Steward's decisions."""

from pathlib import Path

import pytest
from factories import make_grant, make_journal, make_person
from sqlalchemy.orm import Session

from evertold.importer.people import (
    ImportPlanError,
    PersonAction,
    PersonCandidate,
    PersonDecision,
    PersonMatch,
    default_decisions,
    match_people,
    resolve_id_map,
)
from evertold.importer.reader import Archive
from evertold.models import GrantRole, Journal


def _person_record(
    person_id: str, name: str, *, created_at: str = "2024-01-01T00:00:00+00:00"
) -> dict:
    return {
        "id": person_id,
        "display_name": name,
        "is_steward": False,
        "email": None,
        "email_verified_at": None,
        "phone": None,
        "created_at": created_at,
    }


def _archive(
    journal: Journal, people: list[dict] | None = None, grants: list[dict] | None = None
) -> Archive:
    return Archive(
        manifest={"instance_id": "other-instance", "journal": {"id": journal.id}},
        journal_md="",
        journal={
            "id": journal.id,
            "journaler_person_id": journal.journaler_person_id,
            "title": journal.title,
            "default_audience_id": None,
            "cadence": "off",
            "cadence_n": None,
            "timezone": "UTC",
            "created_at": "2024-01-01T00:00:00+00:00",
        },
        people=people if people is not None else [],
        grants=grants if grants is not None else [],
        audiences=[],
        audience_members=[],
        life_facts=[],
        entries=[],
        prompts=[],
        entry_shares=[],
        reactions=[],
        source=Path("unused-test-archive.zip"),
    )


def test_match_by_id(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    local = make_person(db_session, name="Ruth")
    archive = _archive(journal, people=[_person_record(local.id, "Ruth")])

    candidates = match_people(db_session, archive)

    assert len(candidates) == 1
    assert candidates[0].match == PersonMatch.by_id
    assert candidates[0].local_person_id == local.id
    assert candidates[0].suggested_action == PersonAction.map


def test_match_by_name(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    local = make_person(db_session, name="Ruth")
    archive = _archive(journal, people=[_person_record("archive-person-1", "Ruth")])

    candidates = match_people(db_session, archive)

    assert candidates[0].match == PersonMatch.by_name
    assert candidates[0].local_person_id == local.id
    assert candidates[0].suggested_action == PersonAction.map


def test_match_by_name_is_case_and_space_insensitive(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    local = make_person(db_session, name="Ruth")
    archive = _archive(journal, people=[_person_record("archive-person-1", "  ruth ")])

    candidates = match_people(db_session, archive)

    assert candidates[0].match == PersonMatch.by_name
    assert candidates[0].local_person_id == local.id


def test_match_ambiguous(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    make_person(db_session, name="Ruth")
    make_person(db_session, name="Ruth")
    archive = _archive(journal, people=[_person_record("archive-person-1", "Ruth")])

    candidates = match_people(db_session, archive)

    assert candidates[0].match == PersonMatch.ambiguous
    assert candidates[0].local_person_id is None
    assert candidates[0].suggested_action == PersonAction.create


def test_match_none(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    archive = _archive(journal, people=[_person_record("archive-person-1", "Nobody Local")])

    candidates = match_people(db_session, archive)

    assert candidates[0].match == PersonMatch.none
    assert candidates[0].local_person_id is None
    assert candidates[0].suggested_action == PersonAction.create


def test_journaler_is_flagged(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    archive = _archive(
        journal,
        people=[
            _person_record(journal.journaler_person_id, "The Journaler"),
            _person_record("archive-person-other", "Somebody Else"),
        ],
    )

    candidates = match_people(db_session, archive)

    journaler_id = journal.journaler_person_id
    journaler_candidates = [c for c in candidates if c.archive_person_id == journaler_id]
    other_candidates = [c for c in candidates if c.archive_person_id != journaler_id]
    assert journaler_candidates[0].is_journaler is True
    assert all(c.is_journaler is False for c in other_candidates)


def test_default_decisions_withhold_grants(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    local = make_person(db_session, name="Ruth")
    archive = _archive(
        journal,
        people=[_person_record("archive-person-1", "Ruth")],
        grants=[{"journal_id": journal.id, "person_id": "archive-person-1", "role": "viewer"}],
    )
    candidates = match_people(db_session, archive)
    assert candidates[0].match == PersonMatch.by_name
    assert candidates[0].has_grant_in_archive is True

    decisions = default_decisions(candidates)

    decision = next(d for d in decisions if d.archive_person_id == "archive-person-1")
    assert decision.restore_grant is False
    assert local.id == candidates[0].local_person_id


def test_default_decisions_keep_an_existing_grant(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    local = make_person(db_session, name="Ruth")
    make_grant(db_session, journal, local, role=GrantRole.viewer)
    archive = _archive(
        journal,
        people=[_person_record(local.id, "Ruth")],
        grants=[{"journal_id": journal.id, "person_id": local.id, "role": "viewer"}],
    )
    candidates = match_people(db_session, archive)
    assert candidates[0].match == PersonMatch.by_id
    assert candidates[0].already_has_local_grant is True

    decisions = default_decisions(candidates)

    decision = next(d for d in decisions if d.archive_person_id == local.id)
    assert decision.restore_grant is True


def test_resolve_id_map_rejects_skipping_the_journaler(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    archive = _archive(
        journal, people=[_person_record(journal.journaler_person_id, "The Journaler")]
    )
    candidates = match_people(db_session, archive)
    decisions = [
        PersonDecision(archive_person_id=journal.journaler_person_id, action=PersonAction.skip)
    ]

    with pytest.raises(ImportPlanError):
        resolve_id_map(candidates, decisions)


def test_resolve_id_map_rejects_a_double_map(db_session: Session) -> None:
    local = make_person(db_session, name="Shared Target")
    candidates = [
        PersonCandidate(
            archive_person_id="archive-person-1",
            display_name="Shared Target",
            match=PersonMatch.by_name,
            local_person_id=local.id,
            is_journaler=False,
            has_grant_in_archive=False,
            suggested_action=PersonAction.map,
        ),
        PersonCandidate(
            archive_person_id="archive-person-2",
            display_name="Shared Target",
            match=PersonMatch.by_name,
            local_person_id=local.id,
            is_journaler=False,
            has_grant_in_archive=False,
            suggested_action=PersonAction.map,
        ),
    ]
    decisions = [
        PersonDecision(
            archive_person_id="archive-person-1", action=PersonAction.map, local_person_id=local.id
        ),
        PersonDecision(
            archive_person_id="archive-person-2", action=PersonAction.map, local_person_id=local.id
        ),
    ]

    with pytest.raises(ImportPlanError):
        resolve_id_map(candidates, decisions)


def test_match_people_empty_archive_returns_no_candidates(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    archive = _archive(journal, people=[])

    candidates = match_people(db_session, archive)

    assert candidates == []


def test_match_people_archive_with_only_the_journaler(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    archive = _archive(
        journal, people=[_person_record(journal.journaler_person_id, "The Journaler")]
    )

    candidates = match_people(db_session, archive)

    assert len(candidates) == 1
    assert candidates[0].is_journaler is True

    decisions = default_decisions(candidates)
    id_map, skipped, restore_grants = resolve_id_map(candidates, decisions)

    assert skipped == set()
    assert candidates[0].archive_person_id in id_map


def test_match_people_grant_for_person_absent_from_archive_people_is_ignored(
    db_session: Session,
) -> None:
    """A grant naming a person id that never appears in `archive.people` is dangling data —
    `match_people` only iterates `archive.people`, so it is silently never surfaced rather
    than crashing on a lookup that has nobody to attach to."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    local = make_person(db_session, name="Ruth")
    archive = _archive(
        journal,
        people=[_person_record(local.id, "Ruth")],
        grants=[{"journal_id": journal.id, "person_id": "ghost-archive-person", "role": "viewer"}],
    )

    candidates = match_people(db_session, archive)

    assert len(candidates) == 1
    assert candidates[0].archive_person_id == local.id
    assert candidates[0].has_grant_in_archive is False


def test_match_people_grants_scoped_to_a_journal_with_no_local_counterpart(
    db_session: Session,
) -> None:
    """A fresh cross-instance import names a `journal_id` that has no local row at all yet.
    The local grant lookup filters `Grant.journal_id == archive.journal_id` directly — for a
    journal id that matches nothing locally that must come back empty, not crash, and must
    never let an unrelated local grant (on a *different* journal) count as "already granted"."""
    journaler = make_person(db_session)
    real_journal = make_journal(db_session, journaler)
    local = make_person(db_session, name="Ruth")
    make_grant(db_session, real_journal, local, role=GrantRole.viewer)

    ghost_journal = Journal(id="ghost-journal-id", journaler_person_id=journaler.id, title="Ghost")
    archive = _archive(
        ghost_journal,
        people=[_person_record(local.id, "Ruth")],
        grants=[{"journal_id": "ghost-journal-id", "person_id": local.id, "role": "viewer"}],
    )

    candidates = match_people(db_session, archive)

    assert candidates[0].match == PersonMatch.by_id
    assert candidates[0].has_grant_in_archive is True
    assert candidates[0].already_has_local_grant is False


def test_default_decisions_with_no_candidates_returns_no_decisions() -> None:
    assert default_decisions([]) == []


def test_resolve_id_map_accepts_empty_string_local_person_id(db_session: Session) -> None:
    """`local_person_id=""` is not `None`, so it clears the map-target check like any real id
    would — this instance never actually produces an empty-string person id, but
    `resolve_id_map` itself has no guard against one leaking in through a hand-built plan."""
    candidates = [
        PersonCandidate(
            archive_person_id="archive-person-1",
            display_name="Nobody",
            match=PersonMatch.none,
            local_person_id="",
            is_journaler=False,
            has_grant_in_archive=False,
            suggested_action=PersonAction.map,
        ),
    ]
    decisions = [
        PersonDecision(
            archive_person_id="archive-person-1", action=PersonAction.map, local_person_id=""
        ),
    ]

    id_map, skipped, restore_grants = resolve_id_map(candidates, decisions)

    assert id_map == {"archive-person-1": ""}
    assert skipped == set()
    assert restore_grants == set()


def test_resolve_id_map_rejects_a_map_colliding_with_a_creates_default_local_id(
    db_session: Session,
) -> None:
    """A `create` decision's local id defaults to its own `archive_person_id` (see
    `resolve_id_map`'s `else: local_id = decision.archive_person_id` branch). If some *other*
    decision explicitly `map`s onto a local id that happens to equal that archive person's own
    id, the two decisions land on the same local id — this must be caught exactly like a
    double-map would be, even though only one of the two decisions is a `map`."""
    collision_id = "person-that-is-both-a-map-target-and-a-create-id"
    candidates = [
        PersonCandidate(
            archive_person_id="archive-person-mapped",
            display_name="Mapped Person",
            match=PersonMatch.by_name,
            local_person_id=collision_id,
            is_journaler=False,
            has_grant_in_archive=False,
            suggested_action=PersonAction.map,
        ),
        PersonCandidate(
            archive_person_id=collision_id,
            display_name="Unrelated New Person",
            match=PersonMatch.none,
            local_person_id=None,
            is_journaler=False,
            has_grant_in_archive=False,
            suggested_action=PersonAction.create,
        ),
    ]
    decisions = [
        PersonDecision(
            archive_person_id="archive-person-mapped",
            action=PersonAction.map,
            local_person_id=collision_id,
        ),
        PersonDecision(archive_person_id=collision_id, action=PersonAction.create),
    ]

    with pytest.raises(ImportPlanError, match="merge two family members"):
        resolve_id_map(candidates, decisions)


def test_resolve_id_map_rejects_an_unknown_local_person(db_session: Session) -> None:
    candidates = [
        PersonCandidate(
            archive_person_id="archive-person-1",
            display_name="Nobody Local",
            match=PersonMatch.none,
            local_person_id=None,
            is_journaler=False,
            has_grant_in_archive=False,
            suggested_action=PersonAction.create,
        ),
    ]
    decisions = [
        PersonDecision(
            archive_person_id="archive-person-1",
            action=PersonAction.map,
            local_person_id="not-a-real-person",
        ),
    ]

    with pytest.raises(ImportPlanError):
        resolve_id_map(candidates, decisions)
