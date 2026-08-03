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


def tokens(query: str) -> list[str]:
    """The words in `query`, capped. Lowercased — FTS5 and LIKE are both case-folding here."""
    return [token.lower() for token in _TOKEN_RE.findall(query)][:MAX_TOKENS]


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
