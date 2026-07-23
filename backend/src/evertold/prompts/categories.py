"""The canonical reservoir categories. One source of truth for seed, draw, and lint."""

CATEGORIES: frozenset[str] = frozenset(
    {
        "childhood",
        "family",
        "love_and_marriage",
        "work",
        "places",
        "historical_moments",
        "food_and_traditions",
        "hard_times",
        "joys",
        "wisdom",
    }
)


def is_category(value: str) -> bool:
    """Whether ``value`` is a canonical reservoir category slug."""
    return value in CATEGORIES
