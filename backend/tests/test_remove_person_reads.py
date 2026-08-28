"""Read paths that must exclude removed people and retired journals from listings and queries."""

import io
import json
import zipfile
from datetime import timedelta
from pathlib import Path

import sqlalchemy as sa
from factories import (
    login_as,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    make_reservoir_prompt,
    make_steward,
    steward_client,
)
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold.importer.people import PersonMatch, match_people
from evertold.importer.reader import Archive
from evertold.jobs.cadence import run_cadence_tick
from evertold.jobs.digest import run_digest_tick
from evertold.journals import service as journals_service
from evertold.models import (
    AudienceMember,
    Cadence,
    EmailJob,
    Journal,
    utcnow,
)
from evertold.people import service as people_service
from evertold.prompts import service as prompts_service

# --- people listing and help contact ---


def test_list_people_excludes_removed_by_default(db_session: Session) -> None:
    p1 = make_person(db_session, name="P1")
    p2 = make_person(db_session, name="P2")
    actor = make_steward(db_session, name="Actor")

    people_service.remove_person(db_session, person_id=p1.id, actor_person_id=actor.id)

    live = people_service.list_people(db_session)
    assert len(live) == 2
    live_ids = {p.id for p in live}
    assert p2.id in live_ids
    assert actor.id in live_ids

    all_people = people_service.list_people(db_session, include_removed=True)
    assert len(all_people) == 3
    # Check oldest-first order by created_at
    assert all_people[0].id == p1.id
    assert all_people[1].id == p2.id
    assert all_people[2].id == actor.id


def test_help_contact_skips_a_removed_steward(db_session: Session) -> None:
    old_steward = make_steward(db_session, name="Old")
    new_steward = make_steward(db_session, name="New")
    # Ensure new_steward was created after old_steward
    assert new_steward.created_at > old_steward.created_at
    actor = make_steward(db_session, name="Actor")

    people_service.remove_person(db_session, person_id=old_steward.id, actor_person_id=actor.id)

    name, phone = people_service.help_contact(db_session)
    assert name == new_steward.display_name


def test_help_contact_falls_back_with_no_live_steward(db_session: Session) -> None:
    steward = make_steward(db_session)
    steward.removed_at = utcnow()
    db_session.commit()

    name, phone = people_service.help_contact(db_session)
    assert name == people_service.NO_STEWARD_NAME
    assert phone is None


# --- audience members ---


def test_audience_member_ids_excludes_removed(db_session: Session) -> None:
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)
    live_member = make_person(db_session, name="Live")
    removed_member = make_person(db_session, name="Removed")
    audience = make_audience(db_session, journal, [live_member, removed_member])
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=removed_member.id, actor_person_id=actor.id)

    members = people_service.audience_member_ids(db_session, audience.id)
    assert len(members) == 1
    assert members[0] == live_member.id


def test_set_audience_members_preserves_a_removed_members_row(db_session: Session) -> None:
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)
    live_a = make_person(db_session, name="A")
    removed_b = make_person(db_session, name="B")
    make_grant(db_session, journal, live_a)
    make_grant(db_session, journal, removed_b)
    audience = make_audience(db_session, journal, [live_a, removed_b])
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=removed_b.id, actor_person_id=actor.id)

    # UI sends only the live member since it never sees the removed one
    people_service.set_audience_members(db_session, audience_id=audience.id, person_ids=[live_a.id])

    a_row = db_session.get(AudienceMember, {"audience_id": audience.id, "person_id": live_a.id})
    b_row = db_session.get(AudienceMember, {"audience_id": audience.id, "person_id": removed_b.id})
    assert a_row is not None
    assert b_row is not None


def test_set_audience_members_still_removes_a_live_member(db_session: Session) -> None:
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)
    live_a = make_person(db_session, name="A")
    live_c = make_person(db_session, name="C")
    make_grant(db_session, journal, live_a)
    make_grant(db_session, journal, live_c)
    audience = make_audience(db_session, journal, [live_a, live_c])

    people_service.set_audience_members(db_session, audience_id=audience.id, person_ids=[live_a.id])

    a_row = db_session.get(AudienceMember, {"audience_id": audience.id, "person_id": live_a.id})
    c_row = db_session.get(AudienceMember, {"audience_id": audience.id, "person_id": live_c.id})
    assert a_row is not None
    assert c_row is None


