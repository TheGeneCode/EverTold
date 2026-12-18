/**
 * The app's elder-facing and admin surface, in one place.
 *
 * Phase 13's sweeps iterate this rather than each re-deriving the route list, so a route added
 * later fails one list rather than silently escaping three audits.
 *
 * Every `ready` value below was read out of the route's own `+page.svelte` (or the shared
 * component it renders) rather than guessed — a handful of ids the phase brief sketched turned
 * out not to exist (`setup-form`, `export-download`, a `conflict-notice` id, and the journaler's
 * `entry-read` on the Viewer's reading view) and are corrected here to the real markup. Four
 * admin screens had no settled marker at all; each gained one `data-testid` on its outermost
 * `<main>`, named after the screen id, in the same step that wrote this file.
 */
export type Persona = 'public' | 'journaler' | 'viewer' | 'steward';

export interface Screen {
	/** Stable id used in docs/UX-AUDIT.md row headings. */
	readonly id: string;
	/** Path to navigate to. Params are filled by the caller for `[id]` routes. */
	readonly path: string;
	readonly persona: Persona;
	/**
	 * data-testid that proves the screen has settled, not merely navigated to. Empty only for
	 * `root` and `join`, which redirect or wait on a live claim token before anything settles —
	 * both are `dynamic` and skipped by the generic sweeps, so there is nothing this could name.
	 */
	readonly ready: string;
	/** True for screens bound by the elder-first rules (§22 includes Viewer screens). */
	readonly elderFacing: boolean;
	/** Routes needing a param or a prior action; skipped by the generic sweeps. */
	readonly dynamic?: true;
}

