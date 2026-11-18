import { strings } from '#lib/strings.ts';
import type { ChipState } from '#lib/sync/status.ts';

/**
 * What a screen reader hears about autosave, and — more importantly — what it does *not* hear.
 *
 * The visible chip flips `pending` → `shared` on every keystroke pause, and a polite live region
 * announces every one of those flips: one announcement per typing gap for as long as someone is
 * writing (UX-AUDIT Findings #6). The rule here is that the announced text carries settled
 * *outcomes* only. Re-settling at the same outcome writes back the identical string, the DOM does
 * not change, and nothing is announced — so a long dictation session is silent after the first save.
 *
 * The `pending` state is held, never cleared. Clearing to '' on each keystroke and writing the
 * outcome back on each settle would be the same two DOM changes per pause that this exists to
 * remove; the previous outcome standing for 1.2 seconds is the quieter and more useful lie.
 */

/** How long a save may sit unsettled before the silence itself becomes the wrong answer. */
export const STALL_AFTER_MS = 8000;

export interface AnnouncementInput {
	/** What the visible chip currently says. */
	chip: ChipState;
	/** True once the writer has changed something in this editing session. */
	edited: boolean;
	/** True when the current pending run has been unsettled for `STALL_AFTER_MS`. */
	stalled: boolean;
}

/**
 * The next live-region text, given what it currently says. Returning `previous` unchanged is the
 * silent case: the caller assigns it back and Svelte's equality check makes the write a no-op.
 */
export function nextAnnouncement(previous: string, input: AnnouncementInput): string {
	// Opening an old story must not greet somebody with "saved and shared" they did not ask for.
	if (!input.edited) return previous;
	if (input.chip === 'shared') return strings.editor.announceShared;
	if (input.chip === 'local') return strings.editor.announceSavedLocally;
	// A save that has not settled in eight seconds says so once; typing through it says nothing,
	// because the same string written twice is not a change.
	if (input.chip === 'pending' && input.stalled) return strings.editor.announceStillSaving;
	// `pending` (not yet stalled) and `hidden` (nothing written yet) both hold their ground.
	return previous;
}
