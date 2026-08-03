/**
 * Merging passes into one order, ported from `backend/src/evertold/search/ranking.py`.
 *
 * Same duplication argument as `highlight.ts`: an order that differs between the server and
 * the device is a result list that reshuffles itself when a reader reconnects. The Python test
 * table is copied into `ranking.test.ts`; change one, change both.
 */

/**
 * A hit on a title or on a known person's name. What somebody searching for "Ruth"
 * almost always meant.
 */
export const TIER_NAME = 0;
/** A hit in the body only. */
export const TIER_BODY = 1;

/**
 * One entry that matched, and how.
 *
 * `fts_score` is SQLite's `bm25()`: **more negative is a better match**, and `null` means this
 * candidate was never scored. On this side it is *always* `null` — the mirror is a Dexie table
 * with no FTS index, so nothing on the device can produce a bm25 number. The field exists so
 * the two implementations are one algorithm rather than two, and so the tiebreaks below read
 * the same in both places; do not go hunting for where the device sets it.
 */
export interface Candidate {
	readonly entry_id: string;
	readonly journal_id: string;
	readonly title_hit: boolean;
	readonly name_hit: boolean;
	readonly body_hit: boolean;
	readonly fts_score: number | null;
	/** ISO-8601, as every mirror row carries it. Python's original holds a `datetime`. */
	readonly created_at: string;
}

/**
 * One Candidate per entry, OR-ing the hit flags and keeping the best `fts_score`.
 *
 * An entry found by both passes is one result, not two, and it keeps the evidence from
 * both: the literal pass is what knows the title matched, the FTS pass is what knows how
 * well the body did. Losing either would demote a result that deserves the top.
 */
export function merge(...passes: readonly (readonly Candidate[])[]): Candidate[] {
	const byId = new Map<string, Candidate>();
	for (const candidates of passes) {
		for (const candidate of candidates) {
			const existing = byId.get(candidate.entry_id);
			if (existing === undefined) {
				byId.set(candidate.entry_id, candidate);
				continue;
			}
			byId.set(candidate.entry_id, {
				entry_id: existing.entry_id,
				journal_id: existing.journal_id,
				title_hit: existing.title_hit || candidate.title_hit,
				name_hit: existing.name_hit || candidate.name_hit,
				body_hit: existing.body_hit || candidate.body_hit,
				fts_score: better(existing.fts_score, candidate.fts_score),
				created_at: existing.created_at
			});
		}
	}
	return [...byId.values()];
}

/** Which band a candidate sorts in. Title and name hits outrank body hits, always. */
export function tier(candidate: Candidate): number {
	return candidate.title_hit || candidate.name_hit ? TIER_NAME : TIER_BODY;
}

/**
 * Best first.
 *
 * The order is tier, then bm25, then recency, then id — and the last of those is not
 * decoration. Two entries written in the same second with the same score would otherwise
 * come back in whatever order the map happened to hold them, and a search re-run after a
 * keystroke would visibly reshuffle. Ids are UUIDv7, so descending id is also newest-first:
 * the tiebreak agrees with the tiebreak above it instead of fighting it.
 *
 * A candidate FTS never scored sorts below every scored one *within its tier* — it matched
 * literally, which is why it is here at all, but there is no evidence about how well.
 */
export function rank(candidates: readonly Candidate[]): Candidate[] {
	return [...candidates].sort(compare);
}

function compare(left: Candidate, right: Candidate): number {
	const byTier = tier(left) - tier(right);
	if (byTier !== 0) return byTier;

	// Explicit `!== null`, never truthiness: `0.0` is a real bm25 score and must outrank an
	// entry FTS never saw, not be mistaken for a missing one.
	const byScored = (left.fts_score !== null ? 0 : 1) - (right.fts_score !== null ? 0 : 1);
	if (byScored !== 0) return byScored;
	if (left.fts_score !== null && right.fts_score !== null && left.fts_score !== right.fts_score) {
		return left.fts_score - right.fts_score;
	}

	const byRecency = writtenAt(right) - writtenAt(left);
	if (byRecency !== 0) return byRecency;

	// Descending id. Plain string comparison is enough here, unlike Python's `_descending`,
	// which needs a sentinel because negating code points inverts the prefix rule; comparing
	// the strings directly already puts "id_aa" ahead of its prefix "id_a".
	if (left.entry_id === right.entry_id) return 0;
	return left.entry_id > right.entry_id ? -1 : 1;
}

/** Milliseconds, or 0 for a timestamp that will not parse — an unorderable row sorts last. */
function writtenAt(candidate: Candidate): number {
	const parsed = Date.parse(candidate.created_at);
	return Number.isNaN(parsed) ? 0 : parsed;
}

/** The stronger of two bm25 scores — the more negative one. `null` loses to any number. */
function better(left: number | null, right: number | null): number | null {
	if (left === null) return right;
	if (right === null) return left;
	return Math.min(left, right);
}
