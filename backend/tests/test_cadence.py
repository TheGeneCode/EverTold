"""Pure cadence math (`prompts/cadence.py`): is a fresh question due, and is it DST-correct?

No clock, no database — `offer_due` is a total function of its arguments, so every case here is
a plain assertion on hand-built aware datetimes. All local times are built in the journal's own
zone so the function's `astimezone` is exercised the way the job exercises it.
"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from evertold.models import Cadence
from evertold.prompts.cadence import offer_due

NY = "America/New_York"


def _ny(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> datetime:
    """A wall-clock moment in New York, as the elder's device would report it."""
    return datetime(year, month, day, hour, minute, tzinfo=ZoneInfo(NY))


def test_daily_due_next_local_day() -> None:
    last = _ny(2026, 6, 10, 23, 0)
    now = _ny(2026, 6, 11, 0, 30)
    assert offer_due(Cadence.daily, None, NY, last, now) is True


def test_daily_not_due_same_day() -> None:
    last = _ny(2026, 6, 11, 8, 0)
    now = _ny(2026, 6, 11, 20, 0)
    assert offer_due(Cadence.daily, None, NY, last, now) is False


def test_weekly_needs_seven_days() -> None:
    last = _ny(2026, 6, 1)
    assert offer_due(Cadence.weekly, None, NY, last, _ny(2026, 6, 7)) is False
    assert offer_due(Cadence.weekly, None, NY, last, _ny(2026, 6, 8)) is True


def test_every_n_days() -> None:
    last = _ny(2026, 6, 1)
    assert offer_due(Cadence.every_n_days, 3, NY, last, _ny(2026, 6, 3)) is False
    assert offer_due(Cadence.every_n_days, 3, NY, last, _ny(2026, 6, 4)) is True


def test_dst_spring_forward() -> None:
    # US spring-forward is 2026-03-08 (a 23-hour local day). The calendar date still advances
    # by one, so "daily" is due — the whole point of comparing dates, not elapsed seconds.
    last = _ny(2026, 3, 7, 22, 0)
    now = _ny(2026, 3, 8, 6, 0)
    assert offer_due(Cadence.daily, None, NY, last, now) is True


def test_dst_fall_back() -> None:
    # US fall-back is 2026-11-01 (a 25-hour local day). The new local day is due exactly once:
    # two moments *within* that stretched day are the same calendar date, so it is not due again.
    last = _ny(2026, 10, 31, 22, 0)
    assert offer_due(Cadence.daily, None, NY, last, _ny(2026, 11, 1, 12, 0)) is True
    early = _ny(2026, 11, 1, 1, 0)
    late = _ny(2026, 11, 1, 23, 0)
    assert offer_due(Cadence.daily, None, NY, early, late) is False


def test_off_never_due() -> None:
    now = _ny(2026, 6, 11)
    long_ago = datetime(2020, 1, 1, tzinfo=UTC)
    assert offer_due(Cadence.off, None, NY, None, now) is False
    assert offer_due(Cadence.off, None, NY, long_ago, now) is False


def test_never_offered_is_due() -> None:
    assert offer_due(Cadence.daily, None, NY, None, _ny(2026, 6, 11)) is True


def test_every_n_days_zero_treated_as_one() -> None:
    # cadence_n=0 is falsy, so `cadence_n or 1` silently treats it as a 1-day cadence
    # rather than "same day" or raising. `CadenceUpdate` already rejects cadence_n < 1 at
    # the API boundary, so this only matters if the pure function is ever called directly
    # with 0 -- pin the fallback here rather than leave it an accident of `or`.
    last = _ny(2026, 6, 1, 12, 0)
    assert offer_due(Cadence.every_n_days, 0, NY, last, _ny(2026, 6, 1, 23, 0)) is False
    assert offer_due(Cadence.every_n_days, 0, NY, last, _ny(2026, 6, 2, 0, 30)) is True


def test_every_n_days_negative_treated_as_one() -> None:
    # A negative count is likewise never valid input from the API, but `max(1, cadence_n)`
    # must not let it produce a negative or zero day requirement (which would be
    # permanently "due" the instant it's set).
    last = _ny(2026, 6, 1, 12, 0)
    assert offer_due(Cadence.every_n_days, -5, NY, last, _ny(2026, 6, 1, 23, 0)) is False
    assert offer_due(Cadence.every_n_days, -5, NY, last, _ny(2026, 6, 2, 0, 30)) is True


def test_last_offered_in_the_future_is_never_due() -> None:
    # Clock skew, a manually-corrected system clock, or a corrupted `offered_at` could put
    # `last_offered_at` ahead of `now`. `elapsed_days` then goes negative; every cadence
    # branch uses `>=`, so this must resolve to "not due" rather than crash or (via a
    # stray truthiness check) come out "due".
    last = _ny(2026, 6, 15, 12, 0)
    now = _ny(2026, 6, 14, 12, 0)
    assert offer_due(Cadence.daily, None, NY, last, now) is False
    assert offer_due(Cadence.weekly, None, NY, last, now) is False
    assert offer_due(Cadence.every_n_days, 3, NY, last, now) is False
