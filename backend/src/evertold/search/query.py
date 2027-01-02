"""Turning what a person typed into something FTS5 will accept."""

import re

#: Runs of word characters. `[^\W_]` keeps unicode letters and digits and drops the
#: underscore, so "mum's 60th - Ruth" tokenises to ["mum", "s", "60th", "Ruth"].
_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)

#: Longer than any query a person types, and short enough that a pasted paragraph cannot
#: turn into a thousand-term AND that scans the whole index.
MAX_TOKENS = 12

#: Below this, a prefix match is more noise than help ("a*" matches everything).
MIN_PREFIX_LEN = 2

#: The FTS5 string delimiter, and its own escape when doubled inside one.
_QUOTE = '"'

#: A tag-shaped run: an angle bracket, then either a tag name (past an optional closing slash)
#: or the "!"/"?" that opens a comment, DOCTYPE, CDATA or processing instruction, then the
#: tag's insides up to its closing bracket.
#:
#: A letter or "!"/"?" is required so the arithmetic a person actually types survives — "born <
#: 1940" and "<3" are not tags and keep every character.
#:
#: The insides consume a quoted run whole, which is what lets a ">" *inside* an attribute value
#: be told apart from the one that closes the tag: without it, `<a title="a>b">blah` stops at
#: the wrong bracket and leaves `b">blah` behind, whose "b" is the very spurious token this
#: expression exists to remove. `[^<>"']` outside quotes keeps one stray bracket from swallowing
#: the rest of the query up to a later tag's close. A tag with an *unterminated* quote is not
#: matched at all and stays literal — malformed beyond guessing, and guessing wrong would eat
#: the words after it.
#:
#: The whitespace after an optional slash belongs to the slash's own group. Written as
#: `\s*/?\s*`, two adjacent runs could split the same spaces every possible way, and "<" plus a
#: long run of spaces took quadratic time.
_MARKUP_RE = re.compile(r"""<\s*(?:(?:/\s*)?[A-Za-z]|[!?])(?:"[^"]*"|'[^']*'|[^<>"'])*>""")


def without_markup(query: str) -> str:
    """`query` with tag-shaped runs removed, and the surrounding words left intact.

    Markup is never what somebody is searching for. Left in, `<b>blah</b>` tokenises to
    ["b", "blah", "b"] and the implicit AND below then demands a standalone "b" that no entry
    contains — so a memory holding "blah" is reported missing, while typing the word plainly
    finds it. The tag names are noise from a paste, not words a person means.

    Each tag becomes a space rather than nothing: dropping it outright would fuse "one<br>two"
    into the single fake word "onetwo" and match neither half.
    """
    return _MARKUP_RE.sub(" ", query)


def tokens(query: str) -> list[str]:
    """The words in `query`, capped. Lowercased — FTS5 and LIKE are both case-folding here."""
    return [token.lower() for token in _TOKEN_RE.findall(without_markup(query))][:MAX_TOKENS]


def match_expression(query: str) -> str | None:
    """An FTS5 MATCH expression, or None when there is nothing to search for.

    Every token is wrapped in double quotes. That is the whole safety story: a person typing
    `Ruth AND -1972` or `mum's 60th*` is describing what they remember, not writing a query
    language, and unquoted those words are FTS5 operators that raise `fts5: syntax error`.
    Quoted, they are literals. An embedded double quote is doubled, the standard FTS5 escape.

    The last token gets a trailing `*` so a search typed as far as "wedd" still finds
    "wedding" — searching is incremental in the UI, and a person should not have to finish a
    word to see something happen. Only the last, and only when it is long enough to be worth
    it: a leading `a*` matches the entire journal.

    Tokens are joined by spaces, which FTS5 reads as implicit AND. Every word must appear.
    """
    found = tokens(query)
    if not found:
        return None
    quoted = [f"{_QUOTE}{token.replace(_QUOTE, _QUOTE * 2)}{_QUOTE}" for token in found]
    if len(found[-1]) >= MIN_PREFIX_LEN:
        quoted[-1] = f"{quoted[-1]}*"
    return " ".join(quoted)
