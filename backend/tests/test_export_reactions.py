"""Phase 7: reactions in the archive — the canonical record, the scope union, and the
sentence lines in `journal.md`."""

import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from factories import (
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    make_reaction,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold.export.canonical import dump_json, reaction_record
from evertold.export.markdown import MarkdownEntry, reaction_lines, render_journal_md
from evertold.export.scope import ExportScope, ScopeKind, resolve
from evertold.export.service import build_archive
from evertold.models import Reaction
from evertold.people.service import revoke_viewer
from evertold.sync.revision import soft_delete


def _read_archive(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as zf:
        return {name: zf.read(name) for name in zf.namelist()}


def _live_reactions(session: Session, entry_id: str) -> list[Reaction]:
    """Mirrors `export/scope.py::resolve`'s own ordering, so a test's grouping/sort input
    matches what `service.py` would actually hand `reaction_lines` in production."""
    return list(
        session.execute(
            select(Reaction)
            .where(Reaction.entry_id == entry_id, Reaction.deleted_at.is_(None))
            .order_by(Reaction.created_at, Reaction.id)
        ).scalars()
    )


def test_reaction_record_fields(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    person = make_person(db_session, name="Jill")
    reaction = make_reaction(db_session, entry, person, emoji="❤️")

    record = reaction_record(reaction)

    assert set(record) == {
        "id",
        "entry_id",
        "person_id",
        "emoji",
        "label",
        "rev",
        "created_at",
        "updated_at",
        "deleted_at",
    }
    assert record["label"] == "a heart"


def test_reaction_record_is_byte_stable(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    person = make_person(db_session, name="Jill")
    reaction = make_reaction(db_session, entry, person)

    first = dump_json(reaction_record(reaction))
    second = dump_json(reaction_record(reaction))

    assert first == second


def test_archive_contains_reactions_json(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    person = make_person(db_session, name="Jill")
    make_reaction(db_session, entry, person)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)

    path = build_archive(db_session, journaler.id, scope)
    try:
        members = _read_archive(path)
        manifest = json.loads(members["manifest.json"])
        assert "data/reactions.json" in members
        assert manifest["counts"]["reactions"] == 1
        assert len(json.loads(members["data/reactions.json"])) == 1
    finally:
        path.unlink()


def test_scope_includes_tombstoned_reactions(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    jill = make_person(db_session, name="Jill")
    jack = make_person(db_session, name="Jack")
    live = make_reaction(db_session, entry, jill, emoji="❤️")
    withdrawn = make_reaction(db_session, entry, jack, emoji="🚲")
    soft_delete(withdrawn)
    db_session.commit()
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)

    rows = resolve(db_session, journaler.id, scope)

    assert {r.id for r in rows.reactions} == {live.id, withdrawn.id}


def test_scope_includes_a_revoked_reactors_person_row(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    viewer = make_person(db_session, name="viewer")
    journal = make_journal(db_session, journaler)
    make_audience(db_session, journal, [viewer], default=True)
    make_grant(db_session, journal, viewer)
    entry = make_entry(db_session, journal)
    make_reaction(db_session, entry, viewer)
    revoke_viewer(db_session, journal_id=journal.id, person_id=viewer.id)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)

    rows = resolve(db_session, journaler.id, scope)

    assert viewer.id in {p.id for p in rows.people}


def test_entry_scope_only_takes_that_entrys_reactions(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    target = make_entry(db_session, journal)
    other = make_entry(db_session, journal)
    person = make_person(db_session, name="Jill")
    kept = make_reaction(db_session, target, person)
    make_reaction(db_session, other, person, emoji="🚲")

    scope = ExportScope(kind=ScopeKind.entry, journal_id=journal.id, entry_ids=(target.id,))
    rows = resolve(db_session, journaler.id, scope)

    assert {r.id for r in rows.reactions} == {kept.id}


def test_journal_md_reads_as_sentences(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    jill = make_person(db_session, name="Jill")
    jack = make_person(db_session, name="Jack")
    make_reaction(db_session, entry, jill, emoji="❤️")
    make_reaction(db_session, entry, jill, emoji="🫂")
    make_reaction(db_session, entry, jack, emoji="🚲")

    lines = reaction_lines(_live_reactions(db_session, entry.id))

    assert set(lines) == {
        "Jill sent a heart ❤️ and a hug 🫂",
        "Jack sent a bicycle 🚲",
    }
    # The rule this module exists to enforce: never a bare emoji with nothing naming it.
    for line in lines:
        assert " sent " in line


def test_journal_md_omits_withdrawn_reactions(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    person = make_person(db_session, name="Jill")
    reaction = make_reaction(db_session, entry, person)
    soft_delete(reaction)
    db_session.commit()
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)

    path = build_archive(db_session, journaler.id, scope)
    try:
        members = _read_archive(path)
        assert "Jill sent" not in members["journal.md"].decode("utf-8")
        reactions = json.loads(members["data/reactions.json"])
        assert len(reactions) == 1
        assert reactions[0]["deleted_at"] is not None
    finally:
        path.unlink()


def test_journal_md_unnamed_emoji(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    person = make_person(db_session, name="Kim")
    make_reaction(db_session, entry, person, emoji="👨‍👩‍👧")

    lines = reaction_lines(_live_reactions(db_session, entry.id))

    assert len(lines) == 1
    assert "sent something 👨‍👩‍👧" in lines[0]


def test_journal_md_has_no_section_when_none(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    md_entry = MarkdownEntry(entry=entry, question=None)

    result = render_journal_md(journal, "Ruth", [md_entry])

    assert "- " not in result


def test_journal_md_three_gifts_joins_with_comma_and_and(db_session: Session) -> None:
    """Boundary the existing 1-gift/2-gift coverage never reached: `_join_gifts` has a
    dedicated single-item branch and a `", ".join(...) + " and " + last` branch — this is the
    smallest input that actually exercises the comma-separated middle of that second branch."""
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    person = make_person(db_session, name="Kim")
    make_reaction(db_session, entry, person, emoji="❤️")
    make_reaction(db_session, entry, person, emoji="🫂")
    make_reaction(db_session, entry, person, emoji="🚲")

    lines = reaction_lines(_live_reactions(db_session, entry.id))

    assert lines == ("Kim sent a heart ❤️, a hug 🫂 and a bicycle 🚲",)


def test_reaction_lines_empty_input_returns_empty_tuple() -> None:
    assert reaction_lines([]) == ()


def test_reaction_lines_unknown_reactor_falls_back_to_someone() -> None:
    """`person_display_name`'s docstring says it is `None` "only because a `selectin` load
    can be skipped in a unit test" — exactly this: a `Reaction` built without ever being
    queried through a session has no `.person` loaded. Pins that the fallback to "Someone"
    actually fires rather than emitting a blank name, per the module docstring's "never a bare
    emoji" promise."""
    reaction = Reaction(
        entry_id="entry-1", person_id="person-1", emoji="❤️", created_at=datetime.now(UTC)
    )

    lines = reaction_lines([reaction])

    assert lines == ("Someone sent a heart ❤️",)


def test_reaction_lines_created_at_tie_has_no_secondary_sort_key(db_session: Session) -> None:
    """Handoff-flagged risk: unlike `reading_order_key` for entries (which breaks a `created_at`
    tie on `id`), `reaction_lines`'s per-reactor sort key is `latest.isoformat()` alone. On an
    exact tie between two reactors, Python's stable sort just preserves whatever order the
    caller's list handed in — proven here by feeding the same two rows in both orders and
    getting mirror-image output. Documents current (arbitrary but deterministic) behavior; not
    asserted as "correct", since there is no defined correct order for a real-world tie."""
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    alice = make_person(db_session, name="Alice")
    bob = make_person(db_session, name="Bob")
    tie = datetime(2026, 1, 1, tzinfo=UTC)
    db_session.add_all(
        [
            Reaction(entry_id=entry.id, person_id=alice.id, emoji="❤️", created_at=tie),
            Reaction(entry_id=entry.id, person_id=bob.id, emoji="🚲", created_at=tie),
        ]
    )
    db_session.commit()

    rows = _live_reactions(db_session, entry.id)
    forward = reaction_lines(rows)
    backward = reaction_lines(list(reversed(rows)))

    assert forward == tuple(reversed(backward))
    assert len(forward) == 2


def test_selection_scope_excludes_a_reactor_on_an_excluded_entry(db_session: Session) -> None:
    """Handoff-flagged risk: the reactions query and reactor-union in `scope.resolve()` run
    unconditionally after `entry_ids_found` is computed, but only `ScopeKind.journal` had test
    coverage. Confirms a `ScopeKind.selection` export naming one entry does NOT pull in a
    reactor whose only tie to the journal is a reaction on a *different*, excluded entry."""
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    included = make_entry(db_session, journal)
    excluded = make_entry(db_session, journal)
    outsider = make_person(db_session, name="outsider")
    make_reaction(db_session, excluded, outsider)

    scope = ExportScope(kind=ScopeKind.selection, journal_id=journal.id, entry_ids=(included.id,))
    rows = resolve(db_session, journaler.id, scope)

    assert rows.reactions == []
    assert outsider.id not in {p.id for p in rows.people}
