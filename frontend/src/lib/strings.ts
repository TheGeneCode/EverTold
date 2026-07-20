// All user-facing copy lives here (CLAUDE.md frontend standards; eases future i18n).
export const strings = {
	appName: 'Evertold',
	health: {
		loading: 'Checking the connection…',
		connected: (version: string) => `Connected — Evertold v${version}`,
		databaseOk: 'Your memories are stored safely.',
		databaseWarn: 'The database is reachable but not in its safest mode.',
		schemaRevision: (revision: string) => `Schema ${revision}.`,
		error: 'We could not reach Evertold right now. Please try again in a moment.',
		placeholderAction: 'Placeholder action'
	},
	errors: {
		generic: 'Something went wrong. Please try again in a moment.',
		offline: "We can't reach Evertold right now. Please check your connection.",
		needHelp: (steward: string) => `Need help? Ask ${steward}.`
	},
	setup: {
		title: 'Welcome to Evertold',
		intro: "Let's set up your family's journal. You'll be the helper who looks after it.",
		nameLabel: 'Your name',
		passwordLabel: 'Choose a password',
		passwordHint: 'At least 12 characters. Write it down somewhere safe.',
		emailLabel: 'Your email (optional)',
		submit: 'Create my account',
		working: 'Setting things up…'
	},
	login: {
		title: 'Welcome back',
		nameLabel: 'Your name',
		passwordLabel: 'Your password',
		submit: 'Sign in',
		working: 'Signing in…',
		failed: "That name and password don't match."
	},
	admin: {
		title: 'Your family',
		navPeople: 'Your family',
		navGroups: 'Groups',
		signOut: 'Sign out',
		back: 'Back to your family',
		loading: 'Loading…',
		addJournaler: 'Add someone who writes',
		addViewer: 'Add someone who reads',
		nameLabel: 'Their name',
		emailLabel: 'Their email (optional)',
		journalLabel: 'Whose journal can they read?',
		audiencesLabel: 'Which group are they in?',
		create: 'Create and make a link',
		creating: 'Creating…',
		roleSteward: 'Helper',
		roleJournaler: 'Writes their journal',
		roleViewer: 'Reads the journal',
		noPeople: 'No one yet. Add the person whose stories you want to keep.',
		deviceCount: (count: number) => (count === 1 ? '1 device' : `${count} devices`),
		linkHeading: 'Their link',
		linkExplain:
			'Send this to them however you normally talk — text, WhatsApp, email — or let them scan the code. It works once.',
		linkOnlyShownNow:
			"Copy it now. For safety we don't keep the link — if you lose it, make a new one.",
		copy: 'Copy link',
		copied: 'Copied',
		issue: 'Make a link',
		reissue: 'Make a new link',
		reissueWarning: 'Making a new link stops the old one from working.',
		linkActive: (date: string) => `Link works until ${date}`,
		linkUsed: 'Link already used',
		linkExpired: 'Link expired',
		linkNone: 'No link yet',
		qrAlt: 'Scan this code to open the journal',
		devicesHeading: 'Their devices',
		noDevices: "They haven't opened their link yet.",
		lastSeenToday: 'Last used today',
		lastSeenYesterday: 'Last used yesterday',
		lastSeenOn: (date: string) => `Last used on ${date}`,
		deviceRevoked: 'Signed out by you',
		revoke: 'Sign this device out',
		revoking: 'Signing out…',
		revokeExplain: 'They will need a new link to get back in.',
		revokeCurrent: "This is the device you're using right now."
	},
	join: {
		working: 'Opening your journal…',
		journalerGreeting: (name: string) => `Hi ${name} — this is your journal now.`,
		journalerBody: 'Everything you write here is yours. We saved you a place to start.',
		journalerAction: 'Start writing',
		viewerGreeting: (journaler: string) => `You're in — you're viewing ${journaler}'s journal.`,
		viewerBody: 'You can read what gets shared with you, and ask questions back.',
		viewerAction: 'Go to the journal',
		emailPrompt: "Want us to let you know when there's something new?",
		emailLabel: 'Your email (optional)',
		emailSave: 'Save my email',
		emailSkip: 'Not right now',
		unusableTitle: 'This link has already been used',
		unusableBody: (steward: string) =>
			`Links work once, and they expire after two weeks. Ask ${steward} to send you a new one — it only takes a moment.`,
		missingToken: 'This link looks incomplete. Ask for a new one.'
	}
} as const;
