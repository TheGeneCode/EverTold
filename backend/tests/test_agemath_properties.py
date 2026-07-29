"""Property tests for the year arithmetic. The laws, not a list of examples."""

from hypothesis import given
from hypothesis import strategies as st

from evertold.prompts.agemath import MAX_PLAUSIBLE_AGE, age_in, era_range, year_when_age

birth_years = st.integers(min_value=1800, max_value=2030)
ages = st.integers(min_value=0, max_value=MAX_PLAUSIBLE_AGE)
years = st.integers(min_value=1700, max_value=2200)
over_max_ages = st.integers(min_value=MAX_PLAUSIBLE_AGE + 1, max_value=1000)


@given(birth_years, ages)
def test_age_year_round_trip(birth_year: int, age: int) -> None:
    assert age_in(birth_year, year_when_age(birth_year, age)) == age


@given(birth_years, ages)
def test_year_age_round_trip(birth_year: int, age: int) -> None:
    # Derive the year from a valid age so `year >= birth_year` and stays within the
    # plausible band; the law is `year_when_age(b, age_in(b, y)) == y` for `y >= b`.
    year = birth_year + age
    assert year_when_age(birth_year, age_in(birth_year, year)) == year


@given(birth_years, years, years)
def test_age_is_monotonic(birth_year: int, y1: int, y2: int) -> None:
    lo, hi = sorted((y1, y2))
    age_lo = age_in(birth_year, lo)
    age_hi = age_in(birth_year, hi)
    if age_lo is not None and age_hi is not None:
        assert age_lo <= age_hi


@given(birth_years, years)
def test_age_never_negative(birth_year: int, year: int) -> None:
    result = age_in(birth_year, year)
    assert result is None or result >= 0


@given(ages)
def test_pre_1900_has_no_special_case(age: int) -> None:
    assert age_in(1888, 1888 + age) == age_in(1988, 1988 + age)


@given(birth_years, ages, ages)
def test_era_range_is_ordered_and_within_band(birth_year: int, a1: int, a2: int) -> None:
    min_age, max_age = sorted((a1, a2))
    result = era_range(birth_year, min_age, max_age)
    assert result is not None
    start, end = result
    assert start <= end
    assert age_in(birth_year, start) == min_age
    assert age_in(birth_year, end) == max_age


@given(birth_years, ages, ages)
def test_era_range_refuses_inverted_bands(birth_year: int, a1: int, a2: int) -> None:
    lo, hi = sorted((a1, a2))
    if lo != hi:
        # A strictly inverted band (min > max) is always refused.
        assert era_range(birth_year, hi, lo) is None


@given(birth_years, ages, over_max_ages)
def test_era_range_none_when_an_endpoint_exceeds_plausible_ceiling(
    birth_year: int, min_age: int, over_max_age: int
) -> None:
    # A non-negative, ascending band (min_age <= over_max_age since over_max_age > 130 >= any
    # `ages` value) is still refused whenever either endpoint alone is beyond
    # MAX_PLAUSIBLE_AGE — generalises the hand-picked 130/131 example in test_agemath.py.
    assert era_range(birth_year, min_age, over_max_age) is None
