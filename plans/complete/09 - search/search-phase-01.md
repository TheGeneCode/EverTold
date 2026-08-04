# Plan: Search — Phase 1: Search core (backend)

## Phase Context

Phase 1 of 4. Phase 2 of the MVP shipped the `entry_fts` FTS5 index (external-content over
`entry`, `porter unicode61` tokenizer) with `entry_fts_ai` / `_ad` / `_au` triggers, and the
single visibility predicate `visible_entry_filter`. Nothing queries the index yet.

This phase builds the `evertold.search` package: turning a person's typing into a safe FTS5
MATCH expression, a highlighter that returns offsets rather than HTML, a pure ranking/merge
function, and the `search()` service that composes `visible_entry_filter`. No HTTP route —
that is phase 2. Strategy index: `plans/search/strategy-search.md`.

Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

Search is the last read path in the MVP that does not yet exist, and the only one that can
reach an entry by content rather than by navigation. That makes it the easiest place to leak:
a query that finds text first and checks permission second is one refactor away from checking
nothing. This phase makes the permission check structural — the FTS pass produces *candidate
rowids only*, and every candidate is re-resolved through `visible_entry_filter` before it
becomes a result.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The one visibility predicate | `from evertold.journals.visibility import visible_entry_filter` |
| "Compose the predicate, resolve `Journal` in a second query" | `backend/src/evertold/notifications/service.py:113-140` (`list_for`) |
| The FTS index and its triggers (already shipped) | `backend/alembic/versions/1312f37a0f4b_v1_schema.py:26-55` |
| Entry model, `answered_prompt_text` property | `from evertold.models import Entry, EntryStatus, Journal, LifeFact, Visibility` |
| Test factories | `backend/tests/factories.py` — `make_person`, `make_journal`, `make_audience`, `make_entry`, `make_grant`, `share_entry` |
| Session fixture | `backend/tests/conftest.py::db_session` |
| Service style (commit, `NotFoundError`, no oracle) | `backend/src/evertold/journals/service.py:381-420` (`list_entries`) |

## Approach

Two passes, merged. **Pass A** is FTS5: the person's typing is tokenised to word characters,
each token double-quoted (so `AND`, `-`, `*`, `:`, `NEAR` are data and never syntax) and the
last one suffixed `*` so typing that stopped mid-word still matches. That runs as a raw
`sa.text` subquery yielding `(rowid, bm25)` and nothing else. **Pass B** is a literal
`LIKE '%term%'` sweep over `entry.title` and `entry.body`, seeded both with the raw query and
with any `life_fact.name` that starts with it — porter stemming is unreliable on names, and
ARCHITECTURE.md §Search already calls for this pass. Both passes are unioned into `Candidate`
records and ordered by a pure `rank()` function; only then does one SQLAlchemy `select(Entry)`
carrying `visible_entry_filter` decide which of them the caller may actually see.

Highlighting is deliberately *not* FTS5's `snippet()`. It returns HTML, which would force
`{@html}` on user-authored bodies in Svelte — an XSS hole in the one field a family types
freely into. `highlight.py` returns `(start, end)` offsets into plain text instead, and phase
3 ports the same function to TypeScript so device results and server results look identical.

Rejected: pushing the whole thing into one SQL statement with `bm25()` in the `ORDER BY`. It
reads well and it is a trap — `visible_entry_filter`'s subqueries reference `Journal`
internally, so any query whose FROM grows a `Journal` auto-correlates them and silently breaks
the audience-membership check. Two queries, as `notifications/service.py` already does.

## Implementation Steps

### Step 1 — `backend/src/evertold/search/__init__.py` and `query.py`
**Model:** opus — the escaping rule is the difference between "no results" and `fts5: syntax error` in an elder's face.

Create `backend/src/evertold/search/__init__.py` containing only a module docstring:

```python
"""Search: finding a memory by what it says, without ever widening who may read it.

The package is split so the risky part is small. `query` turns typing into a MATCH
expression, `highlight` and `ranking` are pure functions with no database at all, and
`service` is the only module that touches SQL — which is the only module that can leak.
"""
```

Create `backend/src/evertold/search/query.py`:

```python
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
    quoted = [f'"{token.replace(chr(34), chr(34) * 2)}"' for token in found]
    if len(found[-1]) >= MIN_PREFIX_LEN:
        quoted[-1] = f"{quoted[-1]}*"
    return " ".join(quoted)
```

