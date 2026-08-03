"""Search against a real migrated database — the phase's visibility argument, asserted.

Every test here exists to prove the same thing from a different angle: the FTS and literal
passes may find anything, and `visible_entry_filter` decides what survives. A test that only
checked "searching for Ruth finds Ruth" would pass just as well against a search that leaked.
"""

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from factories import (
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_life_fact,
    make_person,
)
from sqlalchemy.orm import Session

from evertold.models import EntryStatus, Journal, LifeFactKind, LifeFactStatus, Person, Visibility
from evertold.models.base import utcnow
from evertold.search import service as search_service
from evertold.search.query import match_expression
from evertold.search.service import MAX_HITS, SearchHit, SearchResults, _seed_names, search


def _granted_viewer(
    session: Session, journal_owner: Person, journal_title: str = "J"
) -> tuple[Journal, Person]:
    """A journal plus a viewer who holds both a grant and default-audience membership.

    Both halves are needed for a standing entry to be readable, and a test that forgot one
    would pass for the wrong reason — so the pairing lives here rather than in each test.
    """
    journal = make_journal(session, journal_owner, title=journal_title)
    viewer = make_person(session, name="Vi")
    make_audience(session, journal, [viewer], default=True)
    make_grant(session, journal, viewer)
    return journal, viewer


def _hits(results: SearchResults) -> list[SearchHit]:
    """Every hit across every group, flattened, still in rank order."""
    return [hit for group in results.groups for hit in group.hits]


@pytest.mark.parametrize(
    "raw",
    ["Ruth AND -1972", "mum's 60th*", "NEAR ruth", "title: wedding", "^ruth", 'say "hi"'],
)
def test_match_expression_accepts_fts_operators_as_literals(db_session: Session, raw: str) -> None:
    """FTS5's own operators, typed by a person, are data — not a `fts5: syntax error`.

    Run against the real virtual table rather than a mock: the quoting rule is only correct
    if SQLite's parser agrees, and nothing in Python can vouch for that.
    """
    expression = match_expression(raw)
    assert expression is not None
    db_session.execute(
        sa.text("SELECT rowid FROM entry_fts WHERE entry_fts MATCH :expression").bindparams(
            expression=expression
        )
    ).all()


def test_search_finds_own_draft(db_session: Session) -> None:
    """An unfinished story is exactly what its writer is hunting for."""
    journaler = make_person(db_session, name="Nan")
    journal = make_journal(db_session, journaler)
    entry = make_entry(
        db_session, journal, status=EntryStatus.draft, body="Ruth came round on Sunday"
    )

    results = search(db_session, journaler.id, "Ruth")

    assert [hit.entry.id for hit in _hits(results)] == [entry.id]


def test_search_excludes_own_trash(db_session: Session) -> None:
    """The predicate would hand the Journaler their own trash; search declines to offer it."""
    journaler = make_person(db_session, name="Nan")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="Ruth came round on Sunday")
    entry.deleted_at = utcnow()
    db_session.commit()

    assert search(db_session, journaler.id, "Ruth").groups == ()


def test_search_never_returns_private_entry_to_viewer(db_session: Session) -> None:
    """A private entry is found by both passes and survives neither."""
    journaler = make_person(db_session, name="Nan")
    journal, viewer = _granted_viewer(db_session, journaler)
    make_entry(db_session, journal, visibility=Visibility.private, body="Ruth came round")

    assert search(db_session, viewer.id, "Ruth").groups == ()
    # ...and the same search run by the Journaler does find it, so the test above is not
    # passing because the entry was simply unfindable.
    assert len(_hits(search(db_session, journaler.id, "Ruth"))) == 1


def test_search_never_returns_ungranted_journal(db_session: Session) -> None:
    """Audience membership without a grant reads nothing. A grant is never optional."""
    journaler = make_person(db_session, name="Nan")
    journal = make_journal(db_session, journaler)
    outsider = make_person(db_session, name="Vi")
    make_audience(db_session, journal, [outsider], default=True)
    make_entry(db_session, journal, body="Ruth came round on Sunday")

    assert search(db_session, outsider.id, "Ruth").groups == ()


def test_search_groups_by_journal(db_session: Session) -> None:
    """One reader, two journals: two groups, each labelled with whose memories they are."""
    nan = make_person(db_session, name="Nan")
    grandpa = make_person(db_session, name="Grandpa")
    journal_a, viewer = _granted_viewer(db_session, nan, journal_title="Nan's book")

    journal_b = make_journal(db_session, grandpa, title="Grandpa's book")
    make_audience(db_session, journal_b, [viewer], default=True)
    make_grant(db_session, journal_b, viewer)

    make_entry(db_session, journal_a, title="Ruth's wedding", body="a lovely day")
    make_entry(db_session, journal_b, body="Ruth was there too")

    results = search(db_session, viewer.id, "Ruth")

    assert len(results.groups) == 2
    assert {group.journal_title for group in results.groups} == {
        "Nan's book",
        "Grandpa's book",
    }
    assert {group.journaler_display_name for group in results.groups} == {"Nan", "Grandpa"}
    # The title hit outranks the body hit, so its journal leads.
    assert results.groups[0].journal_title == "Nan's book"
    assert results.groups[0].hits[0].title_marks == ((0, 4),)


