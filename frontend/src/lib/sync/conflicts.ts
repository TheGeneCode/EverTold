import { db, type MirrorEntry } from '#lib/sync/db.ts';
import { patchEntry, restoreEntry, trashEntry } from '#lib/sync/entries.ts';
import { getMirrorEntry, listConflicts, markConflictResolved } from '#lib/sync/mirror.ts';
import { readAuth } from '#lib/sync/session.ts';
import { strings } from '#lib/strings.ts';

export interface ConflictPair {
	/** The version that won on the server and is already in the journal. */
	kept: MirrorEntry;
	/** The losing edit the server preserved rather than merging away. */
	other: MirrorEntry;
}

/**
 * Conflict copies that still need a decision, each paired with the entry it forked from.
 *
 * A copy whose original is missing from the mirror is skipped rather than shown alone: a
 * one-sided "two versions" screen would be nonsense, and the next pull brings the original
 * back. It is never dropped from the mirror — nothing here deletes anything.
 *
 * A *trashed* original is not "missing" — the row is still in the mirror, just soft-deleted
 * (this happens when an import's archive re-offers an entry the Journaler has since trashed)
 * — so it still gets a pair. `keepOne` is what restores the surviving version out of the trash;
 * skipping the pair here would leave that copy permanently unresolvable, with no screen that
 * would ever show it.
 */
export async function pendingConflicts(): Promise<ConflictPair[]> {
	const auth = await readAuth(db);
	if (auth?.journal_id == null) return [];

	const pairs: ConflictPair[] = [];
	for (const other of await listConflicts(db, auth.journal_id)) {
		if (other.conflict_of_entry_id === null) continue;
		const kept = await getMirrorEntry(db, other.conflict_of_entry_id);
		if (kept !== undefined) pairs.push({ kept, other });
	}
	return pairs;
}

export function findPair(pairs: ConflictPair[], conflictId: string): ConflictPair | undefined {
	return pairs.find((pair) => pair.other.id === conflictId);
}

/**
 * The title the "(second version)" suffix hangs off.
 *
 * A blank title is not the same as an absent one but reads identically to the writer, so both
 * fall through — otherwise "Keep both" could produce a story called " (second version)".
 */
function baseTitle(pair: ConflictPair): string {
	for (const candidate of [pair.other.title, pair.kept.title]) {
		const trimmed = candidate?.trim();
		if (trimmed !== undefined && trimmed.length > 0) return trimmed;
	}
	return strings.journal.untitled;
}

/**
 * Keep both versions as separate stories.
 *
 * The copy is retitled so My Journal can tell two same-titled entries apart, and that patch
 * is what carries it out of the conflict state — a subsequent pull returning it with
 * `conflict_of_entry_id` cleared server-side is NOT assumed; instead the notice keys off the
 * copy having been resolved locally. Nothing is deleted on either side.
 */
export async function keepBoth(pair: ConflictPair): Promise<void> {
	await patchEntry(pair.other.id, {
		title: strings.conflicts.secondVersionSuffix(baseTitle(pair))
	});
	await markResolved(pair.other.id);
}

/**
 * Keep one version and move the other to the trash.
 *
 * `trashEntry` is a soft delete into the 30-day trash (CLAUDE.md: no hard deletes in v1), so
 * even the discarded choice is recoverable. `keeping` names the id the writer chose.
 */
export async function keepOne(pair: ConflictPair, keeping: string): Promise<void> {
	// Refuse an id that names neither version rather than silently falling into "keep the copy".
	// The resolution screen only ever passes one of the two, so this fires only on a caller bug —
	// and in this one place a caller bug that guesses wrong would rewrite or trash the wrong
	// memory. `act()` on the screen catches the throw and shows the generic error; the next sync
	// re-offers the choice.
	if (keeping !== pair.kept.id && keeping !== pair.other.id) {
		throw new Error(`keepOne: ${keeping} is neither version of this conflict`);
	}
	// `kept` is always the row that survives this decision, in both branches below. It is
	// usually already live, but an import's conflict pairs it against a Journaler-trashed
	// original (see `pendingConflicts`) — a choice made here must land the memory back in
	// the journal either way, not leave it sitting in the trash under a "resolved" conflict.
	if (pair.kept.deleted_at !== null) {
		await restoreEntry(pair.kept.id);
	}
	if (keeping === pair.kept.id) {
		await trashEntry(pair.other.id);
	} else {
		// They picked the copy: promote its text onto the entry that is already in the
		// journal, so links, shares, and the entry's place in the timeline all survive.
		await patchEntry(pair.kept.id, {
			title: pair.other.title,
			body: pair.other.body,
			occurred_precision: pair.other.occurred_precision,
			occurred_start: pair.other.occurred_start,
			occurred_end: pair.other.occurred_end,
			era_label: pair.other.era_label
		});
		await trashEntry(pair.other.id);
	}
	await markResolved(pair.other.id);
}

/**
 * Record the decision so the notice goes away and stays away.
 *
 * Two writes, because one is not enough. Flipping the row's derived `is_conflict` column makes
 * the banner disappear this instant; recording the id in `meta` is what keeps it gone, because
 * `conflict_of_entry_id` stays on the server's row forever and every later pull or push ack
 * rebuilds `is_conflict = 1` from it. Nothing here deletes anything on either side.
 *
 * This must run *after* the writes above: `putEntry` recomputes the flag, so patching the copy
 * would otherwise set it straight back to 1.
 */
async function markResolved(conflictId: string): Promise<void> {
	await markConflictResolved(db, conflictId);
	const row = await getMirrorEntry(db, conflictId);
	if (row === undefined) return;
	await db.entries.put({ ...row, is_conflict: 0 });
}
