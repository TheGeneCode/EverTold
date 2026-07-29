"""Pure fixture lint for the reservoir seed — no database required."""

import collections
import re

from evertold.prompts.categories import CATEGORIES
from evertold.prompts.reservoir import load_seed_rows
from evertold.prompts.template import _TOKEN

# A {…} token that a personalization variable would use; a row bearing one must be flagged.
# `era` is included now that phase 5 opts curated rows into the `[[ — around {era} —]]` clause.
_VARIABLE_TOKEN = re.compile(r"\{(name|hometown|age_in|era)")

# Any brace-delimited run, used to prove every `{…}` in the seed is a token the engine parses.
_BRACE_TOKEN = re.compile(r"\{[^{}]*\}")

_ROWS = load_seed_rows()


def test_ids_unique() -> None:
    ids = [row["id"] for row in _ROWS]
    assert len(ids) == len(set(ids)), "duplicate reservoir ids"
    assert 180 <= len(ids) <= 220


def test_categories_valid() -> None:
    counts = collections.Counter(row["category"] for row in _ROWS)
    assert set(counts) <= CATEGORIES, f"unknown categories: {set(counts) - CATEGORIES}"
    assert set(counts) == CATEGORIES, f"missing categories: {CATEGORIES - set(counts)}"
    thin = {cat: n for cat, n in counts.items() if n < 10}
    assert not thin, f"under-populated categories: {thin}"


def test_era_bands_sane() -> None:
    for row in _ROWS:
        lo, hi = row.get("era_min_age"), row.get("era_max_age")
        if lo is not None and hi is not None:
            assert 0 <= lo <= hi <= 110, f"{row['id']} has bad era band {lo}..{hi}"


def test_text_wellformed() -> None:
    for row in _ROWS:
        text = row["text"]
        assert text, f"{row['id']} has empty text"
        assert text == text.strip(), f"{row['id']} text not stripped"
        assert len(text) <= 240, f"{row['id']} text too long ({len(text)})"
        assert text.count("{") == text.count("}"), f"{row['id']} has unbalanced braces"


def test_variable_rows_flagged() -> None:
    for row in _ROWS:
        if "{" in row["text"]:
            flagged = bool(row.get("requires_facts")) or bool(_VARIABLE_TOKEN.search(row["text"]))
            assert flagged, f"{row['id']} bears a variable but is not flagged"


def test_ids_match_category() -> None:
    for row in _ROWS:
        prefix = f"res-{row['category']}-"
        assert row["id"].startswith(prefix), f"{row['id']} does not match category prefix {prefix}"


# Exactly the keys ReservoirPrompt(**row) can accept — an extra/typo'd key raises at
# insert time (TypeError), a missing required one raises at commit time (IntegrityError);
# neither is caught by the existing lint, which only reads the keys it expects to find.
_EXPECTED_KEYS = {"id", "text", "category", "era_min_age", "era_max_age", "requires_facts"}


def test_no_unexpected_or_missing_keys() -> None:
    for row in _ROWS:
        assert set(row) == _EXPECTED_KEYS, f"{row['id']} has key mismatch: {set(row)}"


def test_id_and_category_are_strings() -> None:
    # JSON permits a bare number/bool where a future edit meant to quote a string; the
    # existing tests only check *values* (prefix match, set membership), which coerce
    # fine against strings but would misbehave silently against, say, an int id.
    for row in _ROWS:
        assert isinstance(row["id"], str), f"{row['id']!r} id is not a string"
        assert isinstance(row["category"], str), f"{row['id']} category is not a string"


def test_era_ages_in_range_even_when_one_sided() -> None:
    # test_era_bands_sane only fires when *both* bounds are present. A row with just
    # era_min_age set (era_max_age null) skips that check entirely, so an out-of-range
    # single-sided age (e.g. 150, or -5) currently passes the lint unnoticed.
    for row in _ROWS:
        for key in ("era_min_age", "era_max_age"):
            value = row.get(key)
            if value is not None:
                assert 0 <= value <= 110, f"{row['id']} has out-of-range {key}={value}"


def test_requires_facts_entries_are_nonempty_strings() -> None:
    for row in _ROWS:
        for fact in row["requires_facts"]:
            assert isinstance(fact, str) and fact.strip(), (
                f"{row['id']} has a non-string/blank requires_facts entry: {fact!r}"
            )


def test_no_internal_whitespace_runs() -> None:
    # test_text_wellformed checks leading/trailing whitespace only. A stray double space,
    # tab, or embedded newline in the middle of a prompt reads as a typo to an elder user
    # but is invisible to that check.
    for row in _ROWS:
        text = row["text"]
        assert "\t" not in text, f"{row['id']} text contains a tab"
        assert "\n" not in text, f"{row['id']} text contains a newline"
        assert "  " not in text, f"{row['id']} text contains a doubled space"


def test_no_duplicate_text_across_rows() -> None:
    # Ids are already checked unique; wording is not. A copy-paste-and-forget-to-edit
    # would silently ship the same question twice (possibly in two categories).
    seen: dict[str, str] = {}
    for row in _ROWS:
        dupe_of = seen.get(row["text"])
        assert dupe_of is None, f"{row['id']} duplicates the text of {dupe_of}"
        seen[row["text"]] = row["id"]


# The `requires_facts` flags map onto FactContext fields (phase 5 wires the draw to them).
# A typo here — "hometwon", "siblings" — would silently exclude a prompt from the draw
# forever, so the vocabulary is pinned rather than left free-form.
_KNOWN_REQUIRES_FACTS = {
    "name",
    "birth_year",
    "hometown",
    "spouse",
    "spouse_name",
    "sibling",
    "child",
}


def test_seed_requires_facts_vocabulary() -> None:
    for row in _ROWS:
        for fact in row["requires_facts"]:
            assert fact in _KNOWN_REQUIRES_FACTS, (
                f"{row['id']} requires_facts has unknown token {fact!r}; "
                f"known vocabulary is {sorted(_KNOWN_REQUIRES_FACTS)}"
            )


def test_seed_every_brace_token_is_known_grammar() -> None:
    # Every `{…}` a seed row carries must parse to a token the engine understands, or the draw
    # would either surface a raw brace to an elder or silently drop the row. `_TOKEN` is the
    # engine's own tokenizer, so this pins the seed to the exact grammar `render` implements.
    for row in _ROWS:
        for match in _BRACE_TOKEN.finditer(row["text"]):
            token = match.group(0)
            assert _TOKEN.fullmatch(token), (
                f"{row['id']} has an unknown template token {token!r} the engine cannot render"
            )


def test_seed_era_clause_rows_have_age_bands() -> None:
    # A row that renders `{era}` needs both age bounds; without them `era_range` returns None,
    # the `[[…]]` clause drops, and the curated enrichment is silently lost on every journal.
    for row in _ROWS:
        if "{era}" in row["text"]:
            assert row.get("era_min_age") is not None and row.get("era_max_age") is not None, (
                f"{row['id']} uses {{era}} but is missing an age band"
            )
