"""Match offsets, never markup."""

import pytest

from evertold.search.highlight import ELLIPSIS, Snippet, make_snippet, mark_all


def test_mark_all_finds_every_occurrence() -> None:
    """All case-insensitive occurrences are returned as sorted tuples."""
    assert mark_all("Ruth and Ruth", ["ruth"]) == ((0, 4), (9, 13))


def test_mark_all_merges_overlaps() -> None:
    """Overlapping ranges are merged into a single span."""
    assert mark_all("Ruthie", ["ruth", "ruthie"]) == ((0, 6),)


def test_mark_all_is_case_insensitive() -> None:
    """Case is ignored when matching."""
    assert mark_all("RUTH", ["ruth"]) == ((0, 4),)


def test_mark_all_empty_term_ignored() -> None:
    """Empty terms are skipped."""
    assert mark_all("Ruth", ["", "ruth"]) == ((0, 4),)


def test_make_snippet_windows_around_first_match() -> None:
    """Snippet is windowed around the first match with ellipsis on trimmed sides."""
    body = ("a " * 200) + "ruth " + ("b " * 200)
    snippet = make_snippet(body, ["ruth"])
    assert "ruth" in snippet.text
    assert snippet.text.startswith(ELLIPSIS)
    assert snippet.text.endswith(ELLIPSIS)
    assert snippet.marks
    for s, e in snippet.marks:
        assert snippet.text[s:e].lower() == "ruth"


def test_make_snippet_no_match_returns_opening() -> None:
    """No match returns trimmed opening (or full text if short) without prefix ellipsis."""
    body = "a " * 200  # > 2 * SNIPPET_RADIUS
    snippet = make_snippet(body, ["ruth"])
    assert snippet.marks == ()
    assert not snippet.text.startswith(ELLIPSIS)
    assert snippet.text.endswith(ELLIPSIS)
    # The opening of the body, not a window from somewhere in the middle of it.
    opening = snippet.text.removesuffix(ELLIPSIS)
    assert body.strip().startswith(opening)


def test_make_snippet_collapses_whitespace() -> None:
    """Multiple whitespace is collapsed to single spaces."""
    body = "one\n\ntwo   three\tfour"
    snippet = make_snippet(body, ["two"])
    assert "\n" not in snippet.text
    assert "  " not in snippet.text


@pytest.mark.parametrize(
    "body,term",
    [
        ("short", "short"),  # Short body
        ("a " * 300, "a"),  # Long body
        ("ruth is cool", "ruth"),  # Term at position 0
        ("a b c ruth", "ruth"),  # Term at the end
        # One 500-char word with no space to snap a window to. Without the clamp in
        # make_snippet the word-boundary widening skips straight past the match and the
        # snippet comes back with no marks at all.
        (("x" * 250) + "ruth" + ("y" * 250), "ruth"),
    ],
)
def test_make_snippet_marks_stay_inside_text(body: str, term: str) -> None:
    """Marks are always valid indices inside the text and match the term."""
    snippet = make_snippet(body, [term])
    assert snippet.marks, "a body containing the term must come back marked"
    for s, e in snippet.marks:
        assert 0 <= s < e <= len(snippet.text)
        assert snippet.text[s:e].lower() == term.lower()


def test_make_snippet_short_body_untrimmed() -> None:
    """Short body with no match is returned as-is without ellipsis."""
    body = "short entry text"
    snippet = make_snippet(body, ["ruth"])
    assert snippet.text == body
    assert ELLIPSIS not in snippet.text
    assert snippet.marks == ()


def test_make_snippet_empty_body() -> None:
    """An empty body is not a match target and must not raise or fabricate an ellipsis."""
    snippet = make_snippet("", ["ruth"])
    assert snippet == Snippet(text="", marks=())


def test_make_snippet_whitespace_only_body() -> None:
    """Whitespace collapses to nothing before matching is even attempted."""
    snippet = make_snippet("   \n\t  ", ["ruth"])
    assert snippet.text == ""
    assert snippet.marks == ()


def test_make_snippet_term_longer_than_body() -> None:
    """A search term longer than the whole body simply never matches; no crash."""
    snippet = make_snippet("hi", ["a much longer search phrase than the body"])
    assert snippet.text == "hi"
    assert snippet.marks == ()


def test_make_snippet_radius_zero() -> None:
    """radius=0 still snaps to word boundaries and always keeps the match inside the window."""
    body = "a b c ruth d e f"
    snippet = make_snippet(body, ["ruth"], radius=0)
    assert "ruth" in snippet.text.lower()
    for s, e in snippet.marks:
        assert snippet.text[s:e].lower() == "ruth"


def test_mark_all_adjacent_spans_merge() -> None:
    """start == last_end is the merge boundary itself, not "overlapping" — still one span."""
    # "ab" at 0-2 and "bc" at 1-3 overlap; contrive two terms whose spans touch exactly at a
    # shared edge (end of one == start of the next) by matching adjacent slices directly.
    assert mark_all("ruthann", ["ruth", "ann"]) == ((0, 7),)


def test_mark_all_duplicate_terms_produce_one_span_per_hit() -> None:
    """A duplicated term in the list does not double-count or duplicate a span."""
    assert mark_all("Ruth and Ruth", ["ruth", "ruth"]) == ((0, 4), (9, 13))


def test_mark_all_single_character_term() -> None:
    """A one-character term still finds every occurrence, not just the first."""
    assert mark_all("a cat sat", ["a"]) == ((0, 1), (3, 4), (7, 8))


def test_mark_all_substring_terms_merge_regardless_of_list_order() -> None:
    """Merging is order-independent: the shorter term listed first still merges into one span."""
    assert mark_all("Ruthie", ["ruth", "ruthie"]) == mark_all("Ruthie", ["ruthie", "ruth"])


def test_make_snippet_multibyte_emoji_offsets_stay_code_point_aligned() -> None:
    """Offsets are Python code points. An emoji before the match must not shift the mark off
    the match it is supposed to cover — this is exactly what a TS port has to round-trip."""
    body = "🎂🎉 " + ("x " * 50) + "ruth" + (" y" * 50)
    snippet = make_snippet(body, ["ruth"])
    assert snippet.marks
    for s, e in snippet.marks:
        assert snippet.text[s:e].lower() == "ruth"
