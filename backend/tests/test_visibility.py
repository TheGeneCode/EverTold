"""The visibility truth table.

This is the product's security boundary: search, feeds, export, and notifications all
filter through `visible_entry_filter`. A wrong-but-green test here leaks a family's
private memories, so every cell is spelled out explicitly rather than computed from the
same logic the implementation uses.
"""

from dataclasses import dataclass

import pytest
import sqlalchemy as sa
from factories import (
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    share_entry,
)
from sqlalchemy.orm import Session

from evertold.journals.visibility import visible_entry_filter
from evertold.models import (
    AudienceMember,
    Entry,
    EntryStatus,
    GrantRole,
    Journal,
    Person,
    Visibility,
)


@dataclass
class World:
    people: dict[str, Person]
    entries: dict[str, Entry]


@pytest.fixture
def world(db_session: Session) -> World:
    """One journal, every interesting relationship to it, and one entry per rule."""
    journaler = make_person(db_session, name="journaler")
    steward_grantee = make_person(db_session, name="steward_grantee", steward=True)
    default_member = make_person(db_session, name="default_member")
    custom_member = make_person(db_session, name="custom_member")
    direct_person = make_person(db_session, name="direct_person")
    grantee_only = make_person(db_session, name="grantee_only")
    outsider = make_person(db_session, name="outsider")
    stranger = make_person(db_session, name="stranger")

    journal = make_journal(db_session, journaler)

    # `outsider` is in the default audience but has NO grant — membership alone must not leak.
    make_audience(db_session, journal, [default_member, outsider], name="family", default=True)
    close = make_audience(db_session, journal, [custom_member], name="close")

    for person in (steward_grantee, default_member, custom_member, direct_person, grantee_only):
        role = GrantRole.steward if person is steward_grantee else GrantRole.viewer
        make_grant(db_session, journal, person, role=role)

    standing_pub = make_entry(db_session, journal, visibility=Visibility.standing)
    private_pub = make_entry(db_session, journal, visibility=Visibility.private)
    custom_pub = make_entry(db_session, journal, visibility=Visibility.custom)
    share_entry(db_session, custom_pub, audience=close)
    share_entry(db_session, custom_pub, person=direct_person)
    standing_draft = make_entry(db_session, journal, status=EntryStatus.draft)
    custom_pub_empty = make_entry(db_session, journal, visibility=Visibility.custom)

    return World(
        people={
            "journaler": journaler,
            "steward_grantee": steward_grantee,
            "default_member": default_member,
            "custom_member": custom_member,
            "direct_person": direct_person,
            "grantee_only": grantee_only,
            "outsider": outsider,
            "stranger": stranger,
        },
        entries={
            "standing_pub": standing_pub,
            "private_pub": private_pub,
            "custom_pub": custom_pub,
            "standing_draft": standing_draft,
            "custom_pub_empty": custom_pub_empty,
        },
    )


def can_see(session: Session, person: Person, entry: Entry) -> bool:
    found = session.execute(
        sa.select(Entry.id).where(Entry.id == entry.id, visible_entry_filter(person.id))
    ).scalar_one_or_none()
    return found is not None


# Transcribed from the plan's truth table. Columns, in order:
#   standing_pub, private_pub, custom_pub, standing_draft, custom_pub_empty
_ENTRY_ORDER = [
    "standing_pub",
    "private_pub",
    "custom_pub",
    "standing_draft",
    "custom_pub_empty",
]
_TRUTH_TABLE: dict[str, list[bool]] = {
    "journaler": [True, True, True, True, True],
    # A Steward gets no read privileges at all: not private, not drafts, and not
    # standing entries unless they are in the default audience like anyone else.
    "steward_grantee": [False, False, False, False, False],
    "default_member": [True, False, False, False, False],
    "custom_member": [False, False, True, False, False],
    "direct_person": [False, False, True, False, False],
    "grantee_only": [False, False, False, False, False],
    # Audience membership without a grant leaks nothing.
    "outsider": [False, False, False, False, False],
    "stranger": [False, False, False, False, False],
}

_CELLS = [
    (person_key, entry_key, expected)
    for person_key, row in _TRUTH_TABLE.items()
    for entry_key, expected in zip(_ENTRY_ORDER, row, strict=True)
]