### Step 2 — `backend/src/evertold/search/highlight.py`
**Model:** opus — offset arithmetic that must round-trip exactly against a TS port in phase 3.

Create `backend/src/evertold/search/highlight.py`:

```python
"""Where the matches are, as offsets. Never as markup."""

from dataclasses import dataclass

#: How much text either side of the first match a snippet carries.
SNIPPET_RADIUS = 90

#: The character a trimmed snippet ends or begins with. A real ellipsis, not three dots:
#: a screen reader says "ellipsis" once instead of "dot dot dot".
ELLIPSIS = "…"


@dataclass(frozen=True)
class Snippet:
    """A piece of text plus where inside it the search terms fall.

    Offsets, not `<b>` tags, on purpose. The client renders a body a family member typed;
    handing it HTML would mean rendering that body through Svelte's `{@html}`, which is an
    injection hole in exactly the field with the least validation in the product. Offsets
    render as ordinary text nodes with `<mark>` around slices.

    `marks` are half-open `(start, end)` pairs into `text`, sorted, non-overlapping.
    """

    text: str
    marks: tuple[tuple[int, int], ...]


def mark_all(text: str, terms: list[str]) -> tuple[tuple[int, int], ...]:
    """Every case-insensitive occurrence of any term, merged where they overlap.

    Overlaps are real: searching "ruth ruthie" marks "Ruthie" twice from index 0, and two
    <mark> elements starting at the same offset would nest and double-emphasise. Merging
    keeps the output a flat, sorted list of disjoint ranges.
    """
    lowered = text.lower()
    spans: list[tuple[int, int]] = []
    for term in terms:
        if not term:
            continue
        needle = term.lower()
        start = lowered.find(needle)
        while start != -1:
            spans.append((start, start + len(needle)))
            start = lowered.find(needle, start + 1)

    if not spans:
        return ()
    spans.sort()
    merged = [spans[0]]
    for start, end in spans[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return tuple(merged)


def make_snippet(text: str, terms: list[str], radius: int = SNIPPET_RADIUS) -> Snippet:
    """A window of `text` around its first match, with the marks re-based into that window.

    With no match at all, the opening of the text is returned unmarked rather than nothing:
    a result found by title still has to show *something* of its body, and an empty card
    would read as a bug.

    The window is widened to word boundaries so a snippet never begins or ends mid-word,
    and an ellipsis is added on whichever side was actually cut. Whitespace is collapsed
    first — a body with hard-wrapped paragraphs would otherwise produce a snippet that is
    mostly newlines, and `entryPreview` on the client already collapses for the same reason.
    """
    collapsed = " ".join(text.split())
    marks = mark_all(collapsed, terms)

    if not marks:
        if len(collapsed) <= radius * 2:
            return Snippet(text=collapsed, marks=())
        cut = _back_to_space(collapsed, radius * 2)
        return Snippet(text=f"{collapsed[:cut].rstrip()}{ELLIPSIS}", marks=())

    first_start, first_end = marks[0]
    start = _forward_to_space(collapsed, max(0, first_start - radius))
    end = _back_to_space(collapsed, min(len(collapsed), first_end + radius))

    window = collapsed[start:end]
    prefix = ELLIPSIS if start > 0 else ""
    suffix = ELLIPSIS if end < len(collapsed) else ""
    shift = len(prefix) - start
    inside = tuple(
        (mark_start + shift, mark_end + shift)
        for mark_start, mark_end in marks
        if mark_start >= start and mark_end <= end
    )
    return Snippet(text=f"{prefix}{window}{suffix}", marks=inside)


def _forward_to_space(text: str, index: int) -> int:
    """Move `index` forward to just after the next space, so a window starts on a word."""
    if index <= 0:
        return 0
    space = text.find(" ", index)
    return index if space == -1 else space + 1


def _back_to_space(text: str, index: int) -> int:
    """Move `index` back to the previous space, so a window ends on a word."""
    if index >= len(text):
        return len(text)
    space = text.rfind(" ", 0, index)
    return index if space == -1 else space
```

### Step 3 — `backend/src/evertold/search/ranking.py`
**Model:** opus — the ordering rule is the feature ("title/name hits above body hits, recency as tiebreak").

Create `backend/src/evertold/search/ranking.py`:

