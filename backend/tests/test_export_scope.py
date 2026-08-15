"""`export/scope.py`: the archive's only permission boundary.

Every test here is really a test of what must be *absent* — the same reasoning as
`test_visibility.py`, aimed at the collection an archive would otherwise leak.
"""

import sqlite3
from dataclasses import dataclass
from datetime import date

import pytest
from factories import (
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_life_fact,
    make_person,
    make_prompt,
    share_entry,
)
from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.export.scope import ExportScope, ScopeKind, resolve
from evertold.journals.service import NotFoundError
from evertold.models import (
    EntryStatus,
    Journal,
    OccurredPrecision,
    Person,
    Prompt,
    PromptSource,
    Visibility,
)
from evertold.sync.revision import soft_delete


def _journal_scope(journal_id: str) -> ExportScope:
    return ExportScope(kind=ScopeKind.journal, journal_id=journal_id)


def test_scope_journal_includes_drafts_and_trash_for_journaler(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    published = make_entry(db_session, journal)
    draft = make_entry(db_session, journal, status=EntryStatus.draft)
    trashed = make_entry(db_session, journal)
    soft_delete(trashed)
    db_session.commit()

    rows = resolve(db_session, journaler.id, _journal_scope(journal.id))

    assert {entry.id for entry in rows.entries} == {published.id, draft.id, trashed.id}
    assert rows.is_owner is True


def test_scope_journal_excludes_drafts_and_trash_for_viewer(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    viewer = make_person(db_session, name="viewer")
    journal = make_journal(db_session, journaler)
    make_audience(db_session, journal, [viewer], default=True)
    make_grant(db_session, journal, viewer)
    published = make_entry(db_session, journal)
    make_entry(db_session, journal, status=EntryStatus.draft)
    trashed = make_entry(db_session, journal)
    soft_delete(trashed)
    db_session.commit()

    rows = resolve(db_session, viewer.id, _journal_scope(journal.id))

    assert {entry.id for entry in rows.entries} == {published.id}
    assert rows.is_owner is False


def test_scope_viewer_gets_no_life_facts(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    viewer = make_person(db_session, name="viewer")
    journal = make_journal(db_session, journaler)
    make_audience(db_session, journal, [viewer], default=True)
    make_grant(db_session, journal, viewer)
    make_life_fact(db_session, journal, name="Fact One")
    make_life_fact(db_session, journal, name="Fact Two")

    rows = resolve(db_session, viewer.id, _journal_scope(journal.id))

    assert rows.life_facts == []


@dataclass
class TwoPromptWorld:
    journaler: Person
    viewer: Person
    journal: Journal
    reservoir_prompt: Prompt
    viewer_prompt: Prompt


@pytest.fixture
def two_prompt_world(db_session: Session) -> TwoPromptWorld:
    """A reservoir-drawn prompt nobody authored, plus one the viewer wrote themselves."""
    journaler = make_person(db_session, name="journaler")
    viewer = make_person(db_session, name="viewer")
    journal = make_journal(db_session, journaler)
    make_audience(db_session, journal, [viewer], default=True)
    make_grant(db_session, journal, viewer)
    reservoir_prompt = make_prompt(
        db_session, journal, source=PromptSource.reservoir, template_text="Reservoir Q"
    )
    viewer_prompt = make_prompt(
        db_session,
        journal,
        source=PromptSource.custom,
        template_text="Viewer Q",
        author_person_id=viewer.id,
    )
    return TwoPromptWorld(
        journaler=journaler,
        viewer=viewer,
        journal=journal,
        reservoir_prompt=reservoir_prompt,
        viewer_prompt=viewer_prompt,
    )


def test_scope_viewer_gets_only_own_prompts(
    db_session: Session, two_prompt_world: TwoPromptWorld
) -> None:
    scope = _journal_scope(two_prompt_world.journal.id)
    rows = resolve(db_session, two_prompt_world.viewer.id, scope)

    assert {prompt.id for prompt in rows.prompts} == {two_prompt_world.viewer_prompt.id}


def test_scope_journaler_gets_every_prompt(
    db_session: Session, two_prompt_world: TwoPromptWorld
) -> None:
    rows = resolve(
        db_session, two_prompt_world.journaler.id, _journal_scope(two_prompt_world.journal.id)
    )

    assert {prompt.id for prompt in rows.prompts} == {
        two_prompt_world.reservoir_prompt.id,
        two_prompt_world.viewer_prompt.id,
    }


def test_scope_selection_by_year_range(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    dated = {}
    for year in (1955, 1972, 1990):
        entry = make_entry(db_session, journal)
        entry.occurred_start = date(year, 6, 1)
        entry.occurred_precision = OccurredPrecision.year
        dated[year] = entry
    make_entry(db_session, journal)  # undated
    db_session.commit()

    scope = ExportScope(
        kind=ScopeKind.selection,
        journal_id=journal.id,
        occurred_from=date(1970, 1, 1),
        occurred_to=date(1980, 1, 1),
    )
    rows = resolve(db_session, journaler.id, scope)

    assert {entry.id for entry in rows.entries} == {dated[1972].id}


def test_scope_selection_by_era_label(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    war_years = make_entry(db_session, journal)
    war_years.era_label = "the war years"
    make_entry(db_session, journal)
    db_session.commit()

    scope = ExportScope(kind=ScopeKind.selection, journal_id=journal.id, era_label="the war years")
    rows = resolve(db_session, journaler.id, scope)

    assert {entry.id for entry in rows.entries} == {war_years.id}


def test_scope_selection_by_entry_ids(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    first = make_entry(db_session, journal)
    make_entry(db_session, journal)
    third = make_entry(db_session, journal)

    scope = ExportScope(
        kind=ScopeKind.selection, journal_id=journal.id, entry_ids=(first.id, third.id)
    )
    rows = resolve(db_session, journaler.id, scope)

    assert {entry.id for entry in rows.entries} == {first.id, third.id}


def test_scope_single_entry(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    target = make_person(db_session, name="target")
    kept = make_entry(db_session, journal)
    other = make_entry(db_session, journal)
    share_entry(db_session, kept, person=target)
    share_entry(db_session, other, person=target)

    scope = ExportScope(kind=ScopeKind.entry, journal_id=journal.id, entry_ids=(kept.id,))
    rows = resolve(db_session, journaler.id, scope)

    assert [entry.id for entry in rows.entries] == [kept.id]
    assert {share.entry_id for share in rows.entry_shares} == {kept.id}


def test_scope_single_entry_not_visible_raises(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    viewer = make_person(db_session, name="viewer")
    journal = make_journal(db_session, journaler)
    make_grant(db_session, journal, viewer)
    private_entry = make_entry(db_session, journal, visibility=Visibility.private)

    scope = ExportScope(kind=ScopeKind.entry, journal_id=journal.id, entry_ids=(private_entry.id,))

    with pytest.raises(NotFoundError, match="memory"):
        resolve(db_session, viewer.id, scope)


def test_scope_stranger_cannot_resolve(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    stranger = make_person(db_session, name="stranger")

    with pytest.raises(NotFoundError) as excinfo:
        resolve(db_session, stranger.id, _journal_scope(journal.id))

    assert str(excinfo.value) == "We couldn't find that journal."


def test_scope_people_covers_every_reference(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    grant_holder = make_person(db_session, name="grant_holder")
    make_grant(db_session, journal, grant_holder)
    audience_member = make_person(db_session, name="audience_member")
    make_audience(db_session, journal, [audience_member], name="not-default")
    share_target = make_person(db_session, name="share_target")
    entry = make_entry(db_session, journal)
    share_entry(db_session, entry, person=share_target)
    prompt_author = make_person(db_session, name="prompt_author")
    make_prompt(db_session, journal, author_person_id=prompt_author.id)

    rows = resolve(db_session, journaler.id, _journal_scope(journal.id))

    expected = {
        journaler.id,
        grant_holder.id,
        audience_member.id,
        share_target.id,
        prompt_author.id,
    }
    found = [person.id for person in rows.people]
    assert set(found) == expected
    assert found == sorted(found)


def test_scope_nonexistent_journal_raises(db_session: Session) -> None:
    person = make_person(db_session, name="p")

    with pytest.raises(NotFoundError):
        resolve(db_session, person.id, _journal_scope("nonexistent-journal-id"))


def test_scope_nonexistent_person_raises(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)

    with pytest.raises(NotFoundError):
        resolve(db_session, "nonexistent-person-id", _journal_scope(journal.id))


def test_scope_steward_without_grant_gets_full_journal(db_session: Session) -> None:
    """A Steward's `is_owner=True` comes from `person.is_steward` alone (scope.py:78), with
    no grant required — so a Steward who holds no `Grant` on this journal still gets the
    whole archive, drafts and trash included, per the export carve-out in the module
    docstring and ARCHITECTURE.md §Export/Import. Locks in the fix for the bug where this
    combination produced a manifest claiming completeness over zero entries."""
    journaler = make_person(db_session, name="journaler")
    steward = make_person(db_session, name="steward", steward=True)
    journal = make_journal(db_session, journaler)
    published = make_entry(db_session, journal)
    draft = make_entry(db_session, journal, status=EntryStatus.draft)
    private = make_entry(db_session, journal, visibility=Visibility.private)
    trashed = make_entry(db_session, journal)
    soft_delete(trashed)
    db_session.commit()

    rows = resolve(db_session, steward.id, _journal_scope(journal.id))

    assert rows.is_owner is True
    assert {entry.id for entry in rows.entries} == {
        published.id,
        draft.id,
        private.id,
        trashed.id,
    }


def test_scope_steward_without_grant_excluded_from_people(db_session: Session) -> None:
    """`referenced_person_ids` never seeds from the caller themselves (scope.py:196-209) —
    only from journal/grant/audience/share/prompt/fact references — so a Steward who isn't
    otherwise referenced in this journal does not appear in their own export's people list."""
    journaler = make_person(db_session, name="journaler")
    steward = make_person(db_session, name="steward", steward=True)
    journal = make_journal(db_session, journaler)

    rows = resolve(db_session, steward.id, _journal_scope(journal.id))

    assert steward.id not in {person.id for person in rows.people}


def test_scope_entry_kind_with_no_entry_ids_raises_not_found(db_session: Session) -> None:
    """`ExportScope(kind=entry)` built with no `entry_ids` (the dataclass default) is a
    malformed request, not a permission question — it must fail the same friendly way an
    invisible or nonexistent entry does, not with a bare `IndexError`."""
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    scope = ExportScope(kind=ScopeKind.entry, journal_id=journal.id)

    with pytest.raises(NotFoundError, match="memory"):
        resolve(db_session, journaler.id, scope)


def test_scope_entry_kind_ignores_all_but_first_entry_id(db_session: Session) -> None:
    """`entry` scope only ever reads `scope.entry_ids[0]` (scope.py:97) — a second id is
    silently dropped rather than raising or being unioned. Documented so a future caller
    doesn't assume `entry_ids` is a set for this scope kind."""
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    first = make_entry(db_session, journal)
    second = make_entry(db_session, journal)

    scope = ExportScope(
        kind=ScopeKind.entry, journal_id=journal.id, entry_ids=(first.id, second.id)
    )
    rows = resolve(db_session, journaler.id, scope)

    assert [entry.id for entry in rows.entries] == [first.id]


def test_scope_selection_combines_entry_ids_and_date_range(db_session: Session) -> None:
    """The handoff flags this exact interaction as untested: `selection` applies `entry_ids`
    and the date bounds as separate chained `.where()` clauses (scope.py:99-108), i.e. AND,
    not OR — an id inside the set but outside the date range is excluded."""
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    in_range = make_entry(db_session, journal)
    in_range.occurred_start = date(1972, 6, 1)
    out_of_range = make_entry(db_session, journal)
    out_of_range.occurred_start = date(1990, 6, 1)
    db_session.commit()

    scope = ExportScope(
        kind=ScopeKind.selection,
        journal_id=journal.id,
        entry_ids=(in_range.id, out_of_range.id),
        occurred_from=date(1970, 1, 1),
        occurred_to=date(1980, 1, 1),
    )
    rows = resolve(db_session, journaler.id, scope)

    assert [entry.id for entry in rows.entries] == [in_range.id]


def test_scope_selection_era_label_empty_string_matches_nothing(db_session: Session) -> None:
    """`era_label` is compared with `is not None`, not truthiness (scope.py:109), so an
    empty-string era label filters for a literal `era_label == ""` rather than being treated
    as "no filter" — worth pinning since `None` and `""` behave very differently here."""
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    make_entry(db_session, journal)  # era_label defaults to None

    scope = ExportScope(kind=ScopeKind.selection, journal_id=journal.id, era_label="")
    rows = resolve(db_session, journaler.id, scope)

    assert rows.entries == []


def test_scope_selection_inverted_date_range_returns_empty(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    entry.occurred_start = date(1972, 6, 1)
    db_session.commit()

    scope = ExportScope(
        kind=ScopeKind.selection,
        journal_id=journal.id,
        occurred_from=date(1980, 1, 1),
        occurred_to=date(1970, 1, 1),
    )
    rows = resolve(db_session, journaler.id, scope)

    assert rows.entries == []


def test_scope_entry_shares_includes_audience_based_shares(db_session: Session) -> None:
    """All scope tests before this one only exercised `share_entry(..., person=...)`; the
    `audience_id` leg of the `entry_share_xor` CHECK constraint (flagged untested in the
    handoff) must also survive the `entry_shares.entry_id.in_(entry_ids_found)` scoping."""
    journaler = make_person(db_session, name="journaler")
    member = make_person(db_session, name="member")
    journal = make_journal(db_session, journaler)
    audience = make_audience(db_session, journal, [member])
    entry = make_entry(db_session, journal, visibility=Visibility.custom)
    share = share_entry(db_session, entry, audience=audience)

    rows = resolve(db_session, journaler.id, _journal_scope(journal.id))

    assert {s.id for s in rows.entry_shares} == {share.id}


def test_scope_survives_a_dangling_person_reference(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    ghost = make_person(db_session, name="ghost-author")
    make_prompt(db_session, journal, author_person_id=ghost.id)

    # Bypass the ORM (and the FK it would otherwise enforce) with a second, raw connection to
    # simulate a row that predates a constraint or was removed by an out-of-band tool —
    # `resolve()` must not crash on a reference that has quietly gone stale.
    db_path = get_settings().data_dir / "evertold.db"
    raw = sqlite3.connect(db_path)
    try:
        raw.execute("DELETE FROM person WHERE id = ?", (ghost.id,))
        raw.commit()
    finally:
        raw.close()

    rows = resolve(db_session, journaler.id, _journal_scope(journal.id))

    assert ghost.id not in {person.id for person in rows.people}
