"""When a memory happened, in the words a person would actually say.

`journal.md` is meant to be pleasant to read straight out of the zip, so a date here is a
phrase ("Around 1972", "Sometime between 1955 and 1961"), not the terse badge that fits on a
card — that is `frontend/src/lib/journaler/entryDisplay.ts`'s `memoryDateSummary`, and the two
are deliberately different rather than accidentally divergent.

An undated memory reads "Date not recorded", never "Unknown" or "Missing": fuzzy dating is a
supported way to use this app (UX-PRINCIPLES), not an omission to point at.
"""

from datetime import date

from evertold.models import OccurredPrecision

_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)

NO_DATE = "Date not recorded"


def long_date(value: date) -> str:
    """`3 May 1968`. Hand-built rather than `strftime`, whose output is locale-dependent —
    an archive must read the same on the NAS and on a family member's laptop."""
    return f"{value.day} {_MONTHS[value.month - 1]} {value.year}"


def memory_date_words(
    precision: OccurredPrecision,
    occurred_start: date | None,
    occurred_end: date | None,
    era_label: str | None,
) -> str:
    """The memory's date as a phrase. Falls back to `NO_DATE` whenever the fields a
    precision needs are absent, so a half-filled row never renders as `Around None`."""
    if precision == OccurredPrecision.era:
        if era_label is not None and era_label.strip():
            return f"During {era_label}"
        return NO_DATE

    if precision == OccurredPrecision.exact:
        if occurred_start is not None:
            return f"On {long_date(occurred_start)}"
        return NO_DATE

    if precision == OccurredPrecision.year:
        if occurred_start is not None:
            return f"Around {occurred_start.year}"
        return NO_DATE

    if precision == OccurredPrecision.range:
        if occurred_start is not None and occurred_end is not None:
            if occurred_start.year != occurred_end.year:
                return f"Sometime between {occurred_start.year} and {occurred_end.year}"
            return f"Around {occurred_start.year}"
        return NO_DATE

    return NO_DATE
