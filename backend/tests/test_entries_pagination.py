"""Pagination for `GET /journals/{journal_id}/entries`: bounds, envelope facts, and the
one invariant that matters more than either — a page never widens what the caller may see.
"""

from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from factories import login_as, make_audience, make_entry, make_grant, make_journal, make_person
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.journals import service
from evertold.journals.service import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from evertold.models import Entry, EntryStatus, Journal, Person, Visibility


@dataclass
class Fixture:
    journaler: Person
    journal: Journal


@pytest.fixture
def owned(client: TestClient, app_db: Session) -> Fixture:
    """A journaler signed in on `client`, with one journal."""
    journaler = make_person(app_db, name="journaler")
    journal = make_journal(app_db, journaler)
    login_as(client, app_db, journaler)
    return Fixture(journaler=journaler, journal=journal)


def _bulk_entries(session: Session, journal: Journal, n: int) -> list[Entry]:
    """`n` published, standing entries in one commit — the shape most of these tests need,
    without the per-row commit cost of calling `make_entry` in a loop."""
    entries = [
        Entry(
            journal_id=journal.id,
            status=EntryStatus.published,
            visibility=Visibility.standing,
            body=f"entry {i}",
        )
        for i in range(n)
    ]
    session.add_all(entries)
    session.commit()
    return entries