export const SCREENS: readonly Screen[] = [
	// Public
	{ id: 'root', path: '/', persona: 'public', ready: '', elderFacing: false, dynamic: true },
	{
		id: 'setup',
		path: '/setup',
		persona: 'public',
		// Bootstrap succeeds once per instance and global-setup.ts has already consumed this
		// instance's by the time any spec runs, so this can only ever be visited already-claimed.
		ready: 'setup-submit',
		elderFacing: true,
		dynamic: true
	},
	{ id: 'login', path: '/login', persona: 'public', ready: 'login-submit', elderFacing: true },
	{
		id: 'forgot-password',
		path: '/forgot-password',
		persona: 'public',
		ready: 'forgot-name',
		elderFacing: true
	},
	{
		id: 'reset-password',
		path: '/reset-password',
		persona: 'public',
		// No token in the URL on a bare visit, so the screen settles into 'missing' rather than
		// 'form' — same reachable state a Steward hits from a stale or already-used link.
		ready: 'reset-request-new',
		elderFacing: true
	},
	{
		id: 'join',
		path: '/join',
		persona: 'public',
		ready: '',
		elderFacing: true,
		dynamic: true
	},
	{
		id: 'needs-link',
		path: '/needs-link',
		persona: 'public',
		ready: 'needs-link',
		elderFacing: true
	},
	{
		id: 'about-evertold',
		path: '/about-evertold',
		persona: 'public',
		ready: 'about-source-link',
		elderFacing: true
	},
	{
		id: 'unsubscribe',
		path: '/unsubscribe',
		persona: 'public',
		ready: 'unsubscribe-done',
		elderFacing: true
	},

	// Journaler
	{
		id: 'journaler-home',
		path: '/home',
		persona: 'journaler',
		ready: 'question-slot',
		elderFacing: true
	},
	{
		id: 'journaler-write',
		path: '/write',
		persona: 'journaler',
		ready: 'entry-editor',
		elderFacing: true
	},
	{
		id: 'journaler-questions',
		path: '/questions',
		persona: 'journaler',
		ready: 'questions-composer',
		elderFacing: true
	},
	{
		id: 'journaler-journal',
		path: '/journal',
		persona: 'journaler',
		ready: 'journal-empty',
		elderFacing: true
	},
	{
		id: 'journaler-find',
		path: '/find',
		persona: 'journaler',
		ready: 'search-input',
		elderFacing: true
	},
	{
		id: 'journaler-about',
		path: '/about',
		persona: 'journaler',
		ready: 'fact-slot-birth',
		elderFacing: true
	},
	{
		id: 'journaler-export',
		path: '/export',
		persona: 'journaler',
		// Plan sketch: 'export-download'. Real id on the button is 'export-submit'.
		ready: 'export-submit',
		elderFacing: true
	},
	{
		id: 'journaler-entry',
		path: '/entries/[id]',
		persona: 'journaler',
		ready: 'entry-read',
		elderFacing: true,
		dynamic: true
	},
	{
		id: 'journaler-entry-edit',
		path: '/entries/[id]/edit',
		persona: 'journaler',
		ready: 'entry-editor',
		elderFacing: true,
		dynamic: true
	},
	{
		id: 'journaler-conflict',
		path: '/conflicts/[id]',
		persona: 'journaler',
		// Plan sketch: 'conflict-notice' (does not exist). Real id, for an unresolved pair, is
		// 'conflict-version-kept' — the markup that renders once a real conflict has loaded.
		ready: 'conflict-version-kept',
		elderFacing: true,
		dynamic: true
	},

	// Viewer
	{ id: 'viewer-feed', path: '/feed', persona: 'viewer', ready: 'feed-empty', elderFacing: true },
	{ id: 'viewer-ask', path: '/ask', persona: 'viewer', ready: 'asks-empty', elderFacing: true },
	{
		id: 'viewer-search',
		path: '/search',
		persona: 'viewer',
		ready: 'search-input',
		elderFacing: true
	},
	{
		id: 'viewer-journal',
		path: '/journals/[id]',
		persona: 'viewer',
		ready: 'viewer-journal-list',
		elderFacing: true,
		dynamic: true
	},
	{
		id: 'viewer-read',
		path: '/read/[id]',
		persona: 'viewer',
		// Plan sketch: 'entry-read' (that id belongs to the Journaler's own reading view). The
		// Viewer's reading view is a separate route with its own id, 'viewer-entry-read'.
		ready: 'viewer-entry-read',
		elderFacing: true,
		dynamic: true
	},

	// Steward / admin
	{
		id: 'admin-people',
		path: '/admin',
		persona: 'steward',
		ready: 'admin-people',
		elderFacing: false
	},
	{
		id: 'admin-audiences',
		path: '/admin/audiences',
		persona: 'steward',
		ready: 'admin-audiences',
		elderFacing: false
	},
	{
		id: 'admin-backups',
		path: '/admin/backups',
		persona: 'steward',
		ready: 'admin-backups',
		elderFacing: false
	},
	{
		id: 'admin-email',
		path: '/admin/email',
		persona: 'steward',
		ready: 'admin-email',
		elderFacing: false
	},
	{
		id: 'admin-import',
		path: '/admin/import',
		persona: 'steward',
		ready: 'admin-import',
		elderFacing: false
	},
	{
		id: 'admin-install',
		path: '/admin/install',
		persona: 'steward',
		ready: 'install-guide',
		elderFacing: false
	},
	{
		id: 'admin-person',
		path: '/admin/people/[id]',
		persona: 'steward',
		ready: 'person-name',
		elderFacing: false,
		dynamic: true
	},
	{
		id: 'admin-facts',
		path: '/admin/journals/[id]/facts',
		persona: 'steward',
		ready: 'admin-facts-add',
		elderFacing: false,
		dynamic: true
	},
	{
		id: 'admin-prompts',
		path: '/admin/journals/[id]/prompts',
		persona: 'steward',
		// Already-existing id, settled once the journal has loaded — no markup change needed.
		ready: 'cadence-form',
		elderFacing: false,
		dynamic: true
	},
	{
		id: 'admin-export',
		path: '/admin/journals/[id]/export',
		persona: 'steward',
		ready: 'admin-export-submit',
		elderFacing: false,
		dynamic: true
	}
];

export const ELDER_SCREENS = SCREENS.filter((screen) => screen.elderFacing);
