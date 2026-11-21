"""Latency budgets for a journal that outgrew its first year.

`docs/ENGINEERING-IMPROVEMENTS.md` item 5: every REST list used to be "the whole journal in one
JSON response". Now that they page, this module is what keeps that true — it seeds a
multi-thousand-entry journal and gates the three reads whose cost scales with journal size:
the entry list, search, and the sync pull.

Budgets, not benchmarks. Each bound is generous on purpose, for the reason
`test_sync_push_bulk.py` spells out: a tight threshold on a box sharing `-n auto`'s worker pool
flakes, and a flaky perf gate gets deleted within a month — which is worse than no gate. The
assertion that actually catches the regression this module exists for is
`test_first_page_cost_is_flat_as_the_journal_grows`: an unbounded list scales with the journal,
a bounded one does not.

Every timing assertion is preceded by a non-vacuity assertion. A perf test that measures an
empty result set and passes is the standard way this kind of module rots.

Cost note: seeding runs once per test that needs it and is the only place the suite pays for
this module. Seeding goes through the ORM (`session.add_all`), never Core `insert()` — Core
bypasses the `before_flush` listener in `db.py` that stamps `rev`, and a row with `rev = 0` is
invisible to `sync/service.py::pull`'s `rev > cursor`, which would make the pull budget pass
against nothing at all.
"""

import logging
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass

import pytest
import sqlalchemy as sa
from factories import make_audience, make_grant, make_journal, make_person
from sqlalchemy.orm import Session

from evertold.demo_seed.bulk import bulk_entry_fields
from evertold.journals.service import list_entries
from evertold.models import Entry, EntryStatus, GrantRole, Visibility
from evertold.paging import DEFAULT_PAGE_SIZE
from evertold.search import service as search_service
from evertold.search.service import SearchResults, search
from evertold.sync.service import pull

logger = logging.getLogger(__name__)

#: A journal well past the point where an unpaged list stops being defensible. Large enough that
#: an O(journal) read is unmistakably slower than an O(page) one, small enough that seeding stays
#: a few seconds of the gate. Dial down only with the flatness test's ratio in mind.
_LARGE = 3000

#: The comparison size for the flatness test.
_SMALL = 250

#: Seeded per flush. Big enough that the per-flush overhead is amortized, small enough that one
#: flush's `stamp_sync_columns` pass over `session.new` stays cheap.
_CHUNK = 500

#: Repeats per measurement; the median is what gets asserted. One sample on a contended runner
#: measures scheduler luck, not the query.
_SAMPLES = 5


def _seed_entries(session: Session, journal_id: str, count: int) -> None:
    """Persist `count` filler entries on `journal_id`, published and standing.

    Uses `demo_seed.bulk.bulk_entry_fields` for the corpus (same text the demo seed and the
    Playwright suite search against, so `"quilt"` is guaranteed to hit) but persists through the
    ORM directly rather than through `journals.service.create_entry`: the service commits twice
    per entry and derives an answer audience it has no question to derive from, neither of which
    this module is measuring.

    ORM `add_all`, not Core `insert()`. The `before_flush` listener registered in `db.py`
    (`sync/revision.py::stamp_sync_columns`) is what assigns `rev`, and the `entry_fts_ai`
    trigger is what fills the search index — Core would skip the first and an ORM bulk-insert
    that disables events would skip both.
    """
    rows = bulk_entry_fields(count)
    for start in range(0, len(rows), _CHUNK):
        session.add_all(
            [
                Entry(
                    journal_id=journal_id,
                    title=fields.title,
                    body=fields.body,
                    status=EntryStatus.published,
                    visibility=Visibility.standing,
                    occurred_precision=fields.occurred_precision,
                    occurred_start=fields.occurred_start,
                )
                for fields in rows[start : start + _CHUNK]
            ]
        )
        session.commit()


@dataclass(frozen=True)
class LargeJournal:
    """A seeded journal plus the two people who read it differently."""

    journal_id: str
    journaler_id: str
    #: Holds a grant AND membership in the journal's default audience, so `visible_entry_filter`
    #: runs its expensive branch (four correlated EXISTS subqueries) rather than the journaler's
    #: single one. Measuring the cheap branch would flatter every number here.
    viewer_id: str


