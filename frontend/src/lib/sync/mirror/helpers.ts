import { afterEach, beforeEach } from 'vitest';
import type { EvertoldDb } from '#lib/sync/db.ts';
import type { PullResponse } from '#lib/sync/mirror.ts';
import { freshDb } from '#lib/sync/test-helpers.ts';

/** Shared setup for the `mirror/*.test.ts` specs, one file per concern of `#lib/sync/mirror.ts`. */

/**
 * Registers hooks that hand each test a database no other test can reach, and delete it
 * afterwards. Call once at a spec's top level: `withFreshDb((fresh) => (db = fresh));`.
 */
export function withFreshDb(assign: (db: EvertoldDb) => void): void {
	let db: EvertoldDb;

	beforeEach(() => {
		db = freshDb();
		assign(db);
	});

	afterEach(async () => {
		await db.delete();
	});
}

/** An empty pull page; override only what the test is about. */
export function page(overrides: Partial<PullResponse> = {}): PullResponse {
	return {
		entries: [],
		prompts: [],
		facts: [],
		reactions: [],
		entry_tombstones: [],
		prompt_tombstones: [],
		fact_tombstones: [],
		reaction_tombstones: [],
		new_cursor: 0,
		has_more: false,
		...overrides
	};
}
