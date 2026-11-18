import { beforeEach, describe, expect, it } from 'vitest';
import type { MirrorJournal } from '#lib/sync/db.ts';
import { makeJournal } from '#lib/sync/test-helpers.ts';
import { selectedJournal } from '#lib/viewer/selectedJournal.svelte.ts';

/**
 * Pins the merge rule `settle()` adds on top of `pickSelectedJournal` (already covered on its
 * own in `selection.test.ts`): "in memory first, then whatever the device remembered" is the
 * `selectedId ?? readSelectedJournalId()` line, and nothing exercised that precedence directly —
 * every mounted spec seeds `localStorage` before the first mount, so memory and storage always
 * agreed by the time `settle()` ran. A regression that read storage unconditionally (dropping
 * the "in memory first" half) would still pass every one of those.
 */

const MARY = makeJournal({ id: 'j-mary', journaler_person_id: 'mary' });
const ALAN = makeJournal({ id: 'j-alan', journaler_person_id: 'alan' });

function journals(...rows: MirrorJournal[]): MirrorJournal[] {
	return rows;
}

beforeEach(() => {
	selectedJournal.forget();
	localStorage.clear();
});

describe('selectedJournal.settle', () => {
	it('keeps the in-memory choice over what storage remembers, while it is still reachable', () => {
		localStorage.setItem('evertold.viewer.journal', 'j-alan');
		selectedJournal.choose('j-mary');
		// choose() just wrote 'j-mary' over storage too, so undo that to prove settle() is
		// reading the in-memory value rather than storage happening to agree with it.
		localStorage.setItem('evertold.viewer.journal', 'j-alan');

		selectedJournal.settle(journals(MARY, ALAN));

		expect(selectedJournal.id).toBe('j-mary');
	});

	it('falls back to what storage remembers once the in-memory choice is forgotten', () => {
		// forget() only drops the in-memory answer (per its own docstring) — storage must still
		// hold the deliberate choice choose() wrote, for settle() to recover after a "reload".
		selectedJournal.choose('j-alan');
		selectedJournal.forget();

		selectedJournal.settle(journals(MARY, ALAN));

		expect(selectedJournal.id).toBe('j-alan');
	});

	it('clears a stale in-memory choice to null when nothing is reachable anymore', () => {
		selectedJournal.choose('j-mary');

		selectedJournal.settle(journals());

		expect(selectedJournal.id).toBeNull();
	});
});

describe('selectedJournal.choose', () => {
	it('overwrites whatever an older remembered id was, not just the in-memory value', () => {
		localStorage.setItem('evertold.viewer.journal', 'j-mary');

		selectedJournal.choose('j-alan');

		expect(localStorage.getItem('evertold.viewer.journal')).toBe('j-alan');
	});
});
