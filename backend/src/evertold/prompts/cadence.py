"""Pure cadence math: is a fresh question due for this journal now? Timezone/DST correct.

No clock and no database live here — `offer_due` is a total function of its arguments, so the
timezone and DST cases (the primary risk) are unit-testable without spinning a scheduler. The
job in `jobs/cadence.py` supplies `now` and the journal's last `offered_at`.
"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from evertold.models import Cadence


def _local_date(when: datetime, tz: str) -> date:
    """The calendar date `when` falls on in `tz` — the unit "a day" is measured in."""
    return when.astimezone(ZoneInfo(tz)).date()


def offer_due(
    cadence: Cadence,
    cadence_n: int | None,
    timezone: str,
    last_offered_at: datetime | None,
    now: datetime,
) -> bool:
    """Whether a new question should be offered as of `now` (aware UTC).

    Journal-local calendar days, not durations: a "day" under DST is 23 or 25 hours, and an
    elder's "daily" means a new day on their wall clock. Comparing local calendar dates rather
    than elapsed seconds is both the intuitive semantics and inherently DST-safe — a 23-hour
    spring-forward day is still exactly one new date, and a 25-hour fall-back day surfaces a
    question exactly once. `last_offered_at is None` (never offered) is always due for an
    active cadence.
    """
    if cadence is Cadence.off:
        return False
    if last_offered_at is None:
        return True
    elapsed_days = (_local_date(now, timezone) - _local_date(last_offered_at, timezone)).days
    if cadence is Cadence.daily:
        return elapsed_days >= 1
    if cadence is Cadence.weekly:
        return elapsed_days >= 7
    if cadence is Cadence.every_n_days:
        return elapsed_days >= max(1, cadence_n or 1)
    return False