@pytest.mark.parametrize(("person_key", "entry_key", "expected"), _CELLS)
def test_visibility_truth_table(
    db_session: Session, world: World, person_key: str, entry_key: str, expected: bool
) -> None:
    person = world.people[person_key]
    entry = world.entries[entry_key]

    assert can_see(db_session, person, entry) is expected


def test_steward_in_default_audience_sees_standing_but_never_private(
    db_session: Session, world: World
) -> None:
    """Adding a Steward to the default audience grants exactly what any member gets."""
    steward = world.people["steward_grantee"]
    journal = db_session.get(Journal, world.entries["standing_pub"].journal_id)
    assert journal is not None

    db_session.add(AudienceMember(audience_id=journal.default_audience_id, person_id=steward.id))
    db_session.commit()

    assert can_see(db_session, steward, world.entries["standing_pub"]) is True
    assert can_see(db_session, steward, world.entries["private_pub"]) is False
    assert can_see(db_session, steward, world.entries["standing_draft"]) is False


def test_null_default_audience_hides_standing_from_everyone_but_journaler(
    db_session: Session,
) -> None:
    """With no default audience the standing rule matches nobody — it must not fall open."""
    journaler = make_person(db_session, name="j2")
    grantee = make_person(db_session, name="g2")
    journal = make_journal(db_session, journaler, title="No default audience")
    make_grant(db_session, journal, grantee)
    entry = make_entry(db_session, journal, visibility=Visibility.standing)

    assert journal.default_audience_id is None
    assert can_see(db_session, journaler, entry) is True
    assert can_see(db_session, grantee, entry) is False


def test_default_audience_pointing_at_foreign_journals_audience_does_not_leak(
    db_session: Session,
) -> None:
    """Regression test for a cross-journal leak QA found.

    `Journal.default_audience_id` is deliberately not a FK (the journal<->audience cycle),
    so it can name a REAL audience belonging to a DIFFERENT journal. The predicate
    originally joined `AudienceMember.audience_id == Journal.default_audience_id` without
    touching the `Audience` table, which let that foreign audience's members read this
    journal's standing entries. `in_default_audience` now joins `Audience` and requires
    `Audience.journal_id == Journal.id`.
    """
    journaler_a = make_person(db_session, name="journaler_a")
    journaler_b = make_person(db_session, name="journaler_b")
    leaker = make_person(db_session, name="leaker")
    journal_a = make_journal(db_session, journaler_a, title="A")
    journal_b = make_journal(db_session, journaler_b, title="B")
    # audience_b genuinely belongs to journal_b, not journal_a.
    audience_b = make_audience(db_session, journal_b, [leaker], name="b-family")
    journal_a.default_audience_id = audience_b.id
    db_session.commit()
    make_grant(db_session, journal_a, leaker)
    entry_a = make_entry(db_session, journal_a, visibility=Visibility.standing)

    assert can_see(db_session, leaker, entry_a) is False
    assert can_see(db_session, journaler_a, entry_a) is True


def test_entry_share_audience_from_foreign_journal_does_not_leak(
    db_session: Session,
) -> None:
    """Same cross-journal leak reached through an explicit per-entry share.

    `EntryShare.audience_id` IS a real FK to `audience.id`, but nothing requires that
    audience to belong to the shared entry's journal. `shared_via_audience` now joins
    `Audience` and requires `Audience.journal_id == Entry.journal_id`.
    """
    journaler_a = make_person(db_session, name="journaler_a")
    journaler_b = make_person(db_session, name="journaler_b")
    leaker = make_person(db_session, name="leaker")
    journal_a = make_journal(db_session, journaler_a, title="A")
    journal_b = make_journal(db_session, journaler_b, title="B")
    audience_b = make_audience(db_session, journal_b, [leaker], name="b-family")
    make_grant(db_session, journal_a, leaker)
    entry_a = make_entry(db_session, journal_a, visibility=Visibility.custom)
    share_entry(db_session, entry_a, audience=audience_b)

    assert can_see(db_session, leaker, entry_a) is False
    assert can_see(db_session, journaler_a, entry_a) is True


