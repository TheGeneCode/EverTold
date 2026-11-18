import { describe, expect, it } from 'vitest';
import { classifiedViewerRoutes, journalSwitchDestination } from '#lib/viewer/journalSwitch.ts';

/**
 * The per-route rule for the Viewer's journal switcher, exercised on the pure function rather
 * than through a mount: every cell here would otherwise need the whole shell, a mirror and a
 * fake `page.url` to say one thing (CLAUDE.md § Test layering). `viewerShell.svelte.test.ts`
 * keeps one representative case per branch — navigates, and does not — to prove the shell
 * actually calls this.
 */

describe('where a journal switch sends the reader', () => {
	it("refreshes a journal's own screen into the newly chosen journal (BACKLOG #6)", () => {
		expect(journalSwitchDestination('/journals/j-mary')).toBe('/(viewer)/journals/[id]');
	});

	it("sends a reader on one journal's entry to the new journal's list (BACKLOG #20)", () => {
		// The defect this closes: the reader stayed on Mary's memory, under an "Ask Mary" button,
		// while the header and the Journal tab both already read Alan.
		expect(journalSwitchDestination('/read/e1')).toBe('/(viewer)/journals/[id]');
	});

	it('leaves the ask screen to retarget itself', () => {
		// It reads `selectedJournal` reactively, so navigating would discard a typed question.
		expect(journalSwitchDestination('/ask')).toBeNull();
	});

	it('leaves the screens that are not scoped to one journal alone', () => {
		expect(journalSwitchDestination('/feed')).toBeNull();
		expect(journalSwitchDestination('/search')).toBeNull();
	});

	it('leaves a path it has never been asked about alone', () => {
		// Inventing a navigation for an unrecognised URL is a worse surprise than none; the
		// completeness check below is what keeps a real new screen from arriving here.
		expect(journalSwitchDestination('/somewhere-else')).toBeNull();
	});

	it('classifies every Viewer route there is', () => {
		// The whole of BACKLOG #20 was a route nobody remembered to add to the shell's condition.
		// A table can be forgotten the same way, so the routes tree itself is the assertion: add
		// a `(viewer)` page without classifying it and this fails, naming the page.
		// Globbed over all routes and filtered afterwards, not with `(viewer)` in the pattern:
		// parentheses are extglob syntax to the matcher, so that pattern silently matches nothing
		// — which would make this check pass for the wrong reason. Hence the length assertion.
		const routes = Object.keys(import.meta.glob('/src/routes/**/+page.svelte', { eager: false }))
			.filter((file) => file.startsWith('/src/routes/(viewer)/'))
			.map((file) => file.replace('/src/routes', '').replace('/+page.svelte', ''));

		expect(routes.length).toBeGreaterThan(0);
		expect([...routes].sort()).toEqual([...classifiedViewerRoutes].sort());
	});
});
