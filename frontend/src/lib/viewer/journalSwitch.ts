/**
 * What picking a different name in the Viewer header's journal switcher owes the screen
 * underneath it.
 *
 * The rule (user decision, 2026-09-08): picking a name refreshes the screen under the dropdown.
 * A control that visibly changes the header while leaving the page it sits above showing
 * somebody else's memory is one an elder learns not to trust.
 *
 * This lives here, as a table over every Viewer route, rather than as a condition inside the
 * shell, because the shell's condition was a whitelist wearing a rule's clothes: it tested
 * `pathname.startsWith('/journals/')`, which covered exactly the one route BACKLOG.md #6 named
 * and silently omitted `/read/[id]` (BACKLOG.md #20). Widening that test would only move the
 * next omission. A table has to be *edited* to add a route, and `journalSwitch.test.ts` fails
 * when a new `(viewer)` page is not in it, so the classification cannot be skipped.
 */

/** Where a screen that cannot refresh in place sends the reader instead. */
const JOURNAL_LIST = '/(viewer)/journals/[id]' as const;

/** The route to `goto` after a switch, or `null` when the screen needs no navigation. */
export type JournalSwitchDestination = typeof JOURNAL_LIST | null;

type ViewerRoute = {
	/** The SvelteKit route id, so `journalSwitch.test.ts` can hold this list to the routes tree. */
	readonly id: string;
	readonly matches: (pathname: string) => boolean;
	readonly destination: JournalSwitchDestination;
};

const ROUTES: readonly ViewerRoute[] = [
	{
		// Scoped to one journal and able to show another: navigate to the same screen for the
		// newly chosen one. This is the case BACKLOG.md #6 settled.
		id: '/(viewer)/journals/[id]',
		matches: (pathname) => pathname.startsWith('/journals/'),
		destination: JOURNAL_LIST
	},
	{
		// Scoped to one journal and *unable* to show another: one entry has no counterpart in
		// somebody else's journal to refresh into. So the reader lands on the new journal's list
		// rather than on the old journal's memory — the same not-a-dead-end call as above (§7).
		id: '/(viewer)/read/[id]',
		matches: (pathname) => pathname.startsWith('/read/'),
		destination: JOURNAL_LIST
	},
	{
		// Scoped to one journal and refreshes itself: the composer, the question and the family
		// list all read `selectedJournal` reactively (BACKLOG.md #21), so a navigation here would
		// only throw away what the reader has already typed.
		id: '/(viewer)/ask',
		matches: (pathname) => pathname === '/ask',
		destination: null
	},
	{
		// Not scoped to one journal: Home reads every readable journal (`feed.ts::feedItems`).
		// Nothing to refresh, and the switcher stays visible anyway — it still retargets the
		// Journal tab, and a header that changes shape from tab to tab costs an elder more than
		// an inert control does (§10).
		id: '/(viewer)/feed',
		matches: (pathname) => pathname === '/feed',
		destination: null
	},
	{
		// Not scoped to one journal: Search spans everything the mirror holds. Same reasoning.
		id: '/(viewer)/search',
		matches: (pathname) => pathname === '/search',
		destination: null
	}
];

/** Every route classified above — the list `journalSwitch.test.ts` compares to the routes tree. */
export const classifiedViewerRoutes: readonly string[] = ROUTES.map((route) => route.id);

/**
 * Where to send a reader who just switched journals while looking at `pathname`.
 *
 * An unrecognised path stays put: the shell wraps only the routes above, so anything else is a
 * URL this table has never been asked about, and inventing a navigation for it would be a worse
 * surprise than none. The test that pins this list to the routes tree is what stops a genuinely
 * new Viewer screen arriving here unclassified.
 */
export function journalSwitchDestination(pathname: string): JournalSwitchDestination {
	return ROUTES.find((route) => route.matches(pathname))?.destination ?? null;
}
