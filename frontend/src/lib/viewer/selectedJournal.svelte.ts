import type { MirrorJournal } from '#lib/sync/db.ts';
import {
	pickSelectedJournal,
	readSelectedJournalId,
	writeSelectedJournalId
} from '#lib/viewer/selection.ts';

/**
 * Whose journal this Viewer is currently pointed at — held reactively, in one place, for the
 * whole shell.
 *
 * The shell's header switcher and the Ask screen used to keep a copy each: both seeded once at
 * mount from `readSelectedJournalId()`, both wrote back through `writeSelectedJournalId()`, and
 * neither ever read the other again. Storage was a write-only sink, so the two copies diverged
 * the moment either control was used, and `/ask` ended up showing two identically labelled
 * "Whose journal?" pickers that could name different people — a follow-up question addressed to
 * the wrong grandparent (BACKLOG.md #21). Same defect shape as the one `authState.svelte.ts`
 * exists to cure: state copied out once in `onMount` and never looked at again.
 *
 * So this module is the single answer, and `selection.ts` stays what it was — the pure rules
 * (which journals are readable, which remembered id still is, where the choice is persisted)
 * with no reactive state of their own, testable without mounting anything.
 *
 * `$state.raw` because the value is a plain string: there is nothing to deep-proxy, and the
 * `.svelte.ts` extension plus the getter object are what make the binding — not the value —
 * cross a module boundary. See `authState.svelte.ts` for the same two requirements spelled out.
 */
let selectedId = $state.raw<string | null>(null);

export const selectedJournal = {
	get id(): string | null {
		return selectedId;
	},

	/**
	 * Settle on a journal now that the reachable list is known, keeping whatever is already
	 * chosen — in memory first, then whatever the device remembered — while it is still
	 * reachable. A revoked grant falls back to the first journal rather than to nothing, per
	 * `pickSelectedJournal`.
	 *
	 * Deliberately not persisted: settling is the app working out where an existing choice
	 * lands, not the reader making one.
	 */
	settle(journals: readonly MirrorJournal[]): void {
		selectedId = pickSelectedJournal(journals, selectedId ?? readSelectedJournalId())?.id ?? null;
	},

	/**
	 * A deliberate choice — the header switcher, or arriving at `/ask?about=` a story, which
	 * points the whole shell at that story's journal so the header, the Journal tab and the
	 * composer never name different people.
	 */
	choose(journalId: string): void {
		selectedId = journalId;
		writeSelectedJournalId(journalId);
	},

	/**
	 * Drop the in-memory answer without touching what the device remembers. Module-level state
	 * outlives any one mount, so specs reset it between cases the way they reset `authState`.
	 */
	forget(): void {
		selectedId = null;
	}
};
