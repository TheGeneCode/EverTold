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
    """Sort key that orders strings descending inside an otherwise-ascending tuple key.

    The trailing `1` is what makes this correct for ids of different lengths. Negated code
    points are all `<= 0`, so a shorter key that is a strict prefix of a longer one would
    otherwise compare *less* — putting the shorter id first, the opposite of descending.
    The sentinel is larger than any negated code point, so the longer id wins the position.
    Entry ids are fixed-length UUIDv7 today and never hit that case; this keeps the function
    honest about what its name claims if that ever changes.
    """
    return tuple(-ord(character) for character in entry_id) + (1,)