def test_default_page_is_bounded_at_the_default_size(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    _bulk_entries(app_db, owned.journal, DEFAULT_PAGE_SIZE + 5)

    page = client.get(f"/api/journals/{owned.journal.id}/entries").json()

    assert len(page["items"]) == DEFAULT_PAGE_SIZE
    assert page["has_more"] is True
    assert page["next_offset"] == DEFAULT_PAGE_SIZE


def test_second_page_returns_the_remainder_and_stops(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    _bulk_entries(app_db, owned.journal, DEFAULT_PAGE_SIZE + 5)

    page = client.get(f"/api/journals/{owned.journal.id}/entries?offset={DEFAULT_PAGE_SIZE}").json()

    assert len(page["items"]) == 5
    assert page["has_more"] is False
    assert page["next_offset"] is None


def test_pages_partition_the_journal_with_no_gap_or_overlap(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    _bulk_entries(app_db, owned.journal, 25)

    base = f"/api/journals/{owned.journal.id}/entries"
    walked: list[str] = []
    offset = 0
    while True:
        page = client.get(f"{base}?limit=10&offset={offset}").json()
        walked.extend(item["id"] for item in page["items"])
        if page["next_offset"] is None:
            break
        offset = page["next_offset"]

    whole = client.get(f"{base}?limit=500").json()

    assert walked == [item["id"] for item in whole["items"]]


def test_exact_page_boundary_reports_no_more(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    _bulk_entries(app_db, owned.journal, 10)

    page = client.get(f"/api/journals/{owned.journal.id}/entries?limit=10").json()

    assert len(page["items"]) == 10
    assert page["has_more"] is False
    assert page["next_offset"] is None


def test_empty_journal_returns_an_empty_page(client: TestClient, owned: Fixture) -> None:
    page = client.get(f"/api/journals/{owned.journal.id}/entries").json()

    assert page["items"] == []
    assert page["has_more"] is False
    assert page["next_offset"] is None


def test_limit_above_the_cap_is_rejected(client: TestClient, owned: Fixture) -> None:
    response = client.get(f"/api/journals/{owned.journal.id}/entries?limit={MAX_PAGE_SIZE + 1}")

    assert response.status_code == 422


def test_limit_below_one_is_rejected(client: TestClient, owned: Fixture) -> None:
    assert client.get(f"/api/journals/{owned.journal.id}/entries?limit=0").status_code == 422
    assert client.get(f"/api/journals/{owned.journal.id}/entries?limit=-1").status_code == 422


def test_negative_offset_is_rejected(client: TestClient, owned: Fixture) -> None:
    response = client.get(f"/api/journals/{owned.journal.id}/entries?offset=-1")

    assert response.status_code == 422


def test_offset_past_the_end_returns_an_empty_final_page(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    _bulk_entries(app_db, owned.journal, 5)

    page = client.get(f"/api/journals/{owned.journal.id}/entries?offset=1000").json()

    assert page["items"] == []
    assert page["has_more"] is False
    assert page["next_offset"] is None


def test_paging_never_widens_visibility(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Walking every page as a Viewer must never surface a draft or private entry, at any
    offset — a page is a window onto `visible_entry_filter`, not a way around it."""
    viewer = make_person(app_db, name="viewer")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="family", default=True)

    published = [make_entry(app_db, owned.journal, body=f"published {i}") for i in range(3)]
    for i in range(3):
        make_entry(app_db, owned.journal, status=EntryStatus.draft, body=f"draft {i}")
    for i in range(3):
        make_entry(
            app_db,
            owned.journal,
            status=EntryStatus.published,
            visibility=Visibility.private,
            body=f"private {i}",
        )

    login_as(client, app_db, viewer)

    base = f"/api/journals/{owned.journal.id}/entries"
    seen: set[str] = set()
    offset = 0
    while True:
        page = client.get(f"{base}?limit=1&offset={offset}").json()
        seen.update(item["id"] for item in page["items"])
        if page["next_offset"] is None:
            break
        offset = page["next_offset"]

    assert seen == {entry.id for entry in published}


def test_service_clamps_an_absurd_limit_instead_of_raising(app_db: Session, owned: Fixture) -> None:
    _bulk_entries(app_db, owned.journal, MAX_PAGE_SIZE + 5)

    page = service.list_entries(app_db, owned.journaler.id, owned.journal.id, limit=10_000)

    assert len(page.items) == MAX_PAGE_SIZE
    assert page.has_more is True
    assert page.next_offset == MAX_PAGE_SIZE


def test_service_clamps_a_zero_or_negative_limit_up_to_one(app_db: Session, owned: Fixture) -> None:
    """The router rejects limit<1 with a 422; a direct caller (sync/jobs/tests) bypasses that
    and must still get a sane one-item page, not a crash or an empty page from a bad slice."""
    _bulk_entries(app_db, owned.journal, 3)

    for bad_limit in (0, -1, -500):
        page = service.list_entries(app_db, owned.journaler.id, owned.journal.id, limit=bad_limit)
        assert len(page.items) == 1
        assert page.has_more is True
        assert page.next_offset == 1


def test_service_clamps_a_negative_offset_to_zero(app_db: Session, owned: Fixture) -> None:
    _bulk_entries(app_db, owned.journal, 3)

    zero = service.list_entries(app_db, owned.journaler.id, owned.journal.id, offset=0)
    negative = service.list_entries(app_db, owned.journaler.id, owned.journal.id, offset=-100)

    assert [e.id for e in negative.items] == [e.id for e in zero.items]
    assert negative.has_more == zero.has_more
    assert negative.next_offset == zero.next_offset


def test_single_entry_journal_at_the_smallest_boundary(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    only = _bulk_entries(app_db, owned.journal, 1)

    page = client.get(f"/api/journals/{owned.journal.id}/entries?limit=1").json()

    assert [item["id"] for item in page["items"]] == [only[0].id]
    assert page["has_more"] is False
    assert page["next_offset"] is None


def test_offset_exactly_at_total_count_returns_an_empty_final_page(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Distinct from an offset far past the end: this is the exact boundary where the last
    real row and the first past-the-end offset meet."""
    _bulk_entries(app_db, owned.journal, 5)

    page = client.get(f"/api/journals/{owned.journal.id}/entries?offset=5").json()

    assert page["items"] == []
    assert page["has_more"] is False
    assert page["next_offset"] is None


def test_nonexistent_journal_404s_regardless_of_limit_and_offset(
    client: TestClient, owned: Fixture
) -> None:
    for query in ("", "?limit=5&offset=0", "?limit=1", "?offset=999"):
        response = client.get(f"/api/journals/does-not-exist/entries{query}")
        assert response.status_code == 404


def test_paging_never_mixes_visible_and_hidden_within_a_single_page(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """`test_paging_never_widens_visibility` above only checks the *union* across pages walked
    at limit=1, which cannot tell "the filter works" from "the filter leaks and it happens not
    to matter with one item per page." With limit=3 over 9 entries, a single page could contain
    a mix if the predicate were bypassed or applied after LIMIT instead of before it."""
    viewer = make_person(app_db, name="viewer2")
    make_grant(app_db, owned.journal, viewer)
    make_audience(app_db, owned.journal, [viewer], name="family2", default=True)

    published = {make_entry(app_db, owned.journal, body=f"pub {i}").id for i in range(3)}
    for i in range(3):
        make_entry(app_db, owned.journal, status=EntryStatus.draft, body=f"draft {i}")
    for i in range(3):
        make_entry(
            app_db,
            owned.journal,
            status=EntryStatus.published,
            visibility=Visibility.private,
            body=f"private {i}",
        )

    login_as(client, app_db, viewer)

    base = f"/api/journals/{owned.journal.id}/entries"
    offset = 0
    seen: set[str] = set()
    while True:
        page = client.get(f"{base}?limit=3&offset={offset}").json()
        page_ids = {item["id"] for item in page["items"]}
        assert page_ids <= published, f"page at offset={offset} leaked a hidden entry: {page_ids}"
        seen.update(page_ids)
        if page["next_offset"] is None:
            break
        offset = page["next_offset"]

    assert seen == published


def test_default_order_ties_get_a_stable_tiebreak_across_pages(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Regression for a missing final tiebreak on the default ("occurred") order: entries with
    no `occurred_start` (undated — the common bulk-import case) that also share an identical
    `created_at` used to fall through to no tiebreak at all, unlike the `written` branch, which
    explicitly adds `Entry.id.desc()` for exactly this reason. An under-determined ORDER BY can
    duplicate or skip a row once paging spans more than one query. Force the tie directly
    (rather than relying on wall-clock timing) so the test doesn't depend on how fast entries
    happen to be inserted."""
    tied_at = datetime(2026, 1, 1, tzinfo=UTC)
    entries = [
        Entry(
            journal_id=owned.journal.id,
            status=EntryStatus.published,
            visibility=Visibility.standing,
            body=f"tied {i}",
            created_at=tied_at,
        )
        for i in range(12)
    ]
    app_db.add_all(entries)
    app_db.commit()
    all_ids = {e.id for e in entries}

    base = f"/api/journals/{owned.journal.id}/entries"
    walked: list[str] = []
    offset = 0
    while True:
        page = client.get(f"{base}?limit=5&offset={offset}").json()
        walked.extend(item["id"] for item in page["items"])
        if page["next_offset"] is None:
            break
        offset = page["next_offset"]

    assert len(walked) == len(all_ids), "paging over fully-tied rows lost or duplicated a row"
    assert set(walked) == all_ids
    assert len(set(walked)) == len(walked), "the same id appeared on more than one page"


def test_written_order_ties_get_a_stable_tiebreak_across_pages(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    """Same forced-tie regression as above, for the `written` branch, which already had the
    `Entry.id.desc()` tiebreak — a sanity check that the pattern actually works when present."""
    tied_at = datetime(2026, 1, 1, tzinfo=UTC)
    entries = [
        Entry(
            journal_id=owned.journal.id,
            status=EntryStatus.published,
            visibility=Visibility.standing,
            body=f"tied {i}",
            created_at=tied_at,
        )
        for i in range(12)
    ]
    app_db.add_all(entries)
    app_db.commit()
    all_ids = {e.id for e in entries}

    base = f"/api/journals/{owned.journal.id}/entries"
    walked: list[str] = []
    offset = 0
    while True:
        page = client.get(f"{base}?order=written&limit=5&offset={offset}").json()
        walked.extend(item["id"] for item in page["items"])
        if page["next_offset"] is None:
            break
        offset = page["next_offset"]

    assert len(walked) == len(all_ids)
    assert set(walked) == all_ids
    assert len(set(walked)) == len(walked)


def test_written_order_paging_matches_unpaged_order(
    client: TestClient, app_db: Session, owned: Fixture
) -> None:
    _bulk_entries(app_db, owned.journal, 15)

    walked: list[str] = []
    offset = 0
    while True:
        page = client.get(
            f"/api/journals/{owned.journal.id}/entries?order=written&limit=5&offset={offset}"
        ).json()
        walked.extend(item["id"] for item in page["items"])
        if page["next_offset"] is None:
            break
        offset = page["next_offset"]

    whole = client.get(f"/api/journals/{owned.journal.id}/entries?order=written&limit=500").json()

    assert walked == [item["id"] for item in whole["items"][:15]]