```python
"""Merging two passes into one order. Pure — no session, no models."""

from dataclasses import dataclass
from datetime import datetime

#: A hit on a title or on a known person's name. What somebody searching for "Ruth"
#: almost always meant.
TIER_NAME = 0
#: A hit in the body only.
TIER_BODY = 1


@dataclass(frozen=True)
class Candidate:
    """One entry that matched, and how.

    Both passes produce these, which is what makes merging a sort rather than a special
    case. `fts_score` is SQLite's `bm25()`: **more negative is a better match**, and None
    means this candidate came from the literal pass only and FTS never saw it.
    """

    entry_id: str
    journal_id: str
    title_hit: bool
    name_hit: bool
    body_hit: bool
    fts_score: float | None
    created_at: datetime


def merge(*passes: list[Candidate]) -> list[Candidate]:
    """One Candidate per entry, OR-ing the hit flags and keeping the best `fts_score`.

    An entry found by both passes is one result, not two, and it keeps the evidence from
    both: the literal pass is what knows the title matched, the FTS pass is what knows how
    well the body did. Losing either would demote a result that deserves the top.
    """
    by_id: dict[str, Candidate] = {}
    for candidates in passes:
        for candidate in candidates:
            existing = by_id.get(candidate.entry_id)
            if existing is None:
                by_id[candidate.entry_id] = candidate
                continue
            by_id[candidate.entry_id] = Candidate(
                entry_id=existing.entry_id,
                journal_id=existing.journal_id,
                title_hit=existing.title_hit or candidate.title_hit,
                name_hit=existing.name_hit or candidate.name_hit,
                body_hit=existing.body_hit or candidate.body_hit,
                fts_score=_better(existing.fts_score, candidate.fts_score),
                created_at=existing.created_at,
            )
    return list(by_id.values())


def tier(candidate: Candidate) -> int:
    """Which band a candidate sorts in. Title and name hits outrank body hits, always."""
    return TIER_NAME if (candidate.title_hit or candidate.name_hit) else TIER_BODY


def rank(candidates: list[Candidate]) -> list[Candidate]:
    """Best first.

    The order is tier, then bm25, then recency, then id — and the last of those is not
    decoration. Two entries written in the same second with the same score would otherwise
    come back in whatever order the dict happened to hold them, and a search re-run after a
    keystroke would visibly reshuffle. Ids are UUIDv7, so descending id is also
    newest-first: the tiebreak agrees with the tiebreak above it instead of fighting it.

    A candidate FTS never scored sorts below every scored one *within its tier* — it matched
    literally, which is why it is here at all, but there is no evidence about how well.
    """
    return sorted(
        candidates,
        key=lambda candidate: (
            tier(candidate),
            0 if candidate.fts_score is not None else 1,
            candidate.fts_score if candidate.fts_score is not None else 0.0,
            -candidate.created_at.timestamp(),
            _descending(candidate.entry_id),
        ),
    )


def _better(left: float | None, right: float | None) -> float | None:
    """The stronger of two bm25 scores — the more negative one. None loses to any number."""
    if left is None:
        return right
    if right is None:
        return left
    return min(left, right)


def _descending(entry_id: str) -> tuple[int, ...]:
    """Sort key that orders strings descending inside an otherwise-ascending tuple key."""
    return tuple(-ord(character) for character in entry_id)
```

### Step 4 — `backend/src/evertold/search/service.py`
**Model:** opus — the only module that touches SQL, and therefore the only one that can leak.

Create `backend/src/evertold/search/service.py`. Full structure:

```python
"""The search query. One module, because it is the only one that can widen who reads what."""

import logging
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals.visibility import visible_entry_filter
from evertold.models import Entry, EntryStatus, Journal, LifeFact
from evertold.search import query as query_module
from evertold.search.highlight import Snippet, make_snippet, mark_all
from evertold.search.ranking import Candidate, merge, rank

logger = logging.getLogger(__name__)

#: How many entries one search may return. Family scale: nobody has 50 memories about Ruth,
#: and an elder scrolling past 50 has already given up. `truncated` tells the UI to say so.
MAX_HITS = 50

#: How many rowids the FTS pass may hand to the visibility check. Deliberately much larger
#: than MAX_HITS: the candidates are filtered *afterwards*, so a caller who may read only a
#: tenth of the journal still needs a deep candidate pool to get 50 results.
MAX_CANDIDATES = 500

#: How many life-fact names may seed the literal pass. A journal has a handful of people in
#: it; this only exists so a pathological fact table cannot turn one search into 200 LIKEs.
MAX_SEED_NAMES = 10


@dataclass(frozen=True)
class SearchHit:
    """One entry the caller may read, with the evidence for why it is here."""

    entry: Entry
    title_marks: tuple[tuple[int, int], ...]
    snippet: Snippet
    #: Life-fact names that put this entry in the results. Empty for an ordinary text hit.
    matched_names: tuple[str, ...]


@dataclass(frozen=True)
class SearchGroup:
    """Every hit from one journal, in rank order, under that journal's identity."""

    journal_id: str
    journal_title: str
    journaler_display_name: str
    hits: tuple[SearchHit, ...]


@dataclass(frozen=True)
class SearchResults:
    query: str
    groups: tuple[SearchGroup, ...]
    truncated: bool
```

