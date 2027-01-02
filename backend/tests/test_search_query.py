"""Turning typing into an FTS5 expression, safely."""

import time

import pytest

from evertold.search.query import MAX_TOKENS, match_expression, tokens, without_markup


def test_tokens_splits_on_punctuation() -> None:
    """Tokens are word characters only, lowercased."""
    assert tokens("mum's 60th - Ruth!") == ["mum", "s", "60th", "ruth"]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("<b>blah</b>", " blah "),
        ("<B>blah</B >", " blah "),
        ("<span class='x'>Ruth</span>", " Ruth "),
        ("one<br>two", "one two"),
        # Not markup, and every character of it is what somebody typed.
        ("born < 1940", "born < 1940"),
        ("i <3 nan", "i <3 nan"),
        ("5 > 3", "5 > 3"),
        ("<b", "<b"),
        ("Ruth", "Ruth"),
        # Nested/doubled brackets: the inner "<b>" is the only run with a letter directly after
        # a "<", so it alone is matched and removed; the outer "<" and ">" have no letter next
        # to them and are not tag-shaped, so they survive.
        ("<<b>>", "< >"),
        # Whitespace on both sides of the tag name is still a tag.
        ("< b >", " "),
        # Unicode and astral characters inside a tag's content are consumed by `[^<>]*` like any
        # other non-bracket character — the tag name itself is checked, not what follows it.
        ("<b>café</b>", " café "),
        ("<b>🎂</b>", " 🎂 "),
        # A ">" inside a quoted attribute value does not end the tag. This is the reported bug
        # reached through a second door: matching up to the first ">" would leave `b">blah`, and
        # its "b" is the same spurious mandatory token as the original `<b>blah</b>`.
        ('<a title="a>b">blah', " blah"),
        ("<a title='a>b'>blah", " blah"),
        # Comments, DOCTYPE, CDATA and processing instructions are markup too, so they go whole
        # rather than tokenising into "x", "doctype" and friends.
        ("<!-- x -->blah", " blah"),
        ("<!DOCTYPE blah>", " "),
        ("<?xml version='1.0'?>Ruth", " Ruth"),
        # An unterminated quote is malformed past guessing, and a wrong guess would eat the words
        # after it — so the run stays literal rather than being consumed to the end of the query.
        ('<a title="x>Ruth', '<a title="x>Ruth'),
    ],
)
def test_without_markup_drops_tags_and_keeps_everything_else(raw: str, expected: str) -> None:
    """Tag-shaped runs become a space; arithmetic and half-typed brackets survive intact.

    The table is copied into `highlight.test.ts` against `stripMarkup`, the TS port. Change one,
    change both — a query the two normalise differently is the server and the device answering
    the same search differently the moment a reader goes offline.
    """
    assert without_markup(raw) == expected


def test_tokens_ignores_markup() -> None:
    """The reported bug: tag names must not become AND terms no entry can satisfy.

    Left in, `<b>blah</b>` tokenised to ["b", "blah", "b"], and the implicit AND then demanded a
    standalone "b" — so an entry holding "blah" was reported missing while typing the word
    plainly found it.
    """
    assert tokens("<b>blah</b>") == ["blah"]
    assert match_expression("<b>blah</b>") == match_expression("blah")


def test_tokens_ignores_markup_however_it_is_shaped() -> None:
    """Every markup shape reduces to the words a person meant, not the tag around them.

    Each of these is the reported bug reached by a different paste: an attribute value holding a
    ">", a comment, a declaration. Left in, every one of them contributes a mandatory AND term
    ("b", "x", "doctype") that no entry contains, and the memory is reported missing.
    """
    plain = match_expression("blah")
    for raw in ('<a title="a>b">blah', "<!-- note -->blah", "<b><i>blah</i></b>"):
        assert tokens(raw) == ["blah"], raw
        assert match_expression(raw) == plain, raw


def test_tokens_markup_only_query_has_nothing_to_search() -> None:
    """Markup and nothing else is like punctuation and nothing else: no tokens, no MATCH."""
    assert tokens("<b></b>") == []
    assert match_expression("<i><br></i>") is None


