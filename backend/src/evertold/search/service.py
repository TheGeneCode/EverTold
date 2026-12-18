"""The search query. One module, because it is the only one that can widen who reads what."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals.visibility import visible_entry_filter
from evertold.models import Entry, Journal, LifeFact
from evertold.search import query as query_module
from evertold.search.highlight import Snippet, make_snippet, mark_all, to_utf16
from evertold.search.ranking import Candidate, merge, rank

logger = logging.getLogger(__name__)

#: How many entries one search may return. Family scale: nobody has 50 memories about Ruth,
#: and an elder scrolling past 50 has already given up. `truncated` tells the UI to say so.
MAX_HITS = 50

#: How many rowids the FTS pass may hand to the visibility check. Deliberately much larger
#: than MAX_HITS: the candidates are filtered *afterwards*, so a caller who may read only a
#: tenth of the journal still needs a deep candidate pool to get 50 results.
#:
#: The cap is applied *before* the visibility check, and that has a failure mode worth
#: naming: if more than 500 better-ranked candidates are all unreadable, a readable entry
#: sitting at rank 501 is dropped and the caller is told there is nothing, not that there
#: is more. Filtering first instead would mean running the predicate over every match in
#: the index. At family scale — one household, a few thousand entries — 500 unreadable
#: matches ahead of a readable one cannot happen; this is the number to raise if it ever
#: can. `test_search_candidate_pool_over_cap_can_drop_a_readable_entry` pins the shape.
MAX_CANDIDATES = 500

#: How many life-fact names may seed the literal pass. A journal has a handful of people in
#: it; this only exists so a pathological fact table cannot turn one search into 200 LIKEs.
MAX_SEED_NAMES = 10

#: Past this many rows in `entry`, the literal pass stops reading every body. Titles are still
#: LIKE-scanned in full (that is what tiers a memory *called* "Ruth's wedding" above one that
#: mentions her), but a body is only read if FTS already returned that entry — so the pass
#: still flags which FTS hits mention a seeded name, at the cost of at most MAX_CANDIDATES
#: bodies rather than all of them. What is given up past the gate: a body-only match FTS
#: cannot tokenize its way to (a fragment from the middle of a word).
#:
#: Why 5,000: with bodies the length of a written-out memory (~3.3KB), a name search's full
#: pass costs ~20ms per thousand entries, so 5,000 is about where it reaches 100ms. Below that,
#: full recall is cheap enough to keep. Gating does not make the pass flat. The title scan
#: still walks the table, and SQLite stores each title in the same row as its body. But
#: past the gate it costs a third to a fifth as much. Measurements:
#: `backend/tests/test_large_journal_perf.py`.
LITERAL_BODY_SCAN_MAX_ENTRIES = 5000

#: The escape character for LIKE patterns. A person searching for "100%" or "a_b" is typing
#: text, not wildcards, and unescaped those two characters quietly match everything.
_LIKE_ESCAPE = "\\"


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
    #: The query that was actually searched — what somebody typed, trimmed and with any
    #: tag-shaped runs removed (`query.without_markup`). It is echoed rather than dropped so
    #: the screen can name the words it really looked for instead of the ones it ignored.
    query: str
    groups: tuple[SearchGroup, ...]
    truncated: bool


def search(session: Session, person_id: str, raw_query: str) -> SearchResults:
    """Every entry `person_id` may read that matches `raw_query`, grouped by journal.

    The shape of this function is the security argument. The passes below produce
    **candidate ids and nothing else** — no titles, no bodies, no transcripts, no journal
    names. A single `select(Entry).where(visible_entry_filter(person_id))` then decides which
    of those ids become results, so an entry the caller cannot read cannot reach the response
    by any route, including a pass that was written later and forgot to check. The attachment
    text pass (`_attachment_text_pass`, spoken words and captions in `attachment_fts`) is one
    of those candidate-only passes: it maps an attachment to its entry's id and stops there.

    `Journal` is resolved in a *second* query rather than joined here, for the reason
    `notifications.service.list_for` documents: the predicate's own subqueries reference
    `Journal` internally, and adding it to this query's FROM makes SQLAlchemy auto-correlate
    them to the outer copy and silently break the audience-membership check. `entry_fts` and
    `attachment_fts` are safe to join because the predicate never mentions either.

    Trash is excluded for everybody. The predicate hands a Journaler their own trashed
    entries (that is what makes the 30-day restore window usable), but a search result is a
    thing you are being *offered*, and offering back a memory somebody put away is the app
    second-guessing them. Drafts are kept: an unfinished story is exactly what its writer is
    hunting for, and the predicate already gives drafts to nobody else.

    An empty or all-punctuation query returns no groups rather than everything.

    Markup is stripped once, here, and every pass below sees only what is left. Doing it at
    this door rather than inside each pass is what keeps them agreeing: the literal LIKE would
    otherwise still be hunting the exact string `<b>blah</b>` while FTS had moved on to the
    word, and the highlighter would mark every letter "b" in the body it returned.
    """
    searched = query_module.without_markup(raw_query).strip()
    terms = query_module.tokens(searched)
    if not terms:
        return SearchResults(query=searched, groups=(), truncated=False)

    seed_names = _seed_names(session, person_id, searched)
    # Transcript candidates join the FTS ones *before* `body_scope` is taken, so past the
    # body-scan gate the literal name scan still reads entries found only by their recordings.
    fts_candidates = _fts_pass(session, searched) + _attachment_text_pass(session, searched)
    body_scope = (
        [candidate.entry_id for candidate in fts_candidates]
        if _entry_count(session) > LITERAL_BODY_SCAN_MAX_ENTRIES
        else None
    )
    candidates = rank(
        merge(
            fts_candidates,
            _literal_pass(session, searched, seed_names, body_scope),
        )
    )
    if not candidates:
        logger.info("Search by %s matched nothing", person_id)
        return SearchResults(query=searched, groups=(), truncated=False)

    considered = candidates[:MAX_CANDIDATES]
    rows = session.execute(
        sa.select(Entry).where(
            Entry.id.in_([candidate.entry_id for candidate in considered]),
            Entry.deleted_at.is_(None),
            visible_entry_filter(person_id),
        )
    ).scalars()
    visible = {entry.id: entry for entry in rows}
    if not visible:
        logger.info("Search by %s matched %d entries, none readable", person_id, len(considered))
        return SearchResults(query=searched, groups=(), truncated=False)

    readable = [candidate for candidate in considered if candidate.entry_id in visible]
    kept = [visible[candidate.entry_id] for candidate in readable[:MAX_HITS]]
    truncated = len(readable) > MAX_HITS

    journals = {
        journal.id: journal
        for journal in session.execute(
            sa.select(Journal).where(Journal.id.in_({entry.journal_id for entry in kept}))
        ).scalars()
    }

    # The whole typed phrase first, so "Ruth Ellen" marks as one span rather than two
    # adjacent ones with a gap between them.
    highlight_terms = _unique([searched, *terms, *seed_names])

    grouped: dict[str, list[SearchHit]] = {}
    for entry in kept:
        hit = _build_hit(entry, highlight_terms, seed_names)
        grouped.setdefault(entry.journal_id, []).append(hit)

    logger.info(
        "Search by %s matched %d entries, %d readable, %d shown",
        person_id,
        len(considered),
        len(readable),
        len(kept),
    )
    return SearchResults(
        query=searched,
        # Insertion order is rank order — the first journal is the one holding the strongest
        # hit, because that hit is what created its bucket.
        groups=tuple(
            SearchGroup(
                journal_id=journal_id,
                journal_title=journals[journal_id].title,
                journaler_display_name=journals[journal_id].journaler_display_name,
                hits=tuple(hits),
            )
            for journal_id, hits in grouped.items()
        ),
        truncated=truncated,
    )


def _build_hit(entry: Entry, highlight_terms: list[str], seed_names: list[str]) -> SearchHit:
    """One result card's worth of evidence: where to mark, what to show, which names hit.

    Marks leave here in UTF-16 code units, not Python code points. `to_utf16` explains why;
    the short version is that the only consumer of an offset is a JavaScript `slice`, and the
    device-side highlighter cannot produce anything else. This is the boundary where the two
    are made to agree.
    """
    haystack = f"{entry.title or ''}\n{entry.body}".lower()
    title = entry.title or ""
    snippet = _snippet(entry, highlight_terms)
    return SearchHit(
        entry=entry,
        title_marks=to_utf16(title, mark_all(title, highlight_terms)),
        snippet=Snippet(text=snippet.text, marks=to_utf16(snippet.text, snippet.marks)),
        matched_names=tuple(name for name in seed_names if name.lower() in haystack),
    )


def _snippet(entry: Entry, highlight_terms: list[str]) -> Snippet:
    """The body's snippet, unless the body has no match and a recording's words or a caption do.

    A memory found only by what was said aloud, or by the line under a photo, has to show *why*
    it is here, or the card reads as a wrong answer. So when the body snippet carries no mark,
    the first live attachment whose transcript or caption does contain a term supplies the
    snippet instead. `entry.attachments` is already live rows only (the relationship's
    `deleted_at IS NULL` leg), so a trashed attachment's words cannot surface here. With no
    marked text either — a title-only hit, or a stemmed FTS match no literal term lands on —
    the unmarked body opening stays, as before.
    """
    body_snippet = make_snippet(entry.body, highlight_terms)
    if body_snippet.marks:
        return body_snippet
    for attachment in sorted(entry.attachments, key=lambda a: a.position):
        for text in (attachment.transcript, attachment.caption):
            if not text:
                continue
            found = make_snippet(text, highlight_terms)
            if found.marks:
                return found
    return body_snippet


def _fts_pass(session: Session, searched: str) -> list[Candidate]:
    """Candidate rowids from the FTS5 index, with bm25 scores.

    Raw `sa.text` rather than an ORM construct because `entry_fts` is a virtual table with
    no model and `MATCH` has no SQLAlchemy operator. `.bindparams` keeps the expression a
    bound parameter — it is user input, and FTS5 has its own injectable grammar quite apart
    from SQL's.

    `bm25(entry_fts, 10.0, 1.0)` weights title ten times body: a memory *called* "Ruth's
    wedding" is a better answer than one that mentions Ruth in passing, and that ordering
    should not depend on the literal pass having also fired.

    Whether the *title* matched is left to the literal pass, which has read the real text.
    Asking FTS the same question through `highlight()` would give a stemmed answer that
    disagrees with the one the snippet is built from.

    A malformed expression is caught rather than raised. `match_expression` quotes every
    token so this should be unreachable, but the alternative to catching it is a 500 in
    front of somebody who typed a perfectly reasonable sentence.
    """
    return _run_fts(
        session,
        searched,
        "SELECT e.id AS entry_id, e.journal_id AS journal_id, e.created_at AS created_at, "
        "       bm25(entry_fts, 10.0, 1.0) AS score "
        "FROM entry_fts JOIN entry AS e ON e.rowid = entry_fts.rowid "
        "WHERE entry_fts MATCH :expression "
        "ORDER BY score LIMIT :limit",
    )


def _attachment_text_pass(session: Session, searched: str) -> list[Candidate]:
    """Candidate entry ids whose live attachments' transcript or caption match, with bm25 scores.

    Ids only, like every pass: `search()`'s single visibility query decides what is readable.
    `a.deleted_at IS NULL` is the one filter this pass must apply itself — `attachment_fts`
    indexes trashed attachments too (the index mirrors row content), and the visibility query
    checks the *entry*, not the attachment, so a trashed attachment's words on a live entry
    would otherwise still find it. No `kind` filter: a transcript only exists on a recording,
    and a caption on any attachment is the Journaler's own words.

    A transcript or caption hit is a body hit: the words were the Journaler's, said or written
    under a photo instead of typed in the body. Several matching attachments on one entry give
    several candidates; `merge` folds them.

    Deliberately blind to the Steward's voice switches: turning recording or transcription
    off stops new work, it does not make words that already exist unfindable.
    """
    return _run_fts(
        session,
        searched,
        "SELECT e.id AS entry_id, e.journal_id AS journal_id, e.created_at AS created_at, "
        "       bm25(attachment_fts) AS score "
        "FROM attachment_fts JOIN attachment AS a ON a.rowid = attachment_fts.rowid "
        "                    JOIN entry AS e ON e.id = a.entry_id "
        "WHERE attachment_fts MATCH :expression "
        "  AND a.deleted_at IS NULL "
        "ORDER BY score LIMIT :limit",
    )


def _run_fts(session: Session, searched: str, sql: str) -> list[Candidate]:
    """Run one FTS5 candidate query; every row is a scored body hit.

    `sql` must select `entry_id`, `journal_id`, `created_at`, `score` and take the bound
    `:expression` and `:limit`. The `OperationalError` fallback is `_fts_pass`'s.
    """
    expression = query_module.match_expression(searched)
    if expression is None:
        return []
    statement = sa.text(sql).bindparams(expression=expression, limit=MAX_CANDIDATES)
    try:
        rows = session.execute(statement).all()
    except sa.exc.OperationalError:
        logger.warning("FTS rejected %r; falling back to the literal pass", searched, exc_info=True)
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


def _literal_pass(
    session: Session,
    searched: str,
    seed_names: list[str],
    body_scope: list[str] | None = None,
) -> list[Candidate]:
    """Exact/prefix candidates from `entry.title` and `entry.body`.

    This pass exists because porter stemming is unreliable on names — the one thing families
    search for most. It runs the searched phrase and every seeded life-fact name as plain
    case-insensitive LIKEs, which is slower and dumber than FTS and, at family scale,
    entirely affordable.

    `title_hit` and `name_hit` are set here rather than inferred later: this is the only
    pass that has looked at the real, unstemmed text, so it is the only one that can say so.

    `body_scope` is the LITERAL_BODY_SCAN_MAX_ENTRIES gate. None means one scan over every
    title and body. A list of ids (the caller passes FTS's candidates) splits the pass in two:
    a scan over titles only, then a primary-key lookup that reads just those bodies, to flag
    which FTS hits mention a seeded name. The lookup is skipped when no name was seeded,
    because FTS has already flagged its own hits as body hits. Two statements, not one with
    `id IN (...)` inside the scan: there SQLite tests the 500-item list against every row,
    which cost about half of what the gate saved.

    An empty `body_scope` reads no bodies at all. That is also what happens past the gate
    when FTS rejected the expression, so that fallback finds titles only.
    """
    phrase = searched.strip()
    name_patterns = [_contains(name) for name in seed_names]
    all_patterns = ([_contains(phrase)] if phrase else []) + name_patterns
    if not all_patterns:
        return []
    if body_scope is None:
        return _literal_scan(session, all_patterns, name_patterns, titles=True, bodies=True)

    title_candidates = _literal_scan(
        session, all_patterns, name_patterns, titles=True, bodies=False
    )
    if not (name_patterns and body_scope):
        return title_candidates
    # `merge` folds an entry found by both statements into one candidate.
    return title_candidates + _literal_scan(
        session, all_patterns, name_patterns, titles=False, bodies=True, only=body_scope
    )


def _literal_scan(
    session: Session,
    all_patterns: list[str],
    name_patterns: list[str],
    *,
    titles: bool,
    bodies: bool,
    only: list[str] | None = None,
) -> list[Candidate]:
    """One LIKE statement over the chosen columns, optionally restricted to `only` ids.

    A column not read contributes `false` to every flag, so a title-only scan can never
    claim a body hit it did not look for.
    """

    def matches(
        read: bool, column: sa.ColumnElement[str | None], patterns: list[str]
    ) -> sa.ColumnElement[bool]:
        if not (read and patterns):
            return sa.false()
        return sa.or_(*[_ilike(column, pattern) for pattern in patterns])

    title_hit = matches(titles, Entry.title, all_patterns)
    body_hit = matches(bodies, Entry.body, all_patterns)
    name_hit = sa.or_(
        matches(titles, Entry.title, name_patterns),
        matches(bodies, Entry.body, name_patterns),
    )

    statement = (
        sa.select(
            Entry.id,
            Entry.journal_id,
            Entry.created_at,
            title_hit.label("title_hit"),
            name_hit.label("name_hit"),
            body_hit.label("body_hit"),
        )
        .where(sa.or_(title_hit, body_hit))
        # Ordered so the MAX_CANDIDATES cap keeps the newest rather than an arbitrary page.
        .order_by(Entry.created_at.desc(), Entry.id.desc())
        .limit(MAX_CANDIDATES)
    )
    if only is not None:
        statement = statement.where(Entry.id.in_(only))
    rows = session.execute(statement).all()
    return [
        Candidate(
            entry_id=row.id,
            journal_id=row.journal_id,
            # A NULL title compares NULL, not false, so coerce here rather than trusting
            # three-valued logic to survive the trip into Python.
            title_hit=bool(row.title_hit),
            name_hit=bool(row.name_hit),
            body_hit=bool(row.body_hit),
            fts_score=None,
            created_at=_as_utc(row.created_at),
        )
        for row in rows
    ]


def _entry_count(session: Session) -> int:
    """Every row in `entry`, trash and every journal included, for the body-scan gate.

    Counted across the whole table rather than per journal or per reader, because the
    literal pass scans the whole table. It measures what the scan costs, not what anyone
    may see.
    """
    return session.execute(sa.select(sa.func.count()).select_from(Entry)).scalar_one()


def _seed_names(session: Session, person_id: str, searched: str) -> list[str]:
    """Life-fact names that look like what was typed, from journals this person can reach.

    Scoped by a `visible_entry_filter`-backed subquery over the *journals* the caller has an
    entry in — not by reading `life_fact` freely. A fact name is family information ("Nan's
    sister was called Ruth"), and a stranger must not be able to confirm one exists by
    watching which queries return richer snippets.

    Prefix match, not substring: typing "Ruth" should seed "Ruth Ellen", but typing "an"
    should not seed every name containing those two letters.

    Unconfirmed (`suggested`) facts seed too, unlike `prompts.facts.build_context`, which
    excludes them. The asymmetry is deliberate: there, a Viewer's guess would rewrite the
    question an elder is *asked*, so a wrong one does harm. Here the worst a wrong guess can
    do is widen a literal LIKE pass by one name — the results it produces still go through
    `visible_entry_filter` like everything else, so nothing becomes readable that was not.
    Someone hunting for a half-remembered name is exactly who the unconfirmed spelling helps.
    """
    prefix = searched.strip()
    if not prefix:
        return []

    readable_journals = (
        sa.select(Entry.journal_id).where(visible_entry_filter(person_id)).distinct()
    )
    names = session.execute(
        sa.select(LifeFact.name)
        .where(
            LifeFact.journal_id.in_(readable_journals),
            LifeFact.deleted_at.is_(None),
            _ilike(LifeFact.name, f"{_escape_like(prefix)}%"),
        )
        .distinct()
        # Deterministic, so which names survive the cap does not depend on row order.
        .order_by(LifeFact.name)
        .limit(MAX_SEED_NAMES)
    ).scalars()
    return list(names)


def _contains(value: str) -> str:
    """A LIKE pattern matching `value` anywhere, with its wildcards defused."""
    return f"%{_escape_like(value)}%"


def _escape_like(value: str) -> str:
    """Neutralise `%`, `_`, and the escape character itself inside a literal LIKE operand."""
    for character in (_LIKE_ESCAPE, "%", "_"):
        value = value.replace(character, f"{_LIKE_ESCAPE}{character}")
    return value


def _ilike(column: sa.ColumnElement[str | None], pattern: str) -> sa.ColumnElement[bool]:
    """Case-insensitive LIKE. `ilike` rather than `like` because SQLite's LIKE folds case
    for ASCII only, and a family's names are not guaranteed to be ASCII."""
    return column.ilike(pattern, escape=_LIKE_ESCAPE)


def _unique(values: list[str]) -> list[str]:
    """Order-preserving de-duplication, case-insensitive, dropping empties."""
    seen: set[str] = set()
    kept: list[str] = []
    for value in values:
        folded = value.lower()
        if not folded or folded in seen:
            continue
        seen.add(folded)
        kept.append(value)
    return kept


def _as_utc(value: object) -> datetime:
    """Raw-SQL `created_at` comes back as a naive string or datetime; re-attach UTC.

    `UTCDateTime` normalises to naive UTC on write and re-attaches on read, but only on the
    ORM path — this row came through `sa.text`, which bypasses the TypeDecorator entirely.
    Without this, `rank()` compares an aware datetime to a naive one and raises.
    """
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    parsed = datetime.fromisoformat(str(value))
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