Then the entry point:

```python
def search(session: Session, person_id: str, raw_query: str) -> SearchResults:
    """Every entry `person_id` may read that matches `raw_query`, grouped by journal.

    The shape of this function is the security argument. The two passes below produce
    **candidate ids and nothing else** — no titles, no bodies, no journal names. A single
    `select(Entry).where(visible_entry_filter(person_id))` then decides which of those ids
    become results, so an entry the caller cannot read cannot reach the response by any
    route, including a pass that was written later and forgot to check.

    `Journal` is resolved in a *second* query rather than joined here, for the reason
    `notifications.service.list_for` documents: the predicate's own subqueries reference
    `Journal` internally, and adding it to this query's FROM makes SQLAlchemy auto-correlate
    them to the outer copy and silently break the audience-membership check. `entry_fts` is
    safe to join because the predicate never mentions it.

    Trash is excluded for everybody. The predicate hands a Journaler their own trashed
    entries (that is what makes the 30-day restore window usable), but a search result is a
    thing you are being *offered*, and offering back a memory somebody put away is the app
    second-guessing them. Drafts are kept: an unfinished story is exactly what its writer is
    hunting for, and the predicate already gives drafts to nobody else.

    An empty or all-punctuation query returns no groups rather than everything.
    """
```

Body, in order:

1. `terms = query_module.tokens(raw_query)`; if empty, `return SearchResults(query=raw_query, groups=(), truncated=False)`.
2. `seed_names = _seed_names(session, person_id, raw_query)` — step described below.
3. `fts_candidates = _fts_pass(session, raw_query)`.
4. `literal_candidates = _literal_pass(session, raw_query, seed_names)`.
5. `candidates = rank(merge(fts_candidates, literal_candidates))`; if empty, return empty results.
6. Cap the candidate ids: `ordered_ids = [c.entry_id for c in candidates][:MAX_CANDIDATES]`.
7. The visibility query — the one that matters:

```python
    rows = session.execute(
        sa.select(Entry).where(
            Entry.id.in_(ordered_ids),
            Entry.deleted_at.is_(None),
            visible_entry_filter(person_id),
        )
    ).scalars()
    visible = {entry.id: entry for entry in rows}
```

8. Walk `candidates` in rank order, keep those present in `visible`, stop at `MAX_HITS`;
   `truncated = len(kept) == MAX_HITS and there were more visible candidates`.
9. Second query for journals, exactly as `notifications.service.list_for` does:

```python
    journals = {
        journal.id: journal
        for journal in session.execute(
            sa.select(Journal).where(Journal.id.in_({entry.journal_id for entry in kept}))
        ).scalars()
    }
```

10. Build each `SearchHit`: `title_marks = mark_all(entry.title or "", highlight_terms)`,
    `snippet = make_snippet(entry.body, highlight_terms)`, where
    `highlight_terms = [raw_query.strip(), *terms, *seed_names]` de-duplicated —
    the whole typed phrase first so "Ruth Ellen" marks as one span, not two.
    `matched_names` is the seed names that actually appear in title or body.
11. Group by `journal_id`, preserving rank order inside each group, and order the groups by
    their best hit's position so the strongest match's journal is first.

Private helpers:

