"""`mail/digest.py`: window math and the no-leak assembly the weekly digest is built on.

`assemble` composes `visible_entry_filter` exactly like every other read path, so most of this
mirrors `test_mail_context.py`'s answered-notice coverage of the same predicate. The window and
week-key tests are pure functions and need no database at all.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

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

from evertold.mail.digest import assemble, week_key, window_for
from evertold.models import Entry, EntryStatus, Grant, Journal, Person, Visibility, utcnow


def _set_updated_at(session: Session, entry: Entry, when: datetime) -> None:
    """A direct `UPDATE`, not an ORM assignment: the `before_flush` sync-stamping listener
    (`sync/revision.py::stamp_sync_columns`) overwrites `updated_at` to the real clock on every
    flush of a dirty row, so an ORM-level `entry.updated_at = when` would be clobbered before
    the test ever reads it back."""
    session.execute(sa.update(Entry).where(Entry.id == entry.id).values(updated_at=when))
    session.commit()
    session.expire_all()


def _viewer_setup(session: Session) -> tuple[Person, Person, Journal]:
    """Mary writes; Ruth holds a grant and sits in the default audience."""
    mary = make_person(session, name="Mary")
    ruth = make_person(session, name="Ruth")
    journal = make_journal(session, mary)
    make_audience(session, journal, [ruth], default=True)
    make_grant(session, journal, ruth)
    return mary, ruth, journal


# --- window_for / week_key: pure functions -------------------------------------------------


def test_window_is_the_seven_days_before_the_moment() -> None:
    now_local = datetime(2026, 8, 5, 10, 0, tzinfo=UTC)  # Wednesday

    since, until = window_for(now_local, weekday=6, hour=8)

    assert until == datetime(2026, 8, 2, 8, 0, tzinfo=UTC)  # Sunday
    assert since == datetime(2026, 7, 26, 8, 0, tzinfo=UTC)  # the Sunday before


def test_week_key_uses_the_iso_year() -> None:
    # 2018-12-31 is a Monday, so it falls in ISO week 1 of 2019 — using `.year` here would
    # collide it with the actual week 1 of 2018 and silently drop a digest.
    moment = datetime(2018, 12, 31, 8, 0, tzinfo=UTC)

    assert week_key(moment) == "2019-W01"


def test_window_for_at_the_weekday_and_hour_floor() -> None:
    """`weekday=0` (Monday) and `hour=0` (midnight) are the lowest values `config.py` accepts
    for each — the default pure-function test above only exercises the defaults (6, 8)."""
    now_local = datetime(2026, 8, 5, 10, 0, tzinfo=UTC)  # Wednesday

    since, until = window_for(now_local, weekday=0, hour=0)

    assert until == datetime(2026, 8, 3, 0, 0, tzinfo=UTC)  # the Monday just past
    assert since == datetime(2026, 7, 27, 0, 0, tzinfo=UTC)


def test_window_for_lands_exactly_on_the_moment() -> None:
    """`now_local` equal to this week's moment is not "not yet" — `days_back` must resolve to
    0, not wrap around to a week early."""
    now_local = datetime(2026, 8, 2, 8, 0, tzinfo=UTC)  # Sunday, the moment itself

    since, until = window_for(now_local, weekday=6, hour=8)

    assert until == now_local
    assert since == now_local - timedelta(days=7)


def test_window_for_spans_a_dst_spring_forward_in_a_real_zone() -> None:
    """Only UTC and Pacific/Auckland (no exercised DST boundary) are covered elsewhere — this
    is the "since/until around a DST transition" gap the phase-5 handoff flags as untested.

    `since_local = until_local - timedelta(days=7)` is wall-clock arithmetic on an aware
    datetime (the naive fields shift, `tzinfo` is reattached unchanged) — it does NOT
    reinterpret the result against the zone's offset rules. That is exactly the desired
    behaviour for a "same local hour, one week back" window: `since_local` and `until_local`
    both read 08:00 even though the US Eastern clock sprang forward an hour on 2026-03-08.
    The UTC gap between them is therefore 167 hours, not the usual 168.
    """
    tz = ZoneInfo("America/New_York")
    now_local = datetime(2026, 3, 11, 10, 0, tzinfo=tz)  # Wednesday, after the spring-forward

    since_local, until_local = window_for(now_local, weekday=6, hour=8)

    assert since_local == datetime(2026, 3, 1, 8, 0, tzinfo=tz)
    assert until_local == datetime(2026, 3, 8, 8, 0, tzinfo=tz)
    assert since_local.utcoffset() == timedelta(hours=-5)  # EST, pre-transition
    assert until_local.utcoffset() == timedelta(hours=-4)  # EDT, post-transition
    assert until_local.astimezone(UTC) - since_local.astimezone(UTC) == timedelta(hours=167)


# --- assemble: the window -------------------------------------------------------------------


def test_window_is_half_open(db_session: Session) -> None:
    _, ruth, journal = _viewer_setup(db_session)
    at_since = make_entry(db_session, journal, title="At since")
    at_until = make_entry(db_session, journal, title="At until")
    since = utcnow()
    until = since + timedelta(days=7)
    _set_updated_at(db_session, at_since, since)
    _set_updated_at(db_session, at_until, until)

    items = assemble(db_session, ruth.id, since=since, until=until)

    assert [item.entry_id for item in items] == [at_until.id]


def test_assemble_returns_empty_outside_the_window(db_session: Session) -> None:
    _, ruth, journal = _viewer_setup(db_session)
    entry = make_entry(db_session, journal, title="Old")
    _set_updated_at(db_session, entry, utcnow() - timedelta(days=14))

    items = assemble(db_session, ruth.id, since=utcnow() - timedelta(days=7), until=utcnow())

    assert items == []


# --- assemble: visibility -------------------------------------------------------------------


def test_assemble_returns_only_visible_entries(db_session: Session) -> None:
    _, ruth, journal = _viewer_setup(db_session)
    visible = make_entry(db_session, journal, title="Visible")
    make_entry(db_session, journal, title="Private", visibility=Visibility.private)
    other_journaler = make_person(db_session, name="Nora")
    other_journal = make_journal(db_session, other_journaler, title="Nora's journal")
    make_entry(db_session, other_journal, title="No grant on this one")

    items = assemble(
        db_session, ruth.id, since=utcnow() - timedelta(days=1), until=utcnow() + timedelta(days=1)
    )

    assert [item.entry_id for item in items] == [visible.id]


def test_assemble_excludes_drafts(db_session: Session) -> None:
    _, ruth, journal = _viewer_setup(db_session)
    published = make_entry(db_session, journal, title="Published")
    make_entry(db_session, journal, title="Draft", status=EntryStatus.draft)

    items = assemble(
        db_session, ruth.id, since=utcnow() - timedelta(days=1), until=utcnow() + timedelta(days=1)
    )

    assert [item.entry_id for item in items] == [published.id]


def test_assemble_excludes_trashed_entries(db_session: Session) -> None:
    _, ruth, journal = _viewer_setup(db_session)
    entry = make_entry(db_session, journal, title="Trashed")
    entry.deleted_at = utcnow()
    db_session.commit()

    items = assemble(
        db_session, ruth.id, since=utcnow() - timedelta(days=1), until=utcnow() + timedelta(days=1)
    )

    assert items == []


def test_assemble_excludes_the_readers_own_journal(db_session: Session) -> None:
    """A Journaler who also holds a grant on a sibling's journal must not be digested their
    own writing."""
    ruth = make_person(db_session, name="Ruth")
    mary = make_person(db_session, name="Mary")
    ruth_journal = make_journal(db_session, ruth, title="Ruth's journal")
    make_entry(db_session, ruth_journal, title="Ruth's own entry")
    mary_journal = make_journal(db_session, mary, title="Mary's journal")
    make_audience(db_session, mary_journal, [ruth], default=True)
    make_grant(db_session, mary_journal, ruth)
    sibling_entry = make_entry(db_session, mary_journal, title="Mary's entry")

    items = assemble(
        db_session, ruth.id, since=utcnow() - timedelta(days=1), until=utcnow() + timedelta(days=1)
    )

    assert [item.entry_id for item in items] == [sibling_entry.id]


def test_assemble_respects_a_revoked_grant(db_session: Session) -> None:
    _, ruth, journal = _viewer_setup(db_session)
    make_entry(db_session, journal, title="Published")
    grant = db_session.get(Grant, {"journal_id": journal.id, "person_id": ruth.id})
    assert grant is not None
    db_session.delete(grant)
    db_session.commit()

    items = assemble(
        db_session, ruth.id, since=utcnow() - timedelta(days=1), until=utcnow() + timedelta(days=1)
    )

    assert items == []


def test_assemble_includes_a_directly_shared_entry(db_session: Session) -> None:
    mary = make_person(db_session, name="Mary")
    ruth = make_person(db_session, name="Ruth")
    journal = make_journal(db_session, mary)
    make_grant(db_session, journal, ruth)
    entry = make_entry(db_session, journal, title="Shared", visibility=Visibility.custom)
    share_entry(db_session, entry, person=ruth)

    items = assemble(
        db_session, ruth.id, since=utcnow() - timedelta(days=1), until=utcnow() + timedelta(days=1)
    )

    assert [item.entry_id for item in items] == [entry.id]


# --- assemble: ordering and the cap ---------------------------------------------------------


def test_assemble_orders_newest_first(db_session: Session) -> None:
    _, ruth, journal = _viewer_setup(db_session)
    first = make_entry(db_session, journal, title="First")
    second = make_entry(db_session, journal, title="Second")
    third = make_entry(db_session, journal, title="Third")
    base = utcnow()
    _set_updated_at(db_session, first, base)
    _set_updated_at(db_session, second, base + timedelta(minutes=1))
    _set_updated_at(db_session, third, base + timedelta(minutes=2))

    items = assemble(
        db_session, ruth.id, since=base - timedelta(days=1), until=base + timedelta(days=1)
    )

    assert [item.entry_id for item in items] == [third.id, second.id, first.id]


def test_assemble_caps_at_the_limit(db_session: Session) -> None:
    _, ruth, journal = _viewer_setup(db_session)
    base = utcnow()
    entries = []
    for i in range(40):
        entry = make_entry(db_session, journal, title=f"Entry {i}")
        _set_updated_at(db_session, entry, base + timedelta(minutes=i))
        entries.append(entry)

    items = assemble(
        db_session,
        ruth.id,
        since=base - timedelta(days=1),
        until=base + timedelta(days=1),
        limit=25,
    )

    assert len(items) == 25
    assert [item.entry_id for item in items] == [e.id for e in reversed(entries[-25:])]


def test_assemble_at_the_minimum_limit_returns_exactly_one(db_session: Session) -> None:
    """`digest_max_items`'s floor is 1 (`config.py: ge=1`) — the existing cap test only
    exercises 25."""
    _, ruth, journal = _viewer_setup(db_session)
    older = make_entry(db_session, journal, title="Older")
    newer = make_entry(db_session, journal, title="Newer")
    base = utcnow()
    _set_updated_at(db_session, older, base)
    _set_updated_at(db_session, newer, base + timedelta(minutes=1))

    items = assemble(
        db_session,
        ruth.id,
        since=base - timedelta(days=1),
        until=base + timedelta(days=1),
        limit=1,
    )

    assert [item.entry_id for item in items] == [newer.id]


def test_assemble_cap_does_not_hide_a_visible_entry_behind_the_readers_own_posts(
    db_session: Session,
) -> None:
    """The own-journal exclusion runs as a Python post-pass, so the cap must apply *after* it.
    If the cap were applied in SQL first, a Journaler who also reads a sibling's journal could
    have their own newest posts fill the capped page and push a genuinely visible sibling entry
    off it entirely — silently violating the never-empty rule. `assemble` fetches the whole
    window and trims after filtering (see its docstring/comment) precisely to avoid this."""
    ruth = make_person(db_session, name="Ruth")
    mary = make_person(db_session, name="Mary")
    ruth_journal = make_journal(db_session, ruth, title="Ruth's journal")
    mary_journal = make_journal(db_session, mary, title="Mary's journal")
    make_audience(db_session, mary_journal, [ruth], default=True)
    make_grant(db_session, mary_journal, ruth)

    base = utcnow()
    visible_but_older = make_entry(db_session, mary_journal, title="Mary's entry")
    _set_updated_at(db_session, visible_but_older, base)
    own_1 = make_entry(db_session, ruth_journal, title="Ruth's own entry 1")
    _set_updated_at(db_session, own_1, base + timedelta(minutes=1))
    own_2 = make_entry(db_session, ruth_journal, title="Ruth's own entry 2")
    _set_updated_at(db_session, own_2, base + timedelta(minutes=2))

    # A LIMIT-2 page of raw rows would be Ruth's two own entries alone (both newer than
    # Mary's) — if the cap applied before the own-journal filter, this would return [].
    capped = assemble(
        db_session,
        ruth.id,
        since=base - timedelta(days=1),
        until=base + timedelta(days=1),
        limit=2,
    )

    assert [item.entry_id for item in capped] == [visible_but_older.id]


def test_assemble_counts_a_late_publish_as_new(db_session: Session) -> None:
    """`created_at` would miss this: drafted three weeks ago, published (which bumps
    `updated_at`) inside the window."""
    _, ruth, journal = _viewer_setup(db_session)
    entry = make_entry(db_session, journal, title="Late publish", status=EntryStatus.draft)
    now = utcnow()
    db_session.execute(
        sa.update(Entry)
        .where(Entry.id == entry.id)
        .values(
            created_at=now - timedelta(days=21),
            updated_at=now - timedelta(hours=1),
            status=EntryStatus.published,
        )
    )
    db_session.commit()
    db_session.expire_all()

    items = assemble(db_session, ruth.id, since=now - timedelta(days=7), until=now)

    assert [item.entry_id for item in items] == [entry.id]
