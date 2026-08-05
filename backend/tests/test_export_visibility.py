"""An archive may never contain an entry its downloader could not have read on screen.

`World` / `build_random_world` / `oracle_visible` are imported from `test_visibility_property`
**unchanged**, exactly as `test_search_visibility.py` does. That oracle is a second
implementation of ARCHITECTURE.md §Visibility resolution written from the prose rather than
from `visibility.py`, so pointing it at the export builder judges the whole path — scope
resolution, the entry query, the serializer — against something not derived from the code it
is judging. A hand-written export matrix would have been derived from exactly that code.

The assertion here is **equality**, not the subset `test_search_visibility.py` settles for.
Search is allowed to withhold (it hides trash from everyone, and a non-matching entry is not
a hit); an export is not. "Export must always work: a family must be able to walk away with a
complete archive" cuts both ways — over-hiding is as much a bug as a leak, and only equality
catches the first.
"""

import random

import pytest
from sqlalchemy.orm import Session
from test_export_api import entry_ids_in
from test_visibility_property import World, build_random_world, oracle_visible

from evertold.export import ExportScope, ScopeKind, build_archive
from evertold.journals.service import NotFoundError


def _expected_ids(world: World, person_id: str, journal_id: str) -> set[str]:
    return {
        entry.id
        for entry in world.entries
        if entry.journal_id == journal_id and oracle_visible(world, person_id, entry)
    }


@pytest.mark.parametrize("seed", range(25))
def test_archive_contents_match_the_oracle(db_session: Session, seed: int) -> None:
    world = build_random_world(db_session, random.Random(seed))

    for person in world.people:
        for journal_id in world.journaler_of:
            scope = ExportScope(kind=ScopeKind.journal, journal_id=journal_id)
            expected = _expected_ids(world, person.id, journal_id)
            try:
                path = build_archive(db_session, person.id, scope)
            except NotFoundError:
                # No relationship with this journal at all: refusing is the correct answer,
                # and the oracle must agree there was nothing to show.
                assert not expected, (
                    f"seed={seed} person={person.id} journal={journal_id}\n"
                    f"  export refused entries the oracle allows: {sorted(expected)}"
                )
                continue

            try:
                actual = entry_ids_in(path.read_bytes())
            finally:
                path.unlink()

            assert actual == expected, (
                f"seed={seed} person={person.id} journal={journal_id}\n"
                f"  leaked (archive held, oracle forbade): {sorted(actual - expected)}\n"
                f"  over-hidden (oracle allowed, archive omitted): {sorted(expected - actual)}"
            )


def test_some_archive_in_some_world_is_non_empty(db_session: Session) -> None:
    """The equality above passes trivially if `build_archive` always raises or always writes
    an empty entry list. Across the same seeds, somebody somewhere must get a real archive."""
    non_empty = 0
    for seed in range(25):
        world = build_random_world(db_session, random.Random(seed))
        for person in world.people:
            for journal_id in world.journaler_of:
                scope = ExportScope(kind=ScopeKind.journal, journal_id=journal_id)
                try:
                    path = build_archive(db_session, person.id, scope)
                except NotFoundError:
                    continue
                try:
                    if entry_ids_in(path.read_bytes()):
                        non_empty += 1
                finally:
                    path.unlink()

    assert non_empty > 0, "no archive in any world held an entry — export is dead, not safe"


@pytest.mark.parametrize("seed", range(5))
def test_single_entry_archives_match_the_oracle(db_session: Session, seed: int) -> None:
    """The `entry` scope, which takes an id straight from the caller.

    The journal scope can only ever narrow a set the predicate already built; this one starts
    from a caller-supplied id, so it is the scope where a missing re-check would be a direct
    "name any entry, receive it" hole. Fewer seeds because it builds one archive per entry
    rather than per journal.
    """
    world = build_random_world(db_session, random.Random(seed))

    for person in world.people:
        for entry in world.entries:
            scope = ExportScope(
                kind=ScopeKind.entry, journal_id=entry.journal_id, entry_ids=(entry.id,)
            )
            allowed = oracle_visible(world, person.id, entry)
            try:
                path = build_archive(db_session, person.id, scope)
            except NotFoundError:
                assert not allowed, (
                    f"seed={seed} person={person.id}\n"
                    f"  export refused entry {entry.id}, which the oracle allows"
                )
                continue

            try:
                actual = entry_ids_in(path.read_bytes())
            finally:
                path.unlink()

            assert allowed, (
                f"seed={seed} person={person.id}\n"
                f"  export handed over entry {entry.id}, which the oracle forbids"
            )
            assert actual == {entry.id}