```python
def _fts_pass(session: Session, raw_query: str) -> list[Candidate]:
    """Candidate rowids from the FTS5 index, with bm25 scores.

    Raw `sa.text` rather than an ORM construct because `entry_fts` is a virtual table with
    no model and `MATCH` has no SQLAlchemy operator. `.bindparams` keeps the expression a
    bound parameter — it is user input, and FTS5 has its own injectable grammar quite apart
    from SQL's.

    `bm25(entry_fts, 10.0, 1.0)` weights title ten times body: a memory *called* "Ruth's
    wedding" is a better answer than one that mentions Ruth in passing, and that ordering
    should not depend on the literal pass having also fired.

    A malformed expression is caught rather than raised. `match_expression` quotes every
    token so this should be unreachable, but the alternative to catching it is a 500 in
    front of somebody who typed a perfectly reasonable sentence.
    """
    expression = query_module.match_expression(raw_query)
    if expression is None:
        return []
    statement = sa.text(
        "SELECT e.id AS entry_id, e.journal_id AS journal_id, e.created_at AS created_at, "
        "       bm25(entry_fts, 10.0, 1.0) AS score, "
        "       highlight(entry_fts, 0, '', '') <> '' AS title_present "
        "FROM entry_fts JOIN entry AS e ON e.rowid = entry_fts.rowid "
        "WHERE entry_fts MATCH :expression "
        "ORDER BY score LIMIT :limit"
    ).bindparams(expression=expression, limit=MAX_CANDIDATES)
    try:
        rows = session.execute(statement).all()
    except sa.exc.OperationalError:
        logger.warning("FTS rejected %r; falling back to the literal pass", raw_query, exc_info=True)
        return []
    return [
        Candidate(
            entry_id=row.entry_id,
            journal_id=row.journal_id,
            title_hit=False,
            name_hit=False,
            body_hit=True,
            fts_score=float(row.score),
            created_at=_as_utc(row.created_at),
        )
        for row in rows
    ]
```

Note on that SQL: the `title_present` column is dropped — replace the SELECT list with
`e.id, e.journal_id, e.created_at, bm25(entry_fts, 10.0, 1.0) AS score` only. Whether the
title matched is decided by the literal pass, which knows the actual text; asking FTS the
same question through `highlight()` would give a stemmed answer that disagrees.

```python
def _literal_pass(
    session: Session, raw_query: str, seed_names: list[str]
) -> list[Candidate]:
    """Exact/prefix candidates from `entry.title` and `entry.body`.

    This pass exists because porter stemming is unreliable on names — the one thing families
    search for most. It runs the raw phrase and every seeded life-fact name as plain
    case-insensitive LIKEs, which is slower and dumber than FTS and, at family scale,
    entirely affordable.

    `title_hit` and `name_hit` are set here rather than inferred later: this is the only
    pass that has looked at the real, unstemmed text, so it is the only one that can say so.
    """


def _seed_names(session: Session, person_id: str, raw_query: str) -> list[str]:
    """Life-fact names that look like what was typed, from journals this person can reach.

    Scoped by a `visible_entry_filter`-backed subquery over the *journals* the caller has an
    entry in — not by reading `life_fact` freely. A fact name is family information ("Nan's
    sister was called Ruth"), and a stranger must not be able to confirm one exists by
    watching which queries return richer snippets.

    Prefix match, not substring: typing "Ruth" should seed "Ruth Ellen", but typing "an"
    should not seed every name containing those two letters.
    """


def _as_utc(value: object) -> datetime:
    """Raw-SQL `created_at` comes back as a naive string or datetime; re-attach UTC.

    `UTCDateTime` normalises to naive UTC on write and re-attaches on read, but only on the
    ORM path — this row came through `sa.text`, which bypasses the TypeDecorator entirely.
    Without this, `rank()` compares an aware datetime to a naive one and raises.
    """
```

### Step 5 — Pure-unit tests
**Model:** haiku — a full test file transcribed from the Tests table below, every case caught by pytest.

Create `backend/tests/test_search_query.py`, `backend/tests/test_search_highlight.py`, and
`backend/tests/test_search_ranking.py` from the Tests table. No fixtures needed — these three
modules import nothing but `evertold.search.{query,highlight,ranking}` and `datetime`.

### Step 6 — Service tests
**Model:** opus — the visibility assertions are the point of the phase.

