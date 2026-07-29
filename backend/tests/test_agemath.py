"""Example tests for the year arithmetic — the table straight from the phase-1 plan."""

from evertold.prompts.agemath import (
    age_in,
    era_range,
    format_era,
    is_plausible_birth_year,
    year_when_age,
)


def test_age_in_same_year_is_zero():
    assert age_in(1942, 1942) == 0


def test_age_in_before_birth_is_none():
    assert age_in(1942, 1941) is None


def test_age_in_boundary_birthday_year():
    # "The age reached during 1972" — one year high before the birthday, exact after it.
    assert age_in(1942, 1972) == 30


def test_age_in_pre_1900_birth_year():
    assert age_in(1888, 1912) == 24


def test_year_when_age_zero():
    assert year_when_age(1942, 0) == 1942


def test_year_when_age_negative_is_none():
    assert year_when_age(1942, -1) is None


def test_year_when_age_implausible_is_none():
    assert year_when_age(1942, 200) is None


def test_era_range_teenager():
    assert era_range(1942, 13, 19) == (1955, 1961)


def test_era_range_missing_bound_is_none():
    assert era_range(1942, 13, None) is None


def test_era_range_inverted_is_none():
    assert era_range(1942, 19, 13) is None


def test_format_era_uses_en_dash():
    result = format_era((1956, 1962))
    assert result == "1956–1962"
    # Explicitly the en dash (U+2013), never a hyphen-minus.
    assert "–" in result
    assert "-" not in result


def test_format_era_single_year():
    assert format_era((1956, 1956)) == "1956"


def test_is_plausible_birth_year_rejects_typos():
    assert is_plausible_birth_year(19) is False
    assert is_plausible_birth_year(20422) is False
    assert is_plausible_birth_year(None) is False
    assert is_plausible_birth_year(1942) is True


# --- Boundary additions: MAX_PLAUSIBLE_AGE edge (year_when_age) ---------------------------


def test_year_when_age_at_max_plausible_age_is_valid():
    # Exactly MAX_PLAUSIBLE_AGE (130) is still a valid, plausible age.
    assert year_when_age(1942, 130) == 2072


def test_year_when_age_just_above_max_plausible_age_is_none():
    # One year past the ceiling flips to None — the boundary itself, not just "200".
    assert year_when_age(1942, 131) is None


# --- Boundary additions: era_range bound validation -----------------------------------------


def test_era_range_negative_min_age_is_none():
    assert era_range(1942, -1, 10) is None


def test_era_range_negative_max_age_is_none():
    assert era_range(1942, 5, -1) is None


def test_era_range_max_bound_missing_is_none():
    # Symmetric with the existing missing-min-bound case.
    assert era_range(1942, None, 19) is None


def test_era_range_single_year_band():
    # min_age == max_age collapses to a one-year "band" — feeds format_era's single-year path.
    assert era_range(1942, 30, 30) == (1972, 1972)


def test_era_range_straddles_max_plausible_age_boundary_is_none():
    # min_age=130 is itself valid (year_when_age(1942, 130) == 2072), but max_age=131 pushes
    # the end of the band past MAX_PLAUSIBLE_AGE. A syntactically ascending, non-negative band
    # is still refused here because one endpoint alone is implausible.
    assert era_range(1942, 130, 131) is None


# --- Boundary additions: is_plausible_birth_year exact fence posts -------------------------


def test_is_plausible_birth_year_min_boundary():
    assert is_plausible_birth_year(1800) is True
    assert is_plausible_birth_year(1799) is False


def test_is_plausible_birth_year_max_boundary():
    assert is_plausible_birth_year(3000) is True
    assert is_plausible_birth_year(3001) is False
