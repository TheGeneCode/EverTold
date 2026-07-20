"""Random grant/audience/share graphs must never leak — and never over-hide.

The oracle below is a second, independent implementation of ARCHITECTURE.md §Visibility
resolution, written from the prose rather than from `visibility.py`. If both were derived
from the same code they could agree while both being wrong, which is the failure mode this
test exists to rule out.

Seeded `random.Random` rather than Hypothesis: deterministic, reproducible from the seed
printed in the failure message, and no new dependency.
"""

import random
from dataclasses import dataclass, field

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
from evertold.models import Entry, EntryStatus, GrantRole, Person, Visibility
from evertold.sync.revision import soft_delete


@dataclass
class World:
    """The generated graph, mirrored in plain Python so the oracle never touches SQL."""

    people: list[Person] = field(default_factory=list)
    entries: list[Entry] = field(default_factory=list)
    # journal_id -> journaler person id
    journaler_of: dict[str, str] = field(default_factory=dict)
    # journal_id -> default audience id (or None)
    default_audience_of: dict[str, str | None] = field(default_factory=dict)
    # audience_id -> set of member person ids
    audience_members: dict[str, set[str]] = field(default_factory=dict)
    # journal_id -> set of granted person ids
    grants: dict[str, set[str]] = field(default_factory=dict)
    # entry_id -> set of audience ids it is shared with
    shared_audiences: dict[str, set[str]] = field(default_factory=dict)
    # entry_id -> set of person ids it is shared with directly
    shared_people: dict[str, set[str]] = field(default_factory=dict)


def build_random_world(session: Session, rng: random.Random) -> World:
    world = World()

    world.people = [
        make_person(session, name=f"p{i}", steward=rng.random() < 0.25)
        for i in range(rng.randint(4, 8))
    ]

    for j in range(rng.randint(1, 3)):
        journaler = rng.choice(world.people)
        journal = make_journal(session, journaler, title=f"J{j}")
        world.journaler_of[journal.id] = journaler.id

        audiences = []
        for a in range(rng.randint(0, 3)):
            # Members are drawn from ALL people, including ungranted ones on purpose:
            # audience membership without a grant must never confer visibility.
            members = [p for p in world.people if rng.random() < 0.5]
            audience = make_audience(session, journal, members, name=f"a{j}{a}")
            world.audience_members[audience.id] = {p.id for p in members}
            audiences.append(audience)

        if audiences and rng.random() < 0.7:
            default = rng.choice(audiences)
            journal.default_audience_id = default.id
            session.commit()
            world.default_audience_of[journal.id] = default.id
        else:
            world.default_audience_of[journal.id] = None

        granted: set[str] = set()
        for person in world.people:
            if person.id != journaler.id and rng.random() < 0.6:
                make_grant(
                    session,
                    journal,
                    person,
                    role=rng.choice([GrantRole.viewer, GrantRole.steward]),
                )
                granted.add(person.id)
        world.grants[journal.id] = granted

        for _ in range(rng.randint(3, 8)):
            status = rng.choice([EntryStatus.draft, EntryStatus.published])
            visibility = rng.choice([Visibility.standing, Visibility.private, Visibility.custom])
            entry = make_entry(session, journal, status=status, visibility=visibility)
            world.shared_audiences[entry.id] = set()
            world.shared_people[entry.id] = set()

            if visibility is Visibility.custom:
                # Shares are written straight through the factory, bypassing the service's
                # validation: the predicate has to be safe against odd data, not merely
                # against data the happy path produces.
                for audience in rng.sample(audiences, min(len(audiences), rng.randint(0, 3))):
                    share_entry(session, entry, audience=audience)
                    world.shared_audiences[entry.id].add(audience.id)
                for person in rng.sample(world.people, rng.randint(0, 2)):
                    share_entry(session, entry, person=person)
                    world.shared_people[entry.id].add(person.id)

            if rng.random() < 0.2:
                soft_delete(entry)
                session.commit()

            world.entries.append(entry)

    return world


def oracle_visible(world: World, person_id: str, entry: Entry) -> bool:
    """Recompute visibility from ARCHITECTURE.md §Visibility resolution, in plain Python.

    "A published entry is visible to person P iff P has a journal grant AND:
     standing -> P in default audience; private -> P is the Journaler; custom -> P in any
     entry_share row." Plus: the Journaler sees everything of their own, and trashed
     entries are hidden from everyone but the Journaler.
    """
    journal_id = entry.journal_id
    if world.journaler_of[journal_id] == person_id:
        return True

    if entry.deleted_at is not None:
        return False
    if person_id not in world.grants[journal_id]:
        return False
    if entry.status is not EntryStatus.published:
        return False

    if entry.visibility is Visibility.private:
        return False

    if entry.visibility is Visibility.standing:
        default_audience_id = world.default_audience_of[journal_id]
        if default_audience_id is None:
            return False
        return person_id in world.audience_members[default_audience_id]

    # custom
    if person_id in world.shared_people[entry.id]:
        return True
    return any(
        person_id in world.audience_members[audience_id]
        for audience_id in world.shared_audiences[entry.id]
    )


@pytest.mark.parametrize("seed", range(25))
def test_predicate_matches_oracle(db_session: Session, seed: int) -> None:
    rng = random.Random(seed)
    world = build_random_world(db_session, rng)

    for person in world.people:
        actual = set(
            db_session.execute(sa.select(Entry.id).where(visible_entry_filter(person.id))).scalars()
        )
        expected = {entry.id for entry in world.entries if oracle_visible(world, person.id, entry)}

        leaked = actual - expected
        hidden = expected - actual
        assert actual == expected, (
            f"seed={seed} person={person.id}\n"
            f"  leaked (predicate showed, oracle forbade): {sorted(leaked)}\n"
            f"  over-hidden (oracle allowed, predicate hid): {sorted(hidden)}"
        )


def test_membership_without_grant_never_leaks(db_session: Session) -> None:
    """The classic bug the random test hunts, pinned directly.

    Being in an audience is not permission — a grant on the journal is the gate, and
    membership only narrows what a grantee sees.
    """
    journaler = make_person(db_session, name="journaler")
    ungranted = make_person(db_session, name="ungranted")
    journal = make_journal(db_session, journaler)
    make_audience(db_session, journal, [ungranted], name="default", default=True)
    shared = make_audience(db_session, journal, [ungranted], name="shared")

    standing = make_entry(db_session, journal, status=EntryStatus.published)
    custom = make_entry(
        db_session, journal, status=EntryStatus.published, visibility=Visibility.custom
    )
    share_entry(db_session, custom, audience=shared)
    share_entry(db_session, custom, person=ungranted)

    visible = set(
        db_session.execute(sa.select(Entry.id).where(visible_entry_filter(ungranted.id))).scalars()
    )

    assert visible == set()
    assert standing.id not in visible
    assert custom.id not in visible
