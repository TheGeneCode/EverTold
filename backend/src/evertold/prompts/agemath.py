"""Year arithmetic for prompt personalization. No clock, no database, no I/O.

Life facts store **years only** (docs/ARCHITECTURE.md §Data model: `birth_year`,
`start_year`, …), so every function here is year-granular by design rather than by
omission. `age_in(1942, 1972)` is 30 — "the age you reach during that year" — which is
true for the part of 1972 after the birthday and one year high before it. That
imprecision is deliberate and visible: the rendered copy says "You were 30 that year",
which no reader hears as a claim about a specific day. Storing months would be a schema
change and a harder guided form for an elder, for an accuracy nobody asked for.

Pre-1900 birth years get no special case: these are plain integer subtractions, and a
birth year of 1888 behaves exactly like 1988.
"""

# En dash, not a hyphen: this is a range in prose read aloud by screen readers
# (UX-PRINCIPLES §11), not a minus sign.
ERA_DASH = "–"

MIN_PLAUSIBLE_YEAR = 1800
MAX_PLAUSIBLE_AGE = 130


def age_in(birth_year: int, year: int) -> int | None:
    """The age reached during `year`, or None when `year` precedes the birth year.

    None rather than a negative number: "you were -4 that year" is not a sentence, and the
    caller's job on None is to drop the enrichment clause, not to print anything.
    """
    if year < birth_year:
        return None
    return year - birth_year


def year_when_age(birth_year: int, age: int) -> int | None:
    """The year they turned `age`, or None for a negative or implausible age."""
    if age < 0 or age > MAX_PLAUSIBLE_AGE:
        return None
    return birth_year + age


def era_range(birth_year: int, min_age: int | None, max_age: int | None) -> tuple[int, int] | None:
    """The calendar years spanned by an age band, or None when the band is unusable.

    Unusable means: either bound missing (an untagged reservoir prompt), a negative bound,
    or an inverted band. Swapping an inverted band would invent a range nobody authored, so
    it is refused instead.
    """
    if min_age is None or max_age is None:
        return None
    if min_age < 0 or max_age < 0 or max_age < min_age:
        return None
    start = year_when_age(birth_year, min_age)
    end = year_when_age(birth_year, max_age)
    if start is None or end is None:
        return None
    return (start, end)


def format_era(era: tuple[int, int]) -> str:
    """An era band as prose: "1956–1962", or just "1956" when both bounds are one year."""
    start, end = era
    return str(start) if start == end else f"{start}{ERA_DASH}{end}"


def is_plausible_birth_year(year: int | None) -> bool:
    """Whether a stored birth year can be reasoned about at all.

    Guards the guided form and the draw against a typo like `19` or `20422` producing a
    prompt that says "you were 2006 that year". Deliberately generous at the top end
    (`3000`) — the check exists to catch nonsense, not to police the future.
    """
    return year is not None and MIN_PLAUSIBLE_YEAR <= year <= 3000