def _large_journal(session: Session, count: int) -> LargeJournal:
    """A journaler, a granted viewer in the default audience, and `count` published entries."""
    journaler = make_person(session, name="journaler")
    viewer = make_person(session, name="viewer")
    journal = make_journal(session, journaler, title="A long life")
    # Both legs of `visible_entry_filter`'s `in_default_audience` in one call: `default=True`
    # sets `journal.default_audience_id`, and the members list writes the viewer's
    # `AudienceMember` row. Membership without a grant (or a grant without membership) resolves
    # to invisible, so the `make_grant` below is not optional decoration.
    make_audience(session, journal, [viewer], name="Family", default=True)
    make_grant(session, journal, viewer, role=GrantRole.viewer)
    # The factories commit as they go, but commit again before seeding: `_seed_entries` commits
    # per chunk, so the journal, audience and grant rows must already be durable and visible to
    # the queries the budgets run afterwards.
    session.commit()

    # Read the ids out before seeding: `_seed_entries`'s commits expire these instances, and a
    # frozen `LargeJournal` should hold plain strings, not lazily-refreshing ORM attributes.
    journal_id, journaler_id, viewer_id = journal.id, journaler.id, viewer.id
    _seed_entries(session, journal_id, count)
    return LargeJournal(journal_id=journal_id, journaler_id=journaler_id, viewer_id=viewer_id)


def _median_seconds(operation: Callable[[], object]) -> tuple[float, object]:
    """Run `operation` `_SAMPLES` times; return the median elapsed time and the last result.

    Median, not mean: one scheduling stall on a contended runner skews a mean and is exactly the
    noise these bounds must survive.
    """
    elapsed: list[float] = []
    result: object = None
    for _ in range(_SAMPLES):
        started = time.perf_counter()
        result = operation()
        elapsed.append(time.perf_counter() - started)
    return statistics.median(elapsed), result


def test_the_seed_helper_is_deterministic() -> None:
    """Pins the shared-corpus contract Step 1 depends on: two calls, identical field values."""
    first = bulk_entry_fields(5)
    second = bulk_entry_fields(5)
    assert first == second


def test_the_seed_helper_stamps_rev_and_fills_the_search_index(db_session: Session) -> None:
    """The guard that stops every budget below from passing vacuously.

    An unstamped `rev` makes the pull budget measure an empty page; a trigger that never fired
    makes the search budget measure a miss. Both are checked directly here, once, rather than
    trusted by every test that follows.
    """
    journal = _large_journal(db_session, 10)

    revs = list(
        db_session.execute(
            sa.select(Entry.rev).where(Entry.journal_id == journal.journal_id)
        ).scalars()
    )
    assert len(revs) == 10
    assert all(rev > 0 for rev in revs)

    fts_count = db_session.execute(sa.text("SELECT count(*) FROM entry_fts")).scalar_one()
    assert fts_count == 10


def test_entry_list_first_page_stays_within_budget(db_session: Session) -> None:
    """The Journaler's own list, default ordering — the in-memory `occurred` sort at scale."""
    journal = _large_journal(db_session, _LARGE)

    occurred_seconds, occurred_page = _median_seconds(
        lambda: list_entries(db_session, journal.journaler_id, journal.journal_id)
    )
    written_seconds, written_page = _median_seconds(
        lambda: list_entries(db_session, journal.journaler_id, journal.journal_id, order="written")
    )

    assert len(occurred_page.items) == DEFAULT_PAGE_SIZE
    assert occurred_page.has_more is True
    assert len(written_page.items) == DEFAULT_PAGE_SIZE
    assert written_page.has_more is True
    logger.info(
        "entry list first page (%d entries): occurred=%.4fs written=%.4fs",
        _LARGE,
        occurred_seconds,
        written_seconds,
    )
    assert occurred_seconds < 0.50
    assert written_seconds < 0.50


def test_entry_list_first_page_stays_within_budget_for_a_viewer(db_session: Session) -> None:
    """The expensive visibility branch: grant + default-audience membership, four correlated
    EXISTS subqueries per candidate row."""
    journal = _large_journal(db_session, _LARGE)

    seconds, page = _median_seconds(
        lambda: list_entries(db_session, journal.viewer_id, journal.journal_id)
    )

    assert len(page.items) == DEFAULT_PAGE_SIZE
    logger.info("entry list first page for a viewer (%d entries): %.4fs", _LARGE, seconds)
    assert seconds < 1.0


def test_search_stays_within_budget(db_session: Session) -> None:
    """FTS pass plus the unindexed literal `LIKE` fallback over 3,000 bodies.

    3,000 is under `LITERAL_BODY_SCAN_MAX_ENTRIES`, so this measures the ungated path: every
    title and body read. The bound is deliberately loose, for the reason in the module
    docstring; the gated path has its own test below.
    """
    journal = _large_journal(db_session, _LARGE)
    assert _LARGE <= search_service.LITERAL_BODY_SCAN_MAX_ENTRIES

    seconds, results = _median_seconds(lambda: search(db_session, journal.journaler_id, "quilt"))

    assert any(group.hits for group in results.groups)
    logger.info("search for 'quilt' (%d entries): %.4fs", _LARGE, seconds)
    assert seconds < 2.0


