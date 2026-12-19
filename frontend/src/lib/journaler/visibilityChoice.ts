import type { Entry, Visibility } from '#lib/api/entries.ts';
import { strings } from '#lib/strings.ts';

/**
 * Pure decision logic for the visibility picker.
 *
 * This lives outside `VisibilityOverride.svelte` because it decides who can read a memory,
 * and there is no component test harness in v1 (Vitest runs in the `node` environment). A
 * bug here is silent and severe in both directions — an entry shared with nobody while the
 * badge claims otherwise, or an entry shared wider than the writer chose — so the rules are
 * pinned by unit tests rather than by a Playwright run that only sees the happy path.
 */

export type VisibilityTargets = { audience_ids: string[]; person_ids: string[] };

export type VisibilityDecision = {
	/** Whether the individual-picking checkbox list stays on screen. */
	customMode: boolean;
	/** Whether the pending audience/person selection should be discarded. */
	clearSelection: boolean;
	/** Inline notice copy, or null. Never a dialog (§13). */
	notice: string | null;
	/** What to PUT, or null when nothing needs saving. */
	save: { visibility: Visibility; targets: VisibilityTargets } | null;
};

const NO_TARGETS: VisibilityTargets = { audience_ids: [], person_ids: [] };

/**
 * The selection the picker opens with: the entry's current share targets when it is `custom`
 * and the server disclosed them, otherwise nothing. Ids the readers list cannot show (a person
 * whose grant was revoked) are kept on purpose. Re-sending them preserves the writer's earlier
 * choice (`journals/service.py::set_visibility`). Returns fresh arrays, so mutating the
 * selection never mutates the mirrored entry.
 */
export function initialSelection(
	entry: Pick<Entry, 'visibility' | 'audience_ids' | 'person_ids'>
): VisibilityTargets {
	if (entry.visibility !== 'custom') return { audience_ids: [], person_ids: [] };
	return {
		audience_ids: [...(entry.audience_ids ?? [])],
		person_ids: [...(entry.person_ids ?? [])]
	};
}

function isEmpty(targets: VisibilityTargets): boolean {
	return targets.audience_ids.length === 0 && targets.person_ids.length === 0;
}

/**
 * What a tap on a visibility radio (or a share-target checkbox) should do.
 *
 * @param current The entry's visibility as the server last confirmed it.
 * @param chosen The option the writer just tapped.
 * @param selection The audiences/people currently ticked.
 */
export function decideVisibility(
	current: Visibility,
	chosen: Visibility,
	selection: VisibilityTargets
): VisibilityDecision {
	if (chosen !== 'custom') {
		return {
			customMode: false,
			clearSelection: true,
			notice: null,
			// Re-saving the visibility the entry already has would only burn a rev, which
			// pushes a phantom change to every synced client.
			save: current === chosen ? null : { visibility: chosen, targets: NO_TARGETS }
		};
	}

	if (isEmpty(selection)) {
		// Saving `custom` with nothing picked would publish to nobody while looking shared.
		// Fall back to private and say so — but stay in the picking state, or there would be
		// no way to ever pick anyone.
		return {
			customMode: true,
			clearSelection: false,
			notice: strings.publish.emptyCustomFallback,
			save: current === 'private' ? null : { visibility: 'private', targets: NO_TARGETS }
		};
	}

	// Always saved, even when the entry is already `custom`: the targets themselves may have
	// changed, and `set_visibility` is replace-all.
	return {
		customMode: true,
		clearSelection: false,
		notice: null,
		save: { visibility: 'custom', targets: selection }
	};
}