def test_search_name_pass_finds_unstemmed_name(db_session: Session) -> None:
    """Porter stemming is unreliable on names, which is what the literal pass is for."""
    journaler = make_person(db_session, name="Nan")
    journal = make_journal(db_session, journaler)
    make_life_fact(db_session, journal, kind=LifeFactKind.person, name="Bessie")
    make_entry(db_session, journal, body="we visited Bessie")

    hits = _hits(search(db_session, journaler.id, "Bessie"))

    assert len(hits) == 1
    assert hits[0].matched_names == ("Bessie",)


def test_search_seed_names_scoped_to_readable_journals(db_session: Session) -> None:
    """A fact name in a journal you cannot read must not seed your search.

    Otherwise a stranger could confirm that "Ruth" is somebody in this family by watching
    which queries come back richer — the fact table leaking through the search behaviour
    rather than through the results.
    """
    journaler = make_person(db_session, name="Nan")
    journal = make_journal(db_session, journaler)
    make_life_fact(db_session, journal, kind=LifeFactKind.person, name="Ruth")
    make_entry(db_session, journal, body="Ruth came round on Sunday")

    outsider = make_person(db_session, name="Vi")

    assert _seed_names(db_session, outsider.id, "Ruth") == []
    assert search(db_session, outsider.id, "Ruth").groups == ()
    # The Journaler, who can read the journal, does get the name seeded.
    assert _seed_names(db_session, journaler.id, "Ruth") == ["Ruth"]


def test_search_empty_query_returns_nothing(db_session: Session) -> None:
    """Whitespace is not a request for the whole journal."""
    journaler = make_person(db_session, name="Nan")
    journal = make_journal(db_session, journaler)
    make_entry(db_session, journal, body="Ruth came round on Sunday")

    results = search(db_session, journaler.id, "   ")

    assert results.groups == ()
    assert results.truncated is False


def test_search_truncates_at_max_hits(db_session: Session) -> None:
    """More matches than a person will read: cap them and say so."""
    journaler = make_person(db_session, name="Nan")
    journal = make_journal(db_session, journaler)
    for index in range(MAX_HITS + 10):
        make_entry(db_session, journal, body=f"Ruth came round, visit number {index}")

    results = search(db_session, journaler.id, "Ruth")

    assert len(_hits(results)) == MAX_HITS
    assert results.truncated is True


def test_search_edit_is_reflected(db_session: Session) -> None:
    """The `entry_fts_au` trigger keeps the index honest when a body is rewritten."""
    journaler = make_person(db_session, name="Nan")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="the wedding was in June")

    assert len(_hits(search(db_session, journaler.id, "wedding"))) == 1

    entry.body = "the harvest was in September"
    db_session.commit()

    assert search(db_session, journaler.id, "wedding").groups == ()
    assert len(_hits(search(db_session, journaler.id, "harvest"))) == 1


def test_search_tokenized_query_with_no_matches_returns_nothing(db_session: Session) -> None:
    """A query that survives tokenising but matches no row is the "no candidates" path, not
    the "empty query" path — both must land on the same empty result, not an exception."""
    journaler = make_person(db_session, name="Nan")
    journal = make_journal(db_session, journaler)
    make_entry(db_session, journal, body="Ruth came round on Sunday")

    results = search(db_session, journaler.id, "zzznotfound")

    assert results.groups == ()
    assert results.truncated is False


def test_search_not_truncated_at_exactly_max_hits(db_session: Session) -> None:
    """Exactly MAX_HITS readable results is the boundary itself: shown in full, not truncated."""
    journaler = make_person(db_session, name="Nan")
    journal = make_journal(db_session, journaler)
    for index in range(MAX_HITS):
        make_entry(db_session, journal, body=f"Ruth came round, visit number {index}")

    results = search(db_session, journaler.id, "Ruth")

    assert len(_hits(results)) == MAX_HITS
    assert results.truncated is False


def test_search_truncated_at_one_past_max_hits(db_session: Session) -> None:
    """One more than MAX_HITS is the smallest input that must flip `truncated` to True."""
    journaler = make_person(db_session, name="Nan")
    journal = make_journal(db_session, journaler)
    for index in range(MAX_HITS + 1):
        make_entry(db_session, journal, body=f"Ruth came round, visit number {index}")

    results = search(db_session, journaler.id, "Ruth")

    assert len(_hits(results)) == MAX_HITS
    assert results.truncated is True


def test_search_entry_with_null_title_does_not_crash(db_session: Session) -> None:
    """`_build_hit` reads `entry.title or ""`; a NULL title must not raise, and must produce
    no title marks and no false name-match from an empty haystack line."""
    journaler = make_person(db_session, name="Nan")
    journal = make_journal(db_session, journaler)
    make_entry(db_session, journal, title=None, body="Ruth came round on Sunday")

    hits = _hits(search(db_session, journaler.id, "Ruth"))

    assert len(hits) == 1
    assert hits[0].title_marks == ()


