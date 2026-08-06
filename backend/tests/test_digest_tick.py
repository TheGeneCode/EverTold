"""The digest tick job (`jobs/digest.py`): the effect side that queues each person's weekly
digest.

Same shape as `test_cadence_tick.py`: the tick is called directly with an injected `now` (the
scheduler thread is disabled suite-wide), and every test that expects a queued job takes the
`mailbox` fixture, because `enqueue()` is a no-op without a transport and would otherwise pass
by asserting nothing happened.

Entry timestamps are set with a direct `UPDATE` rather than an ORM assignment — see
`test_mail_digest.py::_set_updated_at` for why the ORM path gets silently overwritten.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from factories import make_audience, make_entry, make_grant, make_journal, make_person
from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.jobs import digest as digest_job
from evertold.jobs.digest import run_digest_tick
from evertold.mail.digest import week_key
from evertold.models import EmailJob, Entry, Journal, Person

# A Sunday at the default digest moment (weekday=6, hour=8 UTC).
_SUNDAY_MOMENT = datetime(2026, 8, 2, 8, 0, tzinfo=UTC)


def _digests(session: Session) -> list[EmailJob]:
    session.expire_all()
    return list(session.execute(sa.select(EmailJob).where(EmailJob.kind == "digest")).scalars())


def _set_updated_at(session: Session, entry: Entry, when: datetime) -> None:
    session.execute(sa.update(Entry).where(Entry.id == entry.id).values(updated_at=when))
    session.commit()
    session.expire_all()


def _ready_viewer(
    session: Session, *, viewer_email: str | None = "ruth@example.com"
) -> tuple[Person, Person, Journal]:
    mary = make_person(session, name="Mary")
    ruth = make_person(session, name="Ruth")
    if viewer_email is not None:
        ruth.email = viewer_email
        session.commit()
    journal = make_journal(session, mary)
    make_audience(session, journal, [ruth], default=True)
    make_grant(session, journal, ruth)
    return mary, ruth, journal


def _entry_in_this_weeks_window(
    session: Session, journal: Journal, *, moment: datetime = _SUNDAY_MOMENT
) -> Entry:
    """A published entry timestamped an hour before this week's scheduled moment."""
    entry = make_entry(session, journal, title="Recent")
    _set_updated_at(session, entry, moment - timedelta(hours=1))
    return entry


def test_tick_queues_nothing_before_the_weekly_moment(mailbox: Path, db_session: Session) -> None:
    _, _, journal = _ready_viewer(db_session)
    _entry_in_this_weeks_window(db_session, journal)

    assert run_digest_tick(db_session, now=_SUNDAY_MOMENT - timedelta(hours=1)) == 0
    assert _digests(db_session) == []


def test_tick_queues_after_the_moment(mailbox: Path, db_session: Session) -> None:
    _, ruth, journal = _ready_viewer(db_session)
    _entry_in_this_weeks_window(db_session, journal)
    now = _SUNDAY_MOMENT + timedelta(hours=1)

    assert run_digest_tick(db_session, now=now) == 1

    jobs = _digests(db_session)
    assert len(jobs) == 1
    assert jobs[0].dedupe_key == f"digest:{ruth.id}:{week_key(now)}"


def test_tick_catches_up_when_late(mailbox: Path, db_session: Session) -> None:
    _, _, journal = _ready_viewer(db_session)
    _entry_in_this_weeks_window(db_session, journal)

    assert run_digest_tick(db_session, now=_SUNDAY_MOMENT + timedelta(hours=15)) == 1


def test_tick_is_once_per_iso_week(mailbox: Path, db_session: Session) -> None:
    _, _, journal = _ready_viewer(db_session)
    _entry_in_this_weeks_window(db_session, journal)

    run_digest_tick(db_session, now=_SUNDAY_MOMENT + timedelta(hours=1))
    run_digest_tick(db_session, now=_SUNDAY_MOMENT + timedelta(hours=12))
    run_digest_tick(db_session, now=_SUNDAY_MOMENT + timedelta(days=1, hours=-2))  # Monday

    assert len(_digests(db_session)) == 1


def test_tick_queues_the_next_week_separately(mailbox: Path, db_session: Session) -> None:
    _, _, journal = _ready_viewer(db_session)
    _entry_in_this_weeks_window(db_session, journal, moment=_SUNDAY_MOMENT)

    run_digest_tick(db_session, now=_SUNDAY_MOMENT + timedelta(hours=1))

    next_sunday = _SUNDAY_MOMENT + timedelta(days=7)
    _entry_in_this_weeks_window(db_session, journal, moment=next_sunday)
    run_digest_tick(db_session, now=next_sunday + timedelta(hours=1))

    jobs = _digests(db_session)
    assert len(jobs) == 2
    assert jobs[0].dedupe_key != jobs[1].dedupe_key


def test_tick_never_queues_an_empty_digest(mailbox: Path, db_session: Session) -> None:
    _ready_viewer(db_session)

    assert run_digest_tick(db_session, now=_SUNDAY_MOMENT + timedelta(hours=1)) == 0
    assert _digests(db_session) == []


def test_tick_skips_people_without_an_address(mailbox: Path, db_session: Session) -> None:
    _, _, journal = _ready_viewer(db_session, viewer_email=None)
    _entry_in_this_weeks_window(db_session, journal)

    assert run_digest_tick(db_session, now=_SUNDAY_MOMENT + timedelta(hours=1)) == 0