def test_default_audience_pointing_at_nonexistent_audience_stays_closed(
    db_session: Session,
) -> None:
    """An orphaned default_audience_id (no `Audience` row with that id exists at all)
    must not fail open. `AudienceMember.audience_id` IS a real FK to `audience.id`, so no
    membership row can ever reference a nonexistent audience — the join structurally
    matches zero rows, keeping standing entries journaler-only.
    """
    journaler = make_person(db_session, name="journaler")
    grantee = make_person(db_session, name="grantee")
    journal = make_journal(db_session, journaler, title="Orphan default audience")
    journal.default_audience_id = "does-not-exist"
    db_session.commit()
    make_grant(db_session, journal, grantee)
    entry = make_entry(db_session, journal, visibility=Visibility.standing)

    assert can_see(db_session, journaler, entry) is True
    assert can_see(db_session, grantee, entry) is False


def test_draft_custom_entry_with_shares_stays_author_only(db_session: Session) -> None:
    """Drafts are author-only regardless of shares — `Entry.status == published` gates
    `viewer_can_see` entirely, before visibility/audience/share logic is even consulted.
    Not covered by the 5-entry `world` fixture, whose only draft entry is `standing`.
    """
    journaler = make_person(db_session, name="journaler")
    direct_person = make_person(db_session, name="direct_person")
    audience_member = make_person(db_session, name="audience_member")
    journal = make_journal(db_session, journaler)
    audience = make_audience(db_session, journal, [audience_member])
    for person in (direct_person, audience_member):
        make_grant(db_session, journal, person)
    draft = make_entry(db_session, journal, status=EntryStatus.draft, visibility=Visibility.custom)
    share_entry(db_session, draft, person=direct_person)
    share_entry(db_session, draft, audience=audience)

    assert can_see(db_session, journaler, draft) is True
    assert can_see(db_session, direct_person, draft) is False
    assert can_see(db_session, audience_member, draft) is False


def test_entry_reassigned_to_different_journal_reevaluates_live(db_session: Session) -> None:
    """`Entry.journal_id` is a plain mutable FK column, not fixed at creation — visibility
    must track the entry's CURRENT journal live, with no stale caching of the old
    journaler's access or the old journal's grants/audiences.
    """
    journaler_a = make_person(db_session, name="journaler_a")
    journaler_b = make_person(db_session, name="journaler_b")
    grantee_b = make_person(db_session, name="grantee_b")
    journal_a = make_journal(db_session, journaler_a, title="A")
    journal_b = make_journal(db_session, journaler_b, title="B")
    make_audience(db_session, journal_b, [grantee_b], default=True)
    make_grant(db_session, journal_b, grantee_b)
    entry = make_entry(db_session, journal_a, visibility=Visibility.standing)

    assert can_see(db_session, journaler_a, entry) is True
    assert can_see(db_session, journaler_b, entry) is False
    assert can_see(db_session, grantee_b, entry) is False

    entry.journal_id = journal_b.id
    db_session.commit()

    assert can_see(db_session, journaler_a, entry) is False
    assert can_see(db_session, journaler_b, entry) is True
    assert can_see(db_session, grantee_b, entry) is True


def test_visibility_filter_composability_matches_truth_table_in_list_query(
    db_session: Session, world: World
) -> None:
    """The truth table above is verified per-entry with an `Entry.id ==` predicate
    alongside the filter; this confirms the same filter produces an identical result set
    in a genuine multi-row, no-per-entry-predicate `SELECT` — the shape every real read
    path (list, search, sync, export) actually uses. A wrong correlated subquery could
    look correct cell-by-cell and still leak or hide rows once entries are selected in
    bulk.
    """
    for person_key, expected_row in _TRUTH_TABLE.items():
        person = world.people[person_key]
        expected_ids = {
            world.entries[entry_key].id
            for entry_key, expected in zip(_ENTRY_ORDER, expected_row, strict=True)
            if expected
        }

        visible_ids = set(
            db_session.execute(sa.select(Entry.id).where(visible_entry_filter(person.id))).scalars()
        )

        assert visible_ids == expected_ids, f"mismatch for {person_key}"


def test_visibility_filter_scopes_to_its_own_journal(db_session: Session) -> None:
    """A grant on one journal must not reveal another journaler's entries."""
    journaler_a = make_person(db_session, name="a")
    journaler_b = make_person(db_session, name="b")
    journal_a = make_journal(db_session, journaler_a, title="A")
    journal_b = make_journal(db_session, journaler_b, title="B")
    make_audience(db_session, journal_a, [journaler_b], name="fam", default=True)
    make_grant(db_session, journal_a, journaler_b)
    entry_b = make_entry(db_session, journal_b)

    assert can_see(db_session, journaler_b, entry_b) is True
    assert can_see(db_session, journaler_a, entry_b) is False