def test_restore_after_a_group_edit_gives_the_group_back(db_session: Session) -> None:
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)
    live_a = make_person(db_session, name="A")
    removed_b = make_person(db_session, name="B")
    make_grant(db_session, journal, live_a)
    make_grant(db_session, journal, removed_b)
    audience = make_audience(db_session, journal, [live_a, removed_b])
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=removed_b.id, actor_person_id=actor.id)
    # Simulate a save with just A
    people_service.set_audience_members(db_session, audience_id=audience.id, person_ids=[live_a.id])

    people_service.restore_person(db_session, person_id=removed_b.id)

    members = people_service.audience_member_ids(db_session, audience.id)
    assert removed_b.id in members


# --- journal listing ---


def test_list_journals_excludes_a_retired_journal(db_session: Session) -> None:
    journaler1 = make_person(db_session, name="J1")
    journaler2 = make_person(db_session, name="J2")
    journal1 = make_journal(db_session, journaler1)
    journal2 = make_journal(db_session, journaler2)
    viewer = make_person(db_session, name="V")
    make_grant(db_session, journal1, viewer)
    make_grant(db_session, journal2, viewer)
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=journaler1.id, actor_person_id=actor.id)

    journals = journals_service.list_journals(db_session, viewer.id)
    assert len(journals) == 1
    assert journals[0].id == journal2.id


def test_list_journals_still_returns_live_journals_for_the_writer(db_session: Session) -> None:
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)

    journals = journals_service.list_journals(db_session, journaler.id)
    assert len(journals) == 1
    assert journals[0].id == journal.id


def test_list_journal_readers_excludes_removed(db_session: Session) -> None:
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)
    live_reader = make_person(db_session, name="Live")
    removed_reader = make_person(db_session, name="Removed")
    make_grant(db_session, journal, live_reader)
    make_grant(db_session, journal, removed_reader)
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=removed_reader.id, actor_person_id=actor.id)

    readers = journals_service.list_journal_readers(db_session, journaler.id, journal.id)
    assert len(readers) == 1
    assert readers[0].id == live_reader.id


# --- cadence tick ---


def test_cadence_tick_skips_a_retired_journal(db_session: Session) -> None:
    # Retired journal (writer removed)
    journaler1 = make_person(db_session, name="J1")
    journal1 = make_journal(db_session, journaler1)
    journal1.cadence = Cadence.weekly
    db_session.commit()

    # Live journal
    journaler2 = make_person(db_session, name="J2")
    journal2 = make_journal(db_session, journaler2)
    journal2.cadence = Cadence.weekly
    db_session.commit()

    # Need a reservoir prompt to draw from
    make_reservoir_prompt(db_session)

    # Retire the first journal
    actor = make_steward(db_session)
    people_service.remove_person(db_session, person_id=journaler1.id, actor_person_id=actor.id)

    # Run tick far in the past so both would be "due"
    now = utcnow() + timedelta(days=1000)
    run_cadence_tick(db_session, now=now)

    # Only the live journal should have a current offered prompt
    offered1 = prompts_service.current_offered(db_session, journal1.id)
    offered2 = prompts_service.current_offered(db_session, journal2.id)
    assert offered1 is None
    assert offered2 is not None


# --- digest tick ---


def test_digest_tick_skips_a_removed_recipient(db_session: Session, mailbox) -> None:
    from evertold.models import Entry

    # Set up a journaler with entry, and a viewer with grant
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)
    removed_viewer = make_person(db_session, name="Removed")
    removed_viewer.email = "removed@example.com"
    removed_viewer.notify_digest = True
    db_session.commit()
    make_grant(db_session, journal, removed_viewer)
    make_audience(db_session, journal, [removed_viewer], default=True)

    # Create an entry within the digest window
    entry = make_entry(db_session, journal)
    now = utcnow() + timedelta(days=7)
    db_session.execute(
        sa.update(Entry).where(Entry.id == entry.id).values(updated_at=now - timedelta(hours=1))
    )
    db_session.commit()

    # Remove the viewer
    actor = make_steward(db_session)
    people_service.remove_person(db_session, person_id=removed_viewer.id, actor_person_id=actor.id)

    # Run digest
    run_digest_tick(db_session, now=now + timedelta(hours=1))

    # No digest job for the removed person
    digests = list(db_session.execute(select(EmailJob).where(EmailJob.kind == "digest")).scalars())
    for job in digests:
        assert job.person_id != removed_viewer.id


