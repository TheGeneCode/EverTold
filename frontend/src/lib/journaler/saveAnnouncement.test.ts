/**
 * A returned-unchanged string is a DOM write Svelte discards—so silence is the entire point.
 * The test suite checks that the silent cases (when announcement stays previous) happen exactly
 * when they should, because a dropped announcement costs a screen-reader user information, and an
 * accidental repetition costs them a confusing re-announcement of something they already heard.
 */

import { describe, expect, it } from 'vitest';
import { nextAnnouncement, STALL_AFTER_MS } from '#lib/journaler/saveAnnouncement.ts';
import { strings } from '#lib/strings.ts';

describe('nextAnnouncement', () => {
	it('says nothing until the writer has changed something', () => {
		const result = nextAnnouncement('', { chip: 'shared', edited: false, stalled: false });
		expect(result).toBe('');
	});

	it('announces the outcome once the first save settles', () => {
		const result = nextAnnouncement('', { chip: 'shared', edited: true, stalled: false });
		expect(result).toBe(strings.editor.announceShared);
	});

	it('returns the identical string when the same outcome settles again', () => {
		const result = nextAnnouncement(strings.editor.announceShared, {
			chip: 'shared',
			edited: true,
			stalled: false
		});
		expect(result).toBe(strings.editor.announceShared);
	});

	it('holds the previous outcome while a save is pending', () => {
		const result = nextAnnouncement(strings.editor.announceShared, {
			chip: 'pending',
			edited: true,
			stalled: false
		});
		expect(result).toBe(strings.editor.announceShared);
		expect(result).not.toBe('');
		expect(result).not.toBe(strings.editor.savingPending);
	});

	it('announces the on-device outcome when the save has not shared yet', () => {
		const result = nextAnnouncement(strings.editor.announceShared, {
			chip: 'local',
			edited: true,
			stalled: false
		});
		expect(result).toBe(strings.editor.announceSavedLocally);
	});

	it('announces a stalled save, then stays quiet while it is still stalled', () => {
		const firstResult = nextAnnouncement('', {
			chip: 'pending',
			edited: true,
			stalled: true
		});
		expect(firstResult).toBe(strings.editor.announceStillSaving);

		const secondResult = nextAnnouncement(firstResult, {
			chip: 'pending',
			edited: true,
			stalled: true
		});
		expect(secondResult).toBe(strings.editor.announceStillSaving);

		expect(STALL_AFTER_MS).toBe(8000);
	});

	it('announces the outcome when a stalled save finally settles', () => {
		const result = nextAnnouncement(strings.editor.announceStillSaving, {
			chip: 'shared',
			edited: true,
			stalled: false
		});
		expect(result).toBe(strings.editor.announceShared);
	});

	it('announces the on-device outcome when a stalled save settles locally, not shared', () => {
		// Symmetric to the shared case above: a stall can resolve to either settled outcome,
		// and the reducer must not special-case "shared" as the only way out of stalled.
		const result = nextAnnouncement(strings.editor.announceStillSaving, {
			chip: 'local',
			edited: true,
			stalled: false
		});
		expect(result).toBe(strings.editor.announceSavedLocally);
	});

	it('stays silent through the very first pending run, before anything has ever settled', () => {
		// Distinct from "holds the previous outcome while a save is pending" above: there is no
		// previous outcome yet to hold. The empty string must stay empty, not be mistaken for
		// "no change" against some other value.
		const result = nextAnnouncement('', { chip: 'pending', edited: true, stalled: false });
		expect(result).toBe('');
	});

	it('does not leak a stale stalled flag across a settle-then-resume cycle', () => {
		// The full lifecycle the component's two effects are responsible for keeping in sync:
		// a stall is announced, the save then settles (which must reset `stalled` before the
		// next pending run), and a brand-new pending run starts fresh — quiet, not immediately
		// re-announcing "still saving" from the previous run's flag.
		const stalled = nextAnnouncement('', { chip: 'pending', edited: true, stalled: true });
		expect(stalled).toBe(strings.editor.announceStillSaving);

		const settled = nextAnnouncement(stalled, { chip: 'local', edited: true, stalled: false });
		expect(settled).toBe(strings.editor.announceSavedLocally);

		// A fresh edit starts a new pending run with a fresh (unstalled) timer.
		const resumed = nextAnnouncement(settled, { chip: 'pending', edited: true, stalled: false });
		expect(resumed).toBe(strings.editor.announceSavedLocally);
		expect(resumed).not.toBe(strings.editor.announceStillSaving);
	});

	it('holds its ground when there is nothing written yet', () => {
		const result = nextAnnouncement(strings.editor.announceShared, {
			chip: 'hidden',
			edited: true,
			stalled: false
		});
		expect(result).toBe(strings.editor.announceShared);
	});
});