Create `backend/tests/test_search_service.py` using the `db_session` fixture and
`backend/tests/factories.py`. Cover the Tests table's service rows.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_tokens_splits_on_punctuation` | `tokens("mum's 60th - Ruth!")` | `["mum", "s", "60th", "ruth"]` |
| `test_tokens_caps_at_max` | 20-word query | 12 tokens |
| `test_match_expression_quotes_every_token` | `match_expression("Ruth AND wedding")` | `'"ruth" "and" "wedding"*'` |
| `test_match_expression_escapes_embedded_quote` | `match_expression('say "hi"')` | each `"` doubled inside the quoted token; expression parses |
| `test_match_expression_no_prefix_star_on_short_last_token` | `match_expression("ruth a")` | ends `"a"`, no `*` |
| `test_match_expression_empty_for_punctuation_only` | `match_expression("!!! ...")` | `None` |
| `test_match_expression_accepts_fts_operators_as_literals` | run each of `-`, `*`, `NEAR`, `:`, `^` through a real `entry_fts MATCH` in `db_session` | no `OperationalError` |
| `test_mark_all_finds_every_occurrence` | `mark_all("Ruth and Ruth", ["ruth"])` | `((0,4),(9,13))` |
| `test_mark_all_merges_overlaps` | `mark_all("Ruthie", ["ruth", "ruthie"])` | `((0,6),)` — one span, not two |
| `test_mark_all_is_case_insensitive` | `mark_all("RUTH", ["ruth"])` | `((0,4),)` |
| `test_mark_all_empty_term_ignored` | `mark_all("Ruth", ["", "ruth"])` | `((0,4),)` |
| `test_make_snippet_windows_around_first_match` | 600-char body, match at 400 | text contains the match, starts and ends with `…`, marks re-based inside |
| `test_make_snippet_no_match_returns_opening` | body with no term present | opening of the body, `marks == ()`, no leading `…` |
| `test_make_snippet_collapses_whitespace` | body with `\n\n` and runs of spaces | single-spaced, no newline in output |
| `test_make_snippet_marks_stay_inside_text` | any body/term pair | every `(s,e)`: `0 <= s < e <= len(text)` and `text[s:e].lower() == term` |
| `test_make_snippet_short_body_untrimmed` | body shorter than `2*radius`, no match | whole body, no ellipsis either side |
| `test_merge_ors_hit_flags` | same id in two passes, one `title_hit`, one `body_hit` | one Candidate, both flags true |
| `test_merge_keeps_better_bm25` | same id with `-1.0` and `-5.0` | `fts_score == -5.0` |
| `test_rank_title_hit_beats_better_scoring_body_hit` | title-hit with `fts_score=None`, body-hit with `-9.0` | title-hit first |
| `test_rank_name_hit_shares_top_tier` | name-hit vs body-hit, same score | name-hit first |
| `test_rank_recency_breaks_score_tie` | two body hits, equal bm25, different `created_at` | newer first |
| `test_rank_is_stable_for_identical_candidates` | two candidates identical but for id | same order across 10 shuffled inputs |
| `test_search_finds_own_draft` | journaler with a draft mentioning "Ruth" | draft in results |
| `test_search_excludes_own_trash` | journaler trashes an entry mentioning "Ruth" | absent, though `visible_entry_filter` would allow it |
| `test_search_never_returns_private_entry_to_viewer` | granted viewer in default audience; private entry says "Ruth" | zero groups |
| `test_search_never_returns_ungranted_journal` | audience member with **no** grant; standing entry says "Ruth" | zero groups |
| `test_search_groups_by_journal` | one person granted on two journals, each with a "Ruth" entry (built through factories, since no endpoint can create the second grant) | two groups, correct names, hits in rank order |
| `test_search_name_pass_finds_unstemmed_name` | entry body "we visited Bessie"; `LifeFact(name="Bessie")`; query `"Bessie"` | hit present, `matched_names == ("Bessie",)` |
| `test_search_seed_names_scoped_to_readable_journals` | `LifeFact(name="Ruth")` on a journal the caller has no grant on | that name never seeds, no hits |
| `test_search_empty_query_returns_nothing` | any world, query `"   "` | `groups == ()`, `truncated is False` |
| `test_search_truncates_at_max_hits` | 60 visible matching entries | 50 hits, `truncated is True` |
| `test_search_edit_is_reflected` | publish entry "wedding", search hits; `patch` body to "harvest"; search again | old query misses, new query hits (proves the `_au` trigger) |

## Verification

```
cd backend && uv run pytest tests/test_search_query.py tests/test_search_highlight.py tests/test_search_ranking.py tests/test_search_service.py -x -q
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
just test-api
```

All three must be clean before phase 2. `just test-api` (not just the four new files) because
`search/service.py` imports `visible_entry_filter`, and a change there would surface in
`test_visibility_property.py` first.