# --- people import matching ---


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


def test_match_people_skips_a_removed_local_person(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    removed_ruth = make_person(db_session, name="Ruth")
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=removed_ruth.id, actor_person_id=actor.id)

    archive = _archive(journal, people=[_person_record("archive-ruth", "Ruth")])
    candidates = match_people(db_session, archive)

    assert len(candidates) == 1
    assert candidates[0].match == PersonMatch.none


# --- export and entry read ---


def test_export_still_works_on_a_retired_journal(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db, name="J")
    journal = make_journal(app_db, journaler)
    entries = [make_entry(app_db, journal) for _ in range(2)]
    app_db.commit()

    second_steward = make_steward(app_db, name="Second")
    people_service.remove_person(app_db, person_id=journaler.id, actor_person_id=second_steward.id)

    login_as(client, app_db, second_steward)
    response = client.get(f"/api/journals/{journal.id}/export")

    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        exported_entries = json.loads(zf.read("data/entries.json"))
        exported_ids = {e["id"] for e in exported_entries}
        assert exported_ids == {e.id for e in entries}


def test_audience_membership_survives_remove_restore_remove_then_edit(
    db_session: Session,
) -> None:
    """Handoff risk #1: a removed member's row must survive every step of remove, restore,
    remove-again, then a group edit — not just a single remove/restore cycle."""
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)
    live_a = make_person(db_session, name="A")
    cycling_b = make_person(db_session, name="B")
    make_grant(db_session, journal, live_a)
    make_grant(db_session, journal, cycling_b)
    audience = make_audience(db_session, journal, [live_a, cycling_b])
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=cycling_b.id, actor_person_id=actor.id)
    people_service.restore_person(db_session, person_id=cycling_b.id)
    people_service.remove_person(db_session, person_id=cycling_b.id, actor_person_id=actor.id)

    # The UI only ever sends A: B is removed again by this point, so `audience_member_ids`
    # never showed B to the Steward building this payload.
    people_service.set_audience_members(db_session, audience_id=audience.id, person_ids=[live_a.id])

    row = db_session.get(AudienceMember, {"audience_id": audience.id, "person_id": cycling_b.id})
    assert row is not None

    people_service.restore_person(db_session, person_id=cycling_b.id)
    members = people_service.audience_member_ids(db_session, audience.id)
    assert cycling_b.id in members


def test_set_audience_members_can_add_a_removed_person_via_direct_id(
    db_session: Session,
) -> None:
    """`set_audience_members`'s docstring says removed people are "outside this call
    entirely" — true for the UI's normal flow, since `audience_member_ids` hides them from
    the payload the Steward's screen builds. It is not enforced by the function itself:
    `_require_grants_on` only checks that a `Grant` row exists, and removal never touches
    grants, so a caller naming a removed person's id directly (a hand-crafted API request)
    still succeeds in adding them. Documented here as current behavior, not asserted as
    correct or incorrect — flagged for the Steward-facing review, not fixed in this pass.
    """
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)
    removed_c = make_person(db_session, name="C")
    make_grant(db_session, journal, removed_c)
    audience = make_audience(db_session, journal, [])
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=removed_c.id, actor_person_id=actor.id)

    people_service.set_audience_members(
        db_session, audience_id=audience.id, person_ids=[removed_c.id]
    )

    row = db_session.get(AudienceMember, {"audience_id": audience.id, "person_id": removed_c.id})
    assert row is not None


def test_list_journals_returns_only_the_live_one_for_a_writer_who_also_reads(
    db_session: Session,
) -> None:
    """Handoff risk #2: a person who writes a (soon-to-be-retired) journal and separately
    reads a live one via grant — the writer branch and the grant branch of `list_journals`'s
    `or_` must both respect the same retirement filter."""
    person = make_person(db_session, name="P")
    own_journal = make_journal(db_session, person, title="Own")
    other_journaler = make_person(db_session, name="Other")
    other_journal = make_journal(db_session, other_journaler, title="Other")
    make_grant(db_session, other_journal, person)
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=person.id, actor_person_id=actor.id)

    journals = journals_service.list_journals(db_session, person.id)
    assert [j.id for j in journals] == [other_journal.id]
    assert own_journal.retired_at is not None