def test_tick_skips_people_with_the_toggle_off(mailbox: Path, db_session: Session) -> None:
    _, ruth, journal = _ready_viewer(db_session)
    ruth.notify_digest = False
    db_session.commit()
    _entry_in_this_weeks_window(db_session, journal)

    assert run_digest_tick(db_session, now=_SUNDAY_MOMENT + timedelta(hours=1)) == 0


def test_tick_skips_people_with_no_grants(mailbox: Path, db_session: Session) -> None:
    ruth = make_person(db_session, name="Ruth")
    ruth.email = "ruth@example.com"
    db_session.commit()

    assert run_digest_tick(db_session, now=_SUNDAY_MOMENT + timedelta(hours=1)) == 0


def test_tick_survives_one_bad_person(
    mailbox: Path, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    mary = make_person(db_session, name="Mary")
    first = make_person(db_session, name="Ruth")
    first.email = "ruth@example.com"
    second = make_person(db_session, name="Nora")
    second.email = "nora@example.com"
    db_session.commit()
    journal = make_journal(db_session, mary)
    make_audience(db_session, journal, [first, second], default=True)
    make_grant(db_session, journal, first)
    make_grant(db_session, journal, second)
    _entry_in_this_weeks_window(db_session, journal)

    calls: list[str] = []
    real_assemble = digest_job.assemble

    def _explode_for_the_first(
        session: Session,
        person_id: str,
        *,
        since: datetime,
        until: datetime,
        limit: int | None = None,
    ) -> list:
        calls.append(person_id)
        if person_id == first.id:
            raise RuntimeError("assembly is on fire")
        return real_assemble(session, person_id, since=since, until=until, limit=limit)

    monkeypatch.setattr(digest_job, "assemble", _explode_for_the_first)

    queued = run_digest_tick(db_session, now=_SUNDAY_MOMENT + timedelta(hours=1))

    assert set(calls) == {first.id, second.id}
    assert queued == 1
    assert [job.person_id for job in _digests(db_session)] == [second.id]


def test_tick_honours_the_instance_timezone(
    mailbox: Path, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`now`'s UTC weekday is Saturday, but it is already Sunday morning in Auckland — the
    tick must use the instance's local calendar, not the server's UTC one."""
    monkeypatch.setenv("EVERTOLD_INSTANCE_TIMEZONE", "Pacific/Auckland")
    get_settings.cache_clear()
    _, _, journal = _ready_viewer(db_session)
    # Sunday 08:00 in Auckland (UTC+12) is Saturday 20:00 UTC.
    local_moment_utc = datetime(2026, 8, 1, 20, 0, tzinfo=UTC)
    _entry_in_this_weeks_window(db_session, journal, moment=local_moment_utc)
    now = datetime(2026, 8, 1, 21, 0, tzinfo=UTC)  # Sunday 09:00 Auckland

    assert run_digest_tick(db_session, now=now) == 1


def test_tick_rejects_a_naive_now(db_session: Session) -> None:
    with pytest.raises(ValueError):
        run_digest_tick(db_session, now=datetime(2026, 8, 2, 9))


def test_tick_candidate_query_counts_a_person_with_two_grants_once(
    mailbox: Path, db_session: Session
) -> None:
    """The candidate query gates on `sa.exists()`, not a join, specifically so a person
    holding more than one `Grant` is not visited twice. A future refactor to a join would
    silently double-count a viewer of two journals into two `EmailJob` rows racing the same
    `dedupe_key` — this pins the current, correct shape."""
    ruth = make_person(db_session, name="Ruth")
    ruth.email = "ruth@example.com"
    db_session.commit()
    mary = make_person(db_session, name="Mary")
    nora = make_person(db_session, name="Nora")
    mary_journal = make_journal(db_session, mary, title="Mary's journal")
    nora_journal = make_journal(db_session, nora, title="Nora's journal")
    make_audience(db_session, mary_journal, [ruth], default=True)
    make_audience(db_session, nora_journal, [ruth], default=True)
    make_grant(db_session, mary_journal, ruth)
    make_grant(db_session, nora_journal, ruth)
    _entry_in_this_weeks_window(db_session, mary_journal)
    _entry_in_this_weeks_window(db_session, nora_journal)

    assert run_digest_tick(db_session, now=_SUNDAY_MOMENT + timedelta(hours=1)) == 1
    assert len(_digests(db_session)) == 1


def test_tick_at_the_weekday_and_hour_floor_settings(
    mailbox: Path, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`digest_weekday=0` (Monday) and `digest_hour=0` (midnight) are the lowest values
    `config.py` accepts; the rest of this file only exercises the defaults (6, 8)."""
    monkeypatch.setenv("EVERTOLD_DIGEST_WEEKDAY", "0")
    monkeypatch.setenv("EVERTOLD_DIGEST_HOUR", "0")
    get_settings.cache_clear()
    _, _, journal = _ready_viewer(db_session)
    monday_midnight = datetime(2026, 8, 3, 0, 0, tzinfo=UTC)
    _entry_in_this_weeks_window(db_session, journal, moment=monday_midnight)

    assert run_digest_tick(db_session, now=monday_midnight + timedelta(minutes=1)) == 1
    assert len(_digests(db_session)) == 1