def test_gated_search_stays_within_budget(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The literal pass past its body-scan gate (`ENGINEERING-IMPROVEMENTS.md` item 11).

    The gate is lowered rather than seeding past it: 5,000+ entries would double this module's
    seeding cost to measure a path whose shape does not depend on where the threshold sits.
    """
    journal = _large_journal(db_session, _LARGE)
    monkeypatch.setattr(search_service, "LITERAL_BODY_SCAN_MAX_ENTRIES", 0)

    seconds, results = _median_seconds(lambda: search(db_session, journal.journaler_id, "quilt"))

    assert isinstance(results, SearchResults)
    assert any(group.hits for group in results.groups)
    logger.info("gated search for 'quilt' (%d entries): %.4fs", _LARGE, seconds)
    assert seconds < 2.0


def test_gated_search_finds_the_same_entries_on_the_bulk_corpus(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gate only gives up body matches that FTS cannot tokenize its way to, such as a
    fragment from the middle of a word. The bulk corpus contains none, so on it gated and
    ungated must agree hit for hit. A difference means the gate dropped a hit it was meant to
    keep.

    Uses the 250-entry journal, not 3,000. At 3,000, "quilt" matches more than
    `MAX_CANDIDATES` entries, and the two paths fill that cap differently. Ungated, entries
    that match only in the body take some of the 500 places, and older title hits get pushed
    out. Gated, the title scan has the cap to itself. The results then differ correctly, so
    an equality check would fail for the wrong reason.
    """
    journal = _large_journal(db_session, _SMALL)

    ungated = search(db_session, journal.journaler_id, "quilt")
    monkeypatch.setattr(search_service, "LITERAL_BODY_SCAN_MAX_ENTRIES", 0)
    gated = search(db_session, journal.journaler_id, "quilt")

    ungated_ids = [hit.entry.id for group in ungated.groups for hit in group.hits]
    assert ungated_ids
    assert [hit.entry.id for group in gated.groups for hit in group.hits] == ungated_ids


def test_sync_pull_first_page_stays_within_budget(db_session: Session) -> None:
    """`pull(cursor=0, limit=200)` — the protocol that already paged correctly, held to it."""
    journal = _large_journal(db_session, _LARGE)

    seconds, page = _median_seconds(
        lambda: pull(db_session, journal.journaler_id, cursor=0, limit=200)
    )

    assert len(page.entries) == 200
    assert page.has_more is True
    # Proves `rev` really got stamped, not just that the query returned 200 rows.
    assert page.new_cursor > 0
    logger.info("sync pull first page (%d entries): %.4fs", _LARGE, seconds)
    assert seconds < 1.0


def test_first_page_cost_is_flat_as_the_journal_grows(db_session: Session) -> None:
    """The assertion this module exists for.

    Two journals in one database, 250 entries and 3,000. A bounded list costs about the same to
    open either one; an unbounded one costs twelve times as much. The bound is 4x rather than
    something near 1x because at these absolute magnitudes the measurement noise is a large
    fraction of the signal — and the regression being guarded against is an order of magnitude,
    not a percentage.

    The absolute floor matters as much as the ratio: below it the ratio is measuring scheduler
    jitter between two sub-millisecond queries, so a large ratio there means nothing. Above it,
    the ratio is real.
    """
    small = _large_journal(db_session, _SMALL)
    large = _large_journal(db_session, _LARGE)

    small_seconds, small_page = _median_seconds(
        lambda: list_entries(db_session, small.journaler_id, small.journal_id)
    )
    large_seconds, large_page = _median_seconds(
        lambda: list_entries(db_session, large.journaler_id, large.journal_id)
    )

    assert len(small_page.items) == DEFAULT_PAGE_SIZE
    assert len(large_page.items) == DEFAULT_PAGE_SIZE
    logger.info(
        "first page: %d entries=%.4fs, %d entries=%.4fs (ratio %.2f)",
        _SMALL,
        small_seconds,
        _LARGE,
        large_seconds,
        large_seconds / small_seconds if small_seconds else float("inf"),
    )

    # `max(..., 0.25)` is the floor described above, not slack bolted onto the ratio.
    assert large_seconds <= max(small_seconds * 4, 0.25)
