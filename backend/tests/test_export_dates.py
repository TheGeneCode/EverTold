"""Pure phrase-formatting tests for memory dates: no fixtures, no DB."""

from datetime import date

import pytest

from evertold.export.dates import NO_DATE, long_date, memory_date_words
from evertold.models import OccurredPrecision


@pytest.mark.parametrize(
    ("precision", "occurred_start", "occurred_end", "era_label", "expected"),
    [
        pytest.param(
            OccurredPrecision.era,
            None,
            None,
            "the war years",
            "During the war years",
            id="era",
        ),
        pytest.param(
            OccurredPrecision.exact,
            date(1968, 5, 3),
            None,
            None,
            "On 3 May 1968",
            id="exact",
        ),
        pytest.param(
            OccurredPrecision.year,
            date(1972, 1, 1),
            None,
            None,
            "Around 1972",
            id="year",
        ),
        pytest.param(
            OccurredPrecision.range,
            date(1955, 1, 1),
            date(1961, 1, 1),
            None,
            "Sometime between 1955 and 1961",
            id="range-different-years",
        ),
        pytest.param(
            OccurredPrecision.range,
            date(1961, 1, 1),
            date(1961, 12, 31),
            None,
            "Around 1961",
            id="range-same-year",
        ),
        pytest.param(
            OccurredPrecision.era,
            None,
            None,
            "",
            NO_DATE,
            id="era-blank-label",
        ),
        pytest.param(
            OccurredPrecision.era,
            None,
            None,
            "   ",
            NO_DATE,
            id="era-whitespace-only-label",
        ),
        pytest.param(
            OccurredPrecision.exact,
            None,
            None,
            None,
            NO_DATE,
            id="exact-missing-start",
        ),
        pytest.param(
            OccurredPrecision.range,
            date(1955, 1, 1),
            None,
            None,
            NO_DATE,
            id="range-missing-end",
        ),
        pytest.param(
            OccurredPrecision.range,
            None,
            date(1961, 1, 1),
            None,
            NO_DATE,
            id="range-missing-start",
        ),
        pytest.param(
            OccurredPrecision.range,
            None,
            None,
            None,
            NO_DATE,
            id="range-missing-both",
        ),
        pytest.param(
            OccurredPrecision.unknown,
            date(1955, 1, 1),
            date(1961, 1, 1),
            "childhood",
            NO_DATE,
            id="unknown-precision",
        ),
    ],
)
def test_memory_date_words_table(
    precision: OccurredPrecision,
    occurred_start: date | None,
    occurred_end: date | None,
    era_label: str | None,
    expected: str,
) -> None:
    assert memory_date_words(precision, occurred_start, occurred_end, era_label) == expected


def test_long_date_is_locale_independent() -> None:
    assert long_date(date(1968, 5, 3)) == "3 May 1968"


def test_long_date_leap_day() -> None:
    assert long_date(date(2024, 2, 29)) == "29 February 2024"


def test_long_date_year_end_boundary() -> None:
    assert long_date(date(1999, 12, 31)) == "31 December 1999"


def test_memory_date_words_range_reversed_is_not_guarded() -> None:
    """FINDING: `memory_date_words` never checks `occurred_start <= occurred_end`. A
    reversed range (end before start — e.g. bad client data or a swapped edit) renders as
    "Sometime between 2000 and 1990" rather than falling back to `NO_DATE` or normalizing
    the order. Not a crash, but nonsensical prose in an archive meant to be readable
    unattended. Documented here rather than silently patched: it is not clear whether
    validation upstream is already supposed to prevent this, or whether this function
    should defend against it too."""
    result = memory_date_words(OccurredPrecision.range, date(2000, 1, 1), date(1990, 1, 1), None)

    assert result == "Sometime between 2000 and 1990"