def test_cadence_tick_skips_manually_off_journal_that_is_not_retired(
    db_session: Session,
) -> None:
    """Handoff risk #3: `Journal.retired_at.is_(None)` is independent of
    `Journal.cadence != Cadence.off` — a journal a Steward turned off by hand (unrelated to
    removal) must still be excluded by the pre-existing cadence clause, and must not have
    been retired as a side effect of the new clause's presence."""
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)
    journal.cadence = Cadence.off
    db_session.commit()
    make_reservoir_prompt(db_session)

    now = utcnow() + timedelta(days=1000)
    run_cadence_tick(db_session, now=now)

    offered = prompts_service.current_offered(db_session, journal.id)
    assert offered is None
    db_session.refresh(journal)
    assert journal.retired_at is None


def test_digest_tick_skips_a_removed_person_with_no_grants_at_all(
    db_session: Session, mailbox
) -> None:
    """Handoff risk #4: a removed person with zero `Grant` rows must not crash or slip
    through the `.where()` / grant-exists clause interaction — just be excluded cleanly."""
    removed_person = make_person(db_session, name="Removed")
    removed_person.email = "removed@example.com"
    removed_person.notify_digest = True
    db_session.commit()
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=removed_person.id, actor_person_id=actor.id)

    now = utcnow() + timedelta(days=7)
    queued = run_digest_tick(db_session, now=now + timedelta(hours=1))

    assert queued == 0
    digests = list(db_session.execute(select(EmailJob).where(EmailJob.kind == "digest")).scalars())
    assert all(job.person_id != removed_person.id for job in digests)


def test_match_people_skips_a_removed_local_person_matched_by_id(db_session: Session) -> None:
    """Handoff risk #5: the plan's Tests table only names the by-name case. A removed local
    person whose *id* exactly matches an archive person's id (not just their name) must also
    be excluded from `local_by_id`, so the match falls through to none rather than by_id."""
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    removed_person = make_person(db_session, name="Archive Twin")
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=removed_person.id, actor_person_id=actor.id)

    # Different display name too, so a name-based match can't accidentally cover for the
    # id-based one being tested here.
    archive = _archive(
        journal, people=[_person_record(removed_person.id, "Totally Different Name")]
    )
    candidates = match_people(db_session, archive)

    assert len(candidates) == 1
    assert candidates[0].match == PersonMatch.none
    assert candidates[0].local_person_id is None


def test_list_journal_readers_empty_when_all_readers_removed(db_session: Session) -> None:
    """Handoff risk #6: every viewer grant on the journal belongs to a removed person —
    confirm an empty list, not an error."""
    journaler = make_person(db_session, name="J")
    journal = make_journal(db_session, journaler)
    reader_a = make_person(db_session, name="A")
    reader_b = make_person(db_session, name="B")
    make_grant(db_session, journal, reader_a)
    make_grant(db_session, journal, reader_b)
    actor = make_steward(db_session)

    people_service.remove_person(db_session, person_id=reader_a.id, actor_person_id=actor.id)
    people_service.remove_person(db_session, person_id=reader_b.id, actor_person_id=actor.id)

    readers = journals_service.list_journal_readers(db_session, journaler.id, journal.id)
    assert readers == []


def test_retired_journal_entry_still_reads_for_a_viewer(
    client: TestClient, app_db: Session
) -> None:
    journaler = make_person(app_db, name="J")
    journal = make_journal(app_db, journaler)
    entry = make_entry(app_db, journal)
    viewer = make_person(app_db, name="V")
    make_grant(app_db, journal, viewer)
    # `make_entry`'s default visibility is `standing`, which is only visible to someone in
    # the journal's default audience (`visible_entry_filter`) — a grant alone is not enough.
    make_audience(app_db, journal, [viewer], default=True)
    app_db.commit()

    actor = make_steward(app_db)
    people_service.remove_person(app_db, person_id=journaler.id, actor_person_id=actor.id)

    login_as(client, app_db, viewer)
    response = client.get(f"/api/entries/{entry.id}")

    assert response.status_code == 200

    # Viewer with a grant can still read the entry even from a retired journal
    login_as(client, app_db, viewer)
    response = client.get(f"/api/entries/{entry.id}")

    # Retirement is a listing state, not an access gate
    assert response.status_code == 200
