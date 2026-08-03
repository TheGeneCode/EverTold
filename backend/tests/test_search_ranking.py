"""Merging two passes into one order."""

import itertools
from datetime import UTC, datetime

from evertold.search.ranking import Candidate, merge, rank


def candidate(
    entry_id: str,
    *,
    title_hit: bool = False,
    name_hit: bool = False,
    body_hit: bool = True,
    fts_score: float | None = None,
    created_at: datetime = datetime(2026, 1, 1, tzinfo=UTC),
) -> Candidate:
    """Helper to construct a Candidate with sensible defaults."""
    return Candidate(
        entry_id=entry_id,
        journal_id="j",
        title_hit=title_hit,
        name_hit=name_hit,
        body_hit=body_hit,
        fts_score=fts_score,
        created_at=created_at,
    )


def test_merge_ors_hit_flags() -> None:
    """Hit flags are ORed across passes for the same entry_id."""
    merged = merge(
        [candidate("e1", title_hit=True, body_hit=False)],
        [candidate("e1", title_hit=False, body_hit=True)],
    )
    assert len(merged) == 1
    assert merged[0].title_hit is True
    assert merged[0].body_hit is True


def test_merge_keeps_better_bm25() -> None:
    """More negative fts_score is kept when merging."""
    merged = merge(
        [candidate("e1", fts_score=-1.0)],
        [candidate("e1", fts_score=-5.0)],
    )
    assert len(merged) == 1
    assert merged[0].fts_score == -5.0


def test_rank_title_hit_beats_better_scoring_body_hit() -> None:
    """Title hit sorts before body hit even with worse fts_score."""
    title_hit = candidate("e1", title_hit=True, fts_score=None)
    body_hit = candidate("e2", title_hit=False, body_hit=True, fts_score=-9.0)
    ranked = rank([body_hit, title_hit])
    assert ranked[0] == title_hit


def test_rank_name_hit_shares_top_tier() -> None:
    """Name hit and title hit are in the same tier and sort by score."""
    name_hit = candidate("e1", name_hit=True, fts_score=-5.0)
    body_hit = candidate("e2", body_hit=True, fts_score=-5.0)
    ranked = rank([body_hit, name_hit])
    assert ranked[0] == name_hit


def test_rank_recency_breaks_score_tie() -> None:
    """Newer entry sorts first when scores and tier are equal."""
    older = candidate(
        "e1",
        body_hit=True,
        fts_score=-5.0,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    newer = candidate(
        "e2",
        body_hit=True,
        fts_score=-5.0,
        created_at=datetime(2026, 1, 2, tzinfo=UTC),
    )
    ranked = rank([older, newer])
    assert ranked[0] == newer


def test_rank_is_stable_for_identical_candidates() -> None:
    """Identical candidates (except entry_id) sort consistently regardless of input order."""
    c1 = candidate("id_a", body_hit=True, fts_score=-5.0)
    c2 = candidate("id_b", body_hit=True, fts_score=-5.0)
    results = []
    for perm in itertools.permutations([c1, c2]):
        results.append([c.entry_id for c in rank(list(perm))])
    # All permutations should yield the same order
    assert all(r == results[0] for r in results)


def test_merge_with_no_passes_returns_empty() -> None:
    """Zero passes (both queries came back empty) is a valid, non-crashing input."""
    assert merge() == []


def test_rank_empty_list_returns_empty() -> None:
    """Nothing to rank is not an error."""
    assert rank([]) == []


def test_rank_zero_score_is_not_treated_as_missing() -> None:
    """`fts_score=0.0` is a real, falsy-but-present score. It must outrank an entry FTS never
    scored at all within the same tier, not be mistaken for "no score" by an `if score:` bug."""
    scored_zero = candidate("e1", body_hit=True, fts_score=0.0)
    never_scored = candidate("e2", body_hit=True, fts_score=None)
    ranked = rank([never_scored, scored_zero])
    assert ranked[0] == scored_zero


def test_merge_keeps_zero_score_over_none() -> None:
    """merge()'s `_better` must not let a later None pass silently erase a real 0.0 score."""
    merged = merge(
        [candidate("e1", fts_score=0.0)],
        [candidate("e1", fts_score=None)],
    )
    assert merged[0].fts_score == 0.0


def test_rank_identical_created_at_breaks_tie_by_id_descending() -> None:
    """Same tier, score, and timestamp: the id tiebreak alone must decide, deterministically."""
    same_time = datetime(2026, 1, 1, tzinfo=UTC)
    low_id = candidate("aaa", body_hit=True, fts_score=-1.0, created_at=same_time)
    high_id = candidate("zzz", body_hit=True, fts_score=-1.0, created_at=same_time)
    ranked = rank([low_id, high_id])
    assert [c.entry_id for c in ranked] == ["zzz", "aaa"]


def test_rank_ids_differing_in_length_still_sort_descending() -> None:
    """An id that is a strict prefix of another must not invert the tiebreak.

    `_descending` negates each code point and lets tuple comparison do the rest. Without its
    trailing sentinel, Python would rank the shorter tuple as "less" whenever it is a strict
    prefix, putting the *shorter* id first — backwards from descending. Not reachable in
    production (entry ids are fixed-length UUIDv7); asserted so a future id format change
    cannot silently invert the tiebreak.
    """
    same_time = datetime(2026, 1, 1, tzinfo=UTC)
    short_id = candidate("id_a", body_hit=True, fts_score=-1.0, created_at=same_time)
    long_id = candidate("id_aa", body_hit=True, fts_score=-1.0, created_at=same_time)
    ranked = rank([short_id, long_id])
    assert [c.entry_id for c in ranked] == ["id_aa", "id_a"]
