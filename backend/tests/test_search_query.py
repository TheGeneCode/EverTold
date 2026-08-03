"""Turning typing into an FTS5 expression, safely."""

import pytest

from evertold.search.query import MAX_TOKENS, match_expression, tokens


def test_tokens_splits_on_punctuation() -> None:
    """Tokens are word characters only, lowercased."""
    assert tokens("mum's 60th - Ruth!") == ["mum", "s", "60th", "ruth"]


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
