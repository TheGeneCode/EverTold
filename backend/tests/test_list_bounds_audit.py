"""What pages and what does not, and why — `ENGINEERING-IMPROVEMENTS.md` item 5's audit.

A future session reading one of these list functions should not have to re-derive whether it
was overlooked or cleared. These tests fail if a paged list quietly loses its bound, and they
document (by naming them) the four lists that are bounded by construction.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from factories import (
    login_as,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    make_reaction,
    steward_client,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.models import (
    Entry,
    EntryStatus,
    GrantRole,
    Journal,
    Notification,
    Person,
    Prompt,
    PromptSource,
    Visibility,
)
from evertold.notifications import service as notifications_service
from evertold.paging import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE

# --- Prompt pile (list_all_prompts / GET /api/admin/journals/{id}/prompts) -----------------


def _bulk_prompts(
    session: Session,
    journal: Journal,
    n: int,
    *,
    source: PromptSource = PromptSource.custom,
    author_person_id: str | None = None,
    created_at: datetime | None = None,
    position: int | None = None,
) -> list[Prompt]:
    """`n` live pile prompts in one commit — the phase-1 `_bulk_entries` pattern applied here.

    `position` overrides the default per-row-incrementing custom position (`i`) with a single
    fixed value for every row — how the tie-among-custom-rows test below forces a tie that the
    default (each row getting its own position) never would.
    """
    prompts = [
        Prompt(
            journal_id=journal.id,
            source=source,
            template_text=f"question {i}",
            rendered_text=f"question {i}",
            author_person_id=author_person_id,
            position=(
                position if position is not None else (i if source is PromptSource.custom else 0)
            ),
            **({"created_at": created_at} if created_at is not None else {}),
        )
        for i in range(n)
    ]
    session.add_all(prompts)
    session.commit()
    return prompts


def test_admin_prompt_list_is_bounded_by_default(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma = make_person(app_db, name="Grandma")
    journal = make_journal(app_db, grandma)
    _bulk_prompts(app_db, journal, DEFAULT_PAGE_SIZE + 3)

    page = client.get(f"/api/admin/journals/{journal.id}/prompts").json()

    assert len(page["items"]) == DEFAULT_PAGE_SIZE
    assert page["has_more"] is True
    assert page["next_offset"] == DEFAULT_PAGE_SIZE


def test_admin_prompt_paging_preserves_the_custom_first_ordering(
    client: TestClient, app_db: Session
) -> None:
    """Also a regression guard for the missing `Prompt.id` tiebreak this phase added: the 20
    reservoir rows share `position == 0` and an identical forced `created_at`, so without the
    tiebreak an under-determined ORDER BY could duplicate or skip a row once paging spans more
    than one request (the same lesson phase 1 learned for entries)."""
    steward_client(client)
    grandma = make_person(app_db, name="Grandma")
    journal = make_journal(app_db, grandma)
    tied_at = datetime(2026, 1, 1, tzinfo=UTC)
    _bulk_prompts(app_db, journal, 5, source=PromptSource.custom)
    _bulk_prompts(app_db, journal, 20, source=PromptSource.reservoir, created_at=tied_at)

    base = f"/api/admin/journals/{journal.id}/prompts"
    walked: list[str] = []
    offset = 0
    while True:
        page = client.get(f"{base}?limit=4&offset={offset}").json()
        walked.extend(item["id"] for item in page["items"])
        if page["next_offset"] is None:
            break
        offset = page["next_offset"]

    whole = client.get(f"{base}?limit=500").json()

    assert len(walked) == len(set(walked)), "the same prompt appeared on more than one page"
    assert walked == [item["id"] for item in whole["items"]]


def test_admin_prompt_paging_preserves_ordering_for_a_tie_among_custom_rows(
    client: TestClient, app_db: Session
) -> None:
    """Same regression class as the reservoir tie test above, but for a tie *within* the
    custom group: same `position`, same forced `created_at`. The reservoir shape (position
    always 0 by default) was exercised; a tie among custom rows — which only happens when two
    are explicitly given the same position — was not, even though the same `order_by` and the
    same `Prompt.id` tiebreak governs both groups."""
    steward_client(client)
    grandma = make_person(app_db, name="Grandma")
    journal = make_journal(app_db, grandma)
    tied_at = datetime(2026, 1, 1, tzinfo=UTC)
    _bulk_prompts(app_db, journal, 20, source=PromptSource.custom, position=0, created_at=tied_at)

    base = f"/api/admin/journals/{journal.id}/prompts"
    walked: list[str] = []
    offset = 0
    while True:
        page = client.get(f"{base}?limit=4&offset={offset}").json()
        walked.extend(item["id"] for item in page["items"])
        if page["next_offset"] is None:
            break
        offset = page["next_offset"]

    whole = client.get(f"{base}?limit=500").json()

    assert len(walked) == len(set(walked)), "the same prompt appeared on more than one page"
    assert walked == [item["id"] for item in whole["items"]]


# --- Asks (list_asks / GET /api/asks) ------------------------------------------------------


def _bulk_asks(session: Session, journal: Journal, asker: Person, n: int) -> list[Prompt]:
    prompts = [
        Prompt(
            journal_id=journal.id,
            source=PromptSource.custom,
            template_text=f"ask {i}",
            rendered_text=f"ask {i}",
            author_person_id=asker.id,
            position=i,
        )
        for i in range(n)
    ]
    session.add_all(prompts)
    session.commit()
    return prompts


def test_ask_list_is_bounded_by_default(client: TestClient, app_db: Session) -> None:
    mary = make_person(app_db, name="Mary")
    ruth = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, mary)
    make_audience(app_db, journal, [ruth], name="family", default=True)
    make_grant(app_db, journal, ruth, role=GrantRole.viewer)
    _bulk_asks(app_db, journal, ruth, DEFAULT_PAGE_SIZE + 2)
    login_as(client, app_db, ruth)

    page = client.get("/api/asks").json()

    assert len(page["items"]) == DEFAULT_PAGE_SIZE
    assert page["has_more"] is True


def test_ask_paging_still_hides_an_answer_the_asker_may_not_read(
    client: TestClient, app_db: Session
) -> None:
    mary = make_person(app_db, name="Mary")
    ruth = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, mary)
    make_audience(app_db, journal, [ruth], name="family", default=True)
    make_grant(app_db, journal, ruth, role=GrantRole.viewer)
    asks = _bulk_asks(app_db, journal, ruth, 3)
    private_ask = asks[1]
    private_entry = make_entry(
        app_db,
        journal,
        status=EntryStatus.published,
        visibility=Visibility.private,
        title="secret-answer-title",
    )
    private_entry.answered_prompt_id = private_ask.id
    app_db.commit()
    login_as(client, app_db, ruth)

    base = "/api/asks"
    seen: dict[str, dict] = {}
    offset = 0
    while True:
        page = client.get(f"{base}?limit=1&offset={offset}").json()
        for item in page["items"]:
            seen[item["id"]] = item
        if page["next_offset"] is None:
            break
        offset = page["next_offset"]

    assert seen[private_ask.id]["answer_entry_id"] is None
    assert seen[private_ask.id]["answered"] is False
    assert "secret-answer-title" not in str(seen[private_ask.id])


def test_ask_list_evidence_row_never_leaks_into_items(client: TestClient, app_db: Session) -> None:
    """Pins the exact `limit + 1` mechanic `list_asks` depends on: one extra prompt is fetched
    purely as evidence for `has_more`, its answer is looked up right alongside the page's own
    asks (per the module docstring), and it must never itself appear in `items`. The
    default-page-size test above covers the general bound; this uses a small, explicit limit to
    check the boundary at the exact row, not just the count."""
    mary = make_person(app_db, name="Mary")
    ruth = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, mary)
    make_audience(app_db, journal, [ruth], name="family", default=True)
    make_grant(app_db, journal, ruth, role=GrantRole.viewer)
    _bulk_asks(app_db, journal, ruth, 6)
    login_as(client, app_db, ruth)

    first = client.get("/api/asks?limit=5").json()
    second = client.get("/api/asks?limit=5&offset=5").json()

    assert len(first["items"]) == 5
    assert first["has_more"] is True
    assert len({item["id"] for item in first["items"]}) == 5
    assert len(second["items"]) == 1
    assert second["has_more"] is False


# --- Notifications (list_for / GET /api/notifications) -------------------------------------


@dataclass
class NotifySetup:
    """`person` is the recipient: journaler of `own_journal` (so a question landing there is an
    `asked` notification for them) and a granted viewer of `other_journal` (so a published entry
    there is an `answered` notification for them)."""

    person: Person
    own_journal: Journal
    other_journal: Journal


def _notify_setup(session: Session) -> NotifySetup:
    person = make_person(session, name="Person")
    someone_else = make_person(session, name="Someone Else")
    own_journal = make_journal(session, person, title="Person's journal")
    other_journal = make_journal(session, someone_else, title="Someone Else's journal")
    make_audience(session, other_journal, [person], name="family", default=True)
    make_grant(session, other_journal, person, role=GrantRole.viewer)
    return NotifySetup(person=person, own_journal=own_journal, other_journal=other_journal)


def _make_answered(
    session: Session, setup: NotifySetup, *, title: str, created_at: datetime
) -> Notification:
    entry = make_entry(session, setup.other_journal, title=title)
    notification = Notification(
        person_id=setup.person.id,
        kind=notifications_service.KIND_ANSWERED,
        payload={"entry_id": entry.id, "journal_id": setup.other_journal.id},
        created_at=created_at,
    )
    session.add(notification)
    session.commit()
    return notification


def _make_asked(
    session: Session, setup: NotifySetup, *, text: str, created_at: datetime
) -> Notification:
    prompt = Prompt(
        journal_id=setup.own_journal.id,
        source=PromptSource.custom,
        template_text=text,
        rendered_text=text,
    )
    session.add(prompt)
    session.flush()
    notification = Notification(
        person_id=setup.person.id,
        kind=notifications_service.KIND_ASKED,
        payload={"prompt_id": prompt.id, "journal_id": setup.own_journal.id},
        created_at=created_at,
    )
    session.add(notification)
    session.commit()
    return notification


def test_notification_page_merges_both_arms_before_trimming(
    client: TestClient, app_db: Session
) -> None:
    setup = _notify_setup(app_db)
    now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    # Interleaved newest-to-oldest: asked(2) answered(2) asked(1) answered(1) asked(0) answered(0).
    for i in range(3):
        at = now + timedelta(minutes=2 * i)
        _make_answered(app_db, setup, title=f"answered {i}", created_at=at)
        _make_asked(app_db, setup, text=f"asked {i}", created_at=at + timedelta(minutes=1))
    login_as(client, app_db, setup.person)

    page = client.get("/api/notifications?limit=4").json()

    assert len(page["items"]) == 4
    assert page["has_more"] is True
    kinds = {item["kind"] for item in page["items"]}
    assert kinds == {"answered", "asked"}, "a single-arm page means the merge trimmed too early"


def test_notification_second_page_continues_the_merged_order(
    client: TestClient, app_db: Session
) -> None:
    setup = _notify_setup(app_db)
    now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    for i in range(3):
        at = now + timedelta(minutes=2 * i)
        _make_answered(app_db, setup, title=f"answered {i}", created_at=at)
        _make_asked(app_db, setup, text=f"asked {i}", created_at=at + timedelta(minutes=1))
    login_as(client, app_db, setup.person)

    first = client.get("/api/notifications?limit=4").json()
    second = client.get("/api/notifications?limit=4&offset=4").json()

    assert len(second["items"]) == 2
    assert second["has_more"] is False
    first_ids = {item["id"] for item in first["items"]}
    second_ids = {item["id"] for item in second["items"]}
    assert first_ids.isdisjoint(second_ids)
    assert len(first_ids | second_ids) == 6


def test_notification_arm_cap_covers_a_lopsided_page(client: TestClient, app_db: Session) -> None:
    setup = _notify_setup(app_db)
    now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    # 10 answered, all newer than the single asked row.
    for i in range(10):
        _make_answered(
            app_db, setup, title=f"answered {i}", created_at=now + timedelta(minutes=10 - i)
        )
    _make_asked(app_db, setup, text="the old one", created_at=now)
    login_as(client, app_db, setup.person)

    page = client.get("/api/notifications?limit=5").json()

    assert len(page["items"]) == 5
    assert all(item["kind"] == "answered" for item in page["items"])


def test_notification_limit_above_the_cap_is_rejected(client: TestClient, app_db: Session) -> None:
    setup = _notify_setup(app_db)
    login_as(client, app_db, setup.person)

    response = client.get(f"/api/notifications?limit={MAX_PAGE_SIZE + 1}")

    assert response.status_code == 422


def test_notification_arm_cap_covers_an_asked_heavy_lopsided_page(
    client: TestClient, app_db: Session
) -> None:
    """The mirror of `test_notification_arm_cap_covers_a_lopsided_page` above, with the arms
    swapped: 10 `asked` rows all newer than a single much-older `answered` row. The handoff
    flagged that the existing test only exercises the answered-heavy direction; `_answered_views`
    and `_asked_views` are different query builders (one composes `visible_entry_filter`, one
    does not — see the module's own "do not tidy" comment), so a cap regression in one does not
    guarantee the same regression in the other."""
    setup = _notify_setup(app_db)
    now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    for i in range(10):
        _make_asked(app_db, setup, text=f"asked {i}", created_at=now + timedelta(minutes=10 - i))
    _make_answered(app_db, setup, title="the old one", created_at=now)
    login_as(client, app_db, setup.person)

    page = client.get("/api/notifications?limit=5").json()

    assert len(page["items"]) == 5
    assert all(item["kind"] == "asked" for item in page["items"])


def test_notification_arm_cap_covers_a_lopsided_arm_interleaved_within_the_window(
    client: TestClient, app_db: Session
) -> None:
    """The existing lopsided tests have one arm supply the page's *entire* content. This shapes
    the excess differently: the asked arm holds more rows than the cap, but its extra rows
    interleave with the answered arm's rows inside the page window rather than sitting past it
    — the "lopsided arm's excess sits within the page window" gap the handoff named."""
    setup = _notify_setup(app_db)
    now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    for i, minutes in enumerate([100, 90, 80, 70, 60, 50, 40, 30, 20, 10]):
        _make_asked(app_db, setup, text=f"asked {i}", created_at=now + timedelta(minutes=minutes))
    for i, minutes in enumerate([95, 65, 15]):
        _make_answered(
            app_db, setup, title=f"answered {i}", created_at=now + timedelta(minutes=minutes)
        )
    login_as(client, app_db, setup.person)

    page = client.get("/api/notifications?limit=6").json()

    # Full merged order by minute offset, descending: 100(asked) 95(answered) 90(asked)
    # 80(asked) 70(asked) 65(answered) 60(asked) 50(asked) 40(asked) 15(answered). Top 6:
    assert [item["kind"] for item in page["items"]] == [
        "asked",
        "answered",
        "asked",
        "asked",
        "asked",
        "answered",
    ]
    assert page["has_more"] is True


def test_unread_count_and_mark_all_read_walk_every_page(app_db: Session) -> None:
    """`unread_count`/`mark_all_read` go through `_all_views`, which walks `list_for` one
    `MAX_PAGE_SIZE` page at a time until `next_offset` is `None`. Every other test in this file
    uses small counts that fit on a single page; this pins that the walk actually covers a
    second page rather than silently stopping after the first."""
    setup = _notify_setup(app_db)
    now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    total = MAX_PAGE_SIZE + 1
    entries = [
        Entry(
            journal_id=setup.other_journal.id,
            status=EntryStatus.published,
            visibility=Visibility.standing,
            title=f"entry {i}",
            body="hello",
        )
        for i in range(total)
    ]
    app_db.add_all(entries)
    app_db.flush()
    rows = [
        Notification(
            person_id=setup.person.id,
            kind=notifications_service.KIND_ANSWERED,
            payload={"entry_id": entry.id, "journal_id": setup.other_journal.id},
            created_at=now - timedelta(seconds=i),
        )
        for i, entry in enumerate(entries)
    ]
    app_db.add_all(rows)
    app_db.commit()

    assert notifications_service.unread_count(app_db, setup.person.id) == total

    marked = notifications_service.mark_all_read(app_db, setup.person.id)

    assert marked == total
    assert notifications_service.unread_count(app_db, setup.person.id) == 0


# --- Deliberately unbounded lists (bounded by construction, not by paging) -----------------


def test_admin_people_list_is_deliberately_unbounded(client: TestClient, app_db: Session) -> None:
    """Pins the audit's "family-size bound" conclusion so a `limit`/`offset` accidentally added
    to this route later is a visible, deliberate change to this test, not a silent shape change."""
    steward_client(client)
    for i in range(11):
        make_person(app_db, name=f"Person {i}")

    response = client.get("/api/admin/people")

    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list)
    assert len(body) == 12  # the steward plus the 11 just created


def test_entry_reactions_list_is_deliberately_unbounded(
    client: TestClient, app_db: Session
) -> None:
    mary = make_person(app_db, name="Mary")
    journal = make_journal(app_db, mary)
    entry = make_entry(app_db, journal)
    readers = [make_person(app_db, name=f"Reader {i}") for i in range(4)]
    make_audience(app_db, journal, readers, name="family", default=True)
    for reader in readers:
        make_grant(app_db, journal, reader, role=GrantRole.viewer)
        make_reaction(app_db, entry, reader, emoji="❤️")
    login_as(client, app_db, mary)

    response = client.get(f"/api/entries/{entry.id}/reactions")

    assert response.status_code == 200
    body = response.json()
    assert isinstance(body, list)
    assert len(body) == 4
