"""`export/scope.py::resolve` for a non-owner: a Viewer's archive is what that Viewer can read
(BACKLOG #32). Cells live on `resolve` and the serializer; no `client` fixture."""

from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from factories import (
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    share_entry,
)
from sqlalchemy.orm import Session

from evertold.attachments.service import add_attachment, trash_attachment
from evertold.export.canonical import person_public_record, person_record
from evertold.export.scope import ExportScope, ScopedRows, ScopeKind, resolve
from evertold.models import Audience, Entry, EntryShare, Journal, Person, Reaction, Visibility

_JPEG_A = b"\xff\xd8\xff\xe0" + b"\x00" * 28
_JPEG_B = b"\xff\xd8\xff\xe0" + b"\x01" * 28


@dataclass
class ViewerWorld:
    journaler: Person
    steward: Person
    viewer: Person
    other: Person
    journal: Journal
    entry: Entry
    close: Audience
    everyone: Audience
    kids: Audience
    shares: dict[str, EntryShare]


@pytest.fixture
def world(db_session: Session) -> ViewerWorld:
    journaler = make_person(db_session, name="journaler")
    steward = make_person(db_session, name="steward", steward=True)
    viewer = make_person(db_session, name="viewer")
    other = make_person(db_session, name="other")
    journal = make_journal(db_session, journaler)
    make_grant(db_session, journal, viewer)
    make_grant(db_session, journal, other)
    close = make_audience(db_session, journal, [viewer], name="Close")
    everyone = make_audience(db_session, journal, [viewer, other], name="Everyone")
    kids = make_audience(db_session, journal, [other], name="Kids")
    entry = make_entry(db_session, journal, visibility=Visibility.custom)
    shares = {
        "viewer": share_entry(db_session, entry, person=viewer),
        "other": share_entry(db_session, entry, person=other),
        "everyone": share_entry(db_session, entry, audience=everyone),
        "kids": share_entry(db_session, entry, audience=kids),
    }
    db_session.commit()
    return ViewerWorld(
        journaler, steward, viewer, other, journal, entry, close, everyone, kids, shares
    )


def _rows(session: Session, person: Person, w: ViewerWorld) -> ScopedRows:
    return resolve(session, person.id, ExportScope(kind=ScopeKind.journal, journal_id=w.journal.id))


def test_scope_viewer_excludes_trashed_attachment(db_session: Session, world: ViewerWorld) -> None:
    add_attachment(db_session, world.journaler.id, world.entry.id, [_JPEG_A])
    trashed = add_attachment(db_session, world.journaler.id, world.entry.id, [_JPEG_B])
    trash_attachment(db_session, world.journaler.id, trashed.id)

    assert len(_rows(db_session, world.viewer, world).attachments) == 1
    assert len(_rows(db_session, world.journaler, world).attachments) == 2


def test_scope_viewer_excludes_withdrawn_reaction(db_session: Session, world: ViewerWorld) -> None:
    db_session.add_all(
        [
            Reaction(entry_id=world.entry.id, person_id=world.viewer.id, emoji="❤️"),
            Reaction(
                entry_id=world.entry.id,
                person_id=world.other.id,
                emoji="🚲",
                deleted_at=datetime(2026, 1, 1, tzinfo=UTC),
            ),
        ]
    )
    db_session.commit()

    viewer_rows = _rows(db_session, world.viewer, world)
    assert len(viewer_rows.reactions) == 1
    assert {p.id for p in viewer_rows.people} == {world.journaler.id, world.viewer.id}
    assert len(_rows(db_session, world.journaler, world).reactions) == 2


def test_scope_viewer_sees_only_own_grant_and_memberships(
    db_session: Session, world: ViewerWorld
) -> None:
    rows = _rows(db_session, world.viewer, world)

    assert [g.person_id for g in rows.grants] == [world.viewer.id]
    assert {m.person_id for m in rows.audience_members} == {world.viewer.id}
    assert {a.id for a in rows.audiences} == {world.close.id, world.everyone.id}


def test_scope_viewer_hides_audience_not_joined(db_session: Session, world: ViewerWorld) -> None:
    rows = _rows(db_session, world.viewer, world)

    assert world.kids.id not in {a.id for a in rows.audiences}
    assert world.other.id not in {p.id for p in rows.people}


def test_scope_viewer_shares_only_naming_them(db_session: Session, world: ViewerWorld) -> None:
    rows = _rows(db_session, world.viewer, world)

    assert {s.id for s in rows.entry_shares} == {
        world.shares["viewer"].id,
        world.shares["everyone"].id,
    }


@pytest.mark.parametrize("who", ["journaler", "steward"])
def test_scope_owner_unchanged(db_session: Session, world: ViewerWorld, who: str) -> None:
    trashed = add_attachment(db_session, world.journaler.id, world.entry.id, [_JPEG_A])
    trash_attachment(db_session, world.journaler.id, trashed.id)

    rows = _rows(db_session, getattr(world, who), world)

    assert {g.person_id for g in rows.grants} == {world.viewer.id, world.other.id}
    assert len(rows.audiences) == 3
    assert len(rows.audience_members) == 4
    assert {s.id for s in rows.entry_shares} == {s.id for s in world.shares.values()}
    assert len(rows.attachments) == 1


def test_person_public_record_nulls_contact() -> None:
    person = Person(
        id="p1",
        display_name="Nan",
        email="nan@example.test",
        email_verified_at=datetime(2026, 1, 1, tzinfo=UTC),
        phone="555-0100",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )

    public = person_public_record(person)

    assert public.keys() == person_record(person).keys()
    assert public["email"] is None
    assert public["email_verified_at"] is None
    assert public["phone"] is None
    assert public["display_name"] == "Nan"