def test_tokens_caps_at_max() -> None:
    """Tokens over MAX_TOKENS are dropped."""
    query = " ".join([f"word{i}" for i in range(20)])
    assert len(tokens(query)) == MAX_TOKENS


def test_match_expression_quotes_every_token() -> None:
    """Tokens are wrapped in quotes and last token gets prefix star."""
    assert match_expression("Ruth AND wedding") == '"ruth" "and" "wedding"*'


def test_match_expression_neutralises_embedded_quotes() -> None:
    """Embedded double quotes are doubled; tokeniser drops quotes so they never survive."""
    # The tokeniser keeps only word characters, so a double quote can never survive into a
    # token. The doubling rule in match_expression is defence in depth.
    assert match_expression('say "hi"') == '"say" "hi"*'


def test_match_expression_no_prefix_star_on_short_last_token() -> None:
    """Last token under MIN_PREFIX_LEN gets no trailing star."""
    assert match_expression("ruth a") == '"ruth" "a"'


def test_match_expression_empty_for_punctuation_only() -> None:
    """Punctuation-only input yields None."""
    assert match_expression("!!! ...") is None


def test_tokens_empty_string_returns_empty_list() -> None:
    """No input, no tokens — and match_expression turns that into None, not a bad MATCH."""
    assert tokens("") == []
    assert match_expression("") is None


def test_tokens_unicode_letters_are_kept() -> None:
    """`[^\\W_]` keeps unicode letters, not just ASCII — a family is not English-only."""
    assert tokens("café Müller") == ["café", "müller"]


def test_tokens_digits_only() -> None:
    """A year typed alone ("1972") is a token like any other, not punctuation."""
    assert tokens("1972") == ["1972"]
    assert match_expression("1972") == '"1972"*'


@pytest.mark.parametrize(
    "last_token,expect_star",
    [
        ("a", False),  # 1 char: just below MIN_PREFIX_LEN
        ("ab", True),  # 2 chars: exactly at MIN_PREFIX_LEN
        ("abc", True),  # 3 chars: just above MIN_PREFIX_LEN
    ],
)
def test_match_expression_prefix_star_boundary(last_token: str, expect_star: bool) -> None:
    """The trailing `*` boundary is MIN_PREFIX_LEN itself, not "more than"."""
    expression = match_expression(f"ruth {last_token}")
    expected_tail = f'"{last_token}"*' if expect_star else f'"{last_token}"'
    assert expression == f'"ruth" {expected_tail}'


@pytest.mark.parametrize("count,expected_len", [(12, 12), (13, 12)])
def test_tokens_max_tokens_boundary(count: int, expected_len: int) -> None:
    """Exactly MAX_TOKENS survives whole; one more is still capped at MAX_TOKENS."""
    query = " ".join([f"word{i}" for i in range(count)])
    assert len(tokens(query)) == expected_len


def test_match_expression_very_long_single_token() -> None:
    """One pathological unbroken token still tokenises, quotes, and stars without error."""
    long_word = "a" * 5000
    expression = match_expression(long_word)
    assert expression == f'"{long_word}"*'


def test_match_expression_unicode_only_query() -> None:
    """Non-Latin scripts are not punctuation-only; they tokenise and quote like anything else."""
    assert match_expression("日本語") == '"日本語"*'


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("< / b >x", " x"),
        ("</ b>x", " x"),
        ("< /b>x", " x"),
        # Only one slash belongs to a closing tag.
        ("<//b>x", "<//b>x"),
        ("< / >x", "< / >x"),
    ],
)
def test_without_markup_spaces_around_the_closing_slash(raw: str, expected: str) -> None:
    assert without_markup(raw) == expected


def test_without_markup_is_linear_on_a_long_run_of_spaces() -> None:
    """Quadratic matching takes well over ten seconds here, linear a few milliseconds.

    The bound is loose so a busy machine cannot fail it.
    """
    hostile = "<" + " " * 50_000
    started = time.perf_counter()
    assert without_markup(hostile) == hostile
    assert time.perf_counter() - started < 2