def test_search_standing_entry_hidden_when_default_audience_is_null(db_session: Session) -> None:
    """Grant plus audience membership is not enough on its own: `visible_entry_filter`
    requires the journal's `default_audience_id` to actually name the audience the viewer
    is in. A journal that never set one (left NULL) must keep its standing entries
    journaler-only even for a viewer who holds both a grant and audience membership."""
    journaler = make_person(db_session, name="Nan")
    journal = make_journal(db_session, journaler)  # default_audience_id left NULL
    viewer = make_person(db_session, name="Vi")
    make_audience(db_session, journal, [viewer], default=False)
    make_grant(db_session, journal, viewer)
    make_entry(db_session, journal, body="Ruth came round on Sunday")

    assert search(db_session, viewer.id, "Ruth").groups == ()


def test_seed_names_excludes_soft_deleted_fact(db_session: Session) -> None:
    """A trashed life fact must not seed the literal pass, matching every other read path's
    trash exclusion."""
    journaler = make_person(db_session, name="Nan")
    journal = make_journal(db_session, journaler)
    fact = make_life_fact(db_session, journal, kind=LifeFactKind.person, name="Ruth")
    fact.deleted_at = utcnow()
    db_session.commit()
    make_entry(db_session, journal, body="Ruth came round on Sunday")

    assert _seed_names(db_session, journaler.id, "Ruth") == []


def test_seed_names_includes_unconfirmed_suggested_fact(db_session: Session) -> None:
    """An unconfirmed name still seeds search, unlike `prompts.facts.build_context`.

    Deliberate, and `_seed_names` documents why: a wrong guess there rewrites the question an
    elder is asked, whereas here it only widens a literal LIKE pass whose results still go
    through `visible_entry_filter`. Somebody hunting a half-remembered name is who it helps.
    """
    journaler = make_person(db_session, name="Nan")
    journal = make_journal(db_session, journaler)
    make_life_fact(
        db_session,
        journal,
        kind=LifeFactKind.person,
        name="Ruth",
        status=LifeFactStatus.suggested,
    )
    make_entry(db_session, journal, body="Ruth came round on Sunday")

    assert _seed_names(db_session, journaler.id, "Ruth") == ["Ruth"]


def test_search_candidate_pool_over_cap_can_drop_a_readable_entry(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`considered = candidates[:MAX_CANDIDATES]` slices the ranked pool *before* the
    visibility check runs (service.py's own docstring names this tradeoff). With the real
    MAX_CANDIDATES=500 this needs an implausibly large pool to bite; monkeypatching it down
    makes the same shape reachable with a handful of rows: three higher-ranked but
    *unreadable* candidates are enough to push a real, readable result out of the pool
    entirely, so the caller gets nothing instead of the one result they could read.
    """
    monkeypatch.setattr(search_service, "MAX_CANDIDATES", 2)

    body = "the mysterious zbqx event happened here"
    outsider = make_person(db_session, name="Owner")
    hidden_journal = make_journal(db_session, outsider, title="Hidden")
    base_time = datetime(2026, 1, 1, tzinfo=UTC)
    for hour in (3, 2, 1):  # newer than the readable entry below, and private to it
        entry = make_entry(db_session, hidden_journal, visibility=Visibility.private, body=body)
        entry.created_at = base_time.replace(hour=hour)
        db_session.commit()

    journaler = make_person(db_session, name="Nan")
    journal, viewer = _granted_viewer(db_session, journaler)
    readable = make_entry(db_session, journal, body=body)
    readable.created_at = base_time  # oldest of the four: ranks past the cap of 2
    db_session.commit()

    assert search(db_session, viewer.id, "zbqx").groups == ()
    # The entry was genuinely readable and genuinely matched; only the cap lost it. Raising
    # the cap back up finds it, proving the empty result above is the cap's doing.
    monkeypatch.setattr(search_service, "MAX_CANDIDATES", 500)
    assert len(_hits(search(db_session, viewer.id, "zbqx"))) == 1


@pytest.mark.parametrize(
    "value,expected",
    [
        ("100%", "100\\%"),
        ("a_b", "a\\_b"),
        ("a\\b", "a\\\\b"),
        ("%_\\", "\\%\\_\\\\"),
        ("plain", "plain"),
        ("", ""),
    ],
)
def test_escape_like_neutralises_wildcards(value: str, expected: str) -> None:
    """`%`, `_`, and the escape character itself must each survive as literal text rather than
    as SQL LIKE wildcards — a person searching "100%" or "a_b" is typing text, not a pattern.
    `test_search_percent_sign_is_literal_not_wildcard` and
    `test_search_underscore_is_literal_not_wildcard` in test_search_api.py prove this holds
    through a real SQLite ILIKE too; this is the pure-function version, one input at a time."""
    assert search_service._escape_like(value) == expected


def test_contains_wraps_the_escaped_value_not_the_raw_one() -> None:
    """`_contains` must escape before wrapping in `%…%`, or the wrapping wildcards would be
    the only ones defused and an embedded `%` in the value would still slip through."""
    assert search_service._contains("50%") == "%50\\%%"
