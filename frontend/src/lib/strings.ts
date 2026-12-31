// All user-facing copy lives here (CLAUDE.md frontend standards; eases future i18n).
export const strings = {
	appName: 'Evertold',
	// Document titles. WCAG 2.4.2 (and the axe sweep in e2e/a11y.spec.ts) requires every screen
	// to have one, and a screen-reader user hears it before anything else — so it names the
	// screen, not just the app. Every route page sets one; there is no shell fallback, because
	// a fallback in app.html would sit alongside the page's own <title> and win by document
	// order, leaving every screen called "Evertold".
	titles: {
		app: 'Evertold',
		aboutEvertold: 'About Evertold — Evertold',
		setup: 'Welcome — Evertold',
		login: 'Sign in — Evertold',
		join: 'Your invitation — Evertold',
		forgotPassword: 'Reset your password — Evertold',
		resetPassword: 'Choose a new password — Evertold',
		admin: 'Your family — Evertold',
		groups: 'Groups — Evertold',
		install: 'Put it on their phone — Evertold',
		person: 'Their details — Evertold',
		email: 'Email — Evertold',
		backups: 'Backups — Evertold',
		home: 'Home — Evertold',
		write: 'Write — Evertold',
		journal: 'My Journal — Evertold',
		questions: 'My questions — Evertold',
		about: 'About you — Evertold',
		adminPrompts: 'Questions & cadence — Evertold',
		adminFacts: 'Their life details — Evertold',
		trash: 'Trash — Evertold',
		entry: 'A story — Evertold',
		entryEdit: 'Change this story — Evertold',
		conflict: 'Two versions — Evertold',
		feed: 'From your family — Evertold',
		viewerJournal: 'Their journal — Evertold',
		ask: 'Ask a question — Evertold',
		search: 'Search — Evertold',
		export: 'Download my journal — Evertold',
		adminExport: 'Export a journal — Evertold',
		adminImport: 'Import an archive — Evertold',
		needsLink: 'This device needs a new link — Evertold',
		unsubscribe: 'Email preferences — Evertold'
	},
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
		needHelp: (steward: string) => `Need help? Ask ${steward}.`,
		loading: 'Loading…'
	},
	// What a control says while its own work is in flight, where no screen-specific wording exists.
	// Under reduced motion there is no spinner (layout.css `[data-busy]`), so these words are the
	// only sign that a tap was heard.
	busy: {
		working: 'One moment…',
		saving: 'Saving…',
		removing: 'Removing…',
		creating: 'Creating…',
		signingOut: 'Signing out…',
		findingQuestion: 'Finding a question…',
		gettingReady: 'Getting ready…'
	},
	// Shared with both password screens below — only a Steward ever types a password
	// (docs/API.md § Accounts and sessions), so this is Steward-facing copy same as `setup`/`login`.
	passwordField: {
		show: 'Show password',
		hide: 'Hide password'
	},
	// Shown under a sign-in, setup or reset field when it stops the form going through. Steward-facing,
	// like the sections around it.
	formErrors: {
		setupCodeMissing: "Please type the setup code from the app's log.",
		nameMissing: 'Please type your name.',
		passwordMissing: 'Please type your password.',
		newPasswordMissing: 'Please choose a password.',
		passwordTooShort: (count: number, min: number) =>
			`Your password needs at least ${min} characters. It has ${count} so far.`
	},
	setup: {
		title: 'Welcome to Evertold',
		intro: "Let's set up your family's journal. You'll be the helper who looks after it.",
		codeLabel: 'Setup code',
		codeHint: "It's in the app's log the first time Evertold starts — run: docker compose logs app",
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
		failed: "That name and password don't match.",
		forgotLink: 'Forgot your password?'
	},
	forgotPassword: {
		title: 'Reset your password',
		intro:
			"Type the name you sign in with. If it belongs to a helper account with an email on file, we'll send a link to set a new password.",
		nameLabel: 'Your name',
		submit: 'Send reset link',
		working: 'Sending…',
		confirmationTitle: "We've sent it, if we can",
		confirmationBody:
			"If that name belongs to a helper account with an email on file, a reset link is on its way. It works once, so open it on the device you'll use. Emails can take up to 5 minutes to send.",
		noEmailTitle: "No email on file, or can't get email right now?",
		noEmailBody:
			"Ask whoever manages this Evertold to run the password reset command from the server — it's in the Evertold user guide (docs/USER-GUIDE.md), in the section on being locked out.",
		backToLogin: 'Back to sign in'
	},
	resetPassword: {
		title: 'Choose a new password',
		passwordLabel: 'New password',
		passwordHint: 'At least 12 characters.',
		submit: 'Set my password',
		working: 'Setting your password…',
		missingToken: "This link is missing its key — it won't work pasted in by hand.",
		unusableTitle: "That link can't be used",
		unusableBody:
			"It may have already been used, or it's expired. Ask for a new one from the sign-in page, or — if email isn't reaching you — ask whoever manages this Evertold to run the password reset command from the server.",
		requestNewLink: 'Request a new link'
	},
	admin: {
		title: 'Your family',
		navPeople: 'Your family',
		navGroups: 'Groups',
		navInstall: 'Put it on their phone',
		navEmail: 'Email',
		navVoice: 'Voice answers',
		navBackups: 'Backups',
		signOut: 'Sign out',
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
		roleJoin: (labels: string[]) => labels.join(' and '),
		relationshipsHeading: 'What they do here',
		writesJournal: 'Writes their own journal',
		readsJournal: (journaler: string) => `Reads ${journaler}'s journal`,
		isSteward: 'Looks after the family',
		// A person who holds the Viewer role but has no live grant right now — either the
		// Steward revoked it, or its Journaler was removed and the journal retired
		// (`PersonJournal.retired`, hidden by `admin/people.ts::readJournals`). `roleViewer`
		// used to stand in here and said "Reads the journal", which is the one thing that is
		// not true of them.
		readsNothing: 'No journal to read right now',
		noPeople: 'No one yet. Add the person whose stories you want to keep.',
		deviceCount: (count: number) => (count === 1 ? '1 device' : `${count} devices`),
		linkHeading: 'Their link',
		linkExplain:
			'Send this to them however you normally talk — text, WhatsApp, email — or let them scan the code. It works once.',
		// The label on the readonly field itself, distinct from `linkHeading` above it: the
		// heading names the section, this names the box a screen reader lands in.
		linkFieldLabel: 'The link to send them',
		linkOnlyShownNow:
			"Copy it now. For safety we don't keep the link — if you lose it, make a new one.",
		copy: 'Copy link',
		copied: 'Copied',
		copyFailed:
			"Couldn't copy it for you — the text above is selected, so press Ctrl-C (or ⌘-C) to copy it.",
		issue: 'Make a link',
		reissue: 'Make a new link',
		reissueWarning: 'Making a new link stops the old one from working.',
		linkActive: (date: string) => `Link works until ${date}`,
		// The people list only knows the link's state, never its real expiry date (only the
		// person's own page fetches the actual link record) — a date-free phrasing for the
		// same "active" state shown there.
		linkWaiting: 'Waiting for them to open it',
		linkUsed: 'Link already used',
		linkExpired: 'Link expired',
		linkNone: 'No link yet',
		qrAlt: 'Scan this code to open the journal',
		devicesHeading: 'Their devices',
		noDevices: "They haven't opened their link yet.",
		/** Shown where the device list would be when every row is a signed-out one. */
		noLiveDevices: 'No device signed in right now.',
		/** Summary line of the collapsed history disclosure. Count is always >= 1 when shown. */
		devicesPrevious: (count: number) =>
			count === 1 ? 'Signed out before (1)' : `Signed out before (${count})`,
		lastSeenToday: 'Last used today',
		lastSeenYesterday: 'Last used yesterday',
		lastSeenOn: (date: string) => `Last used on ${date}`,
		deviceRevoked: 'Signed out',
		sendingEmail: 'Sending…',
		revoke: 'Sign this device out',
		revoking: 'Signing out…',
		revokeExplain: 'They will need a new link to get back in.',
		revokeCurrent: "This is the device you're using right now.",
		deviceRenameLabel: 'Device name',
		deviceRename: 'Rename',
		deviceRenameSaving: 'Saving…',
		deviceRenamed: 'Renamed',
		// --- the email screen (`/admin/email`) and the person page's contact block ---
		emailHeading: 'Email',
		emailNotConfigured: "Email isn't set up on this server yet.",
		emailNotConfiguredHint: 'Ask whoever manages the server to set EVERTOLD_SMTP_HOST.',
		emailDevMailbox: 'Using the test mailbox — nothing actually leaves this server.',
		emailSummary: (pending: number, dead: number, sentLast7Days: number) =>
			`${pending} waiting to send, ${dead} couldn't be delivered, ${sentLast7Days} sent in the last week.`,
		emailDeadHeading: "Couldn't be delivered",
		emailRecentHeading: 'Recent mail',
		emailNoFailures: "Nothing has failed. Anything that can't be delivered will show up here.",
		emailRetry: 'Try again',
		emailRetrying: (attempt: number) => `Trying again shortly (attempt ${attempt})`,
		emailWaiting: 'Waiting to send',
		emailCouldNotSend: "Couldn't send — see below",
		emailSentToday: 'Sent today',
		emailSentYesterday: 'Sent yesterday',
		emailSentDaysAgo: (days: number) => `Sent ${days} days ago`,
		linkSendEmail: 'Email them the link',
		// --- the backups screen (`admin/backups`) ---
		backupsHeading: 'Backups',
		backupsIntro: 'How the two copies of your family journal are doing.',
		backupNameLitestream: 'the continuous copy',
		backupNameRestic: 'the off-site backup',
		backupAllHealthy: 'Backups are healthy — nothing for you to do.',
		backupBannerLate: (name: string) => `We are a little behind on ${name}.`,
		backupBannerStale: (name: string) => `${name} has fallen badly behind.`,
		backupBannerMissing: (name: string) => `We have never seen ${name} run.`,
		backupRemedyRestic:
			'The desktop PC may be asleep or unplugged. Wake it and check back tomorrow.',
		backupRemedyLitestream:
			"Check that the NAS's second volume is connected and the app is running.",
		backupLitestreamFresh: (age: string) => `Copy is up to date — checked ${age}.`,
		backupLitestreamStale: (age: string) => `Copying may have stopped — last confirmed ${age}.`,
		backupLitestreamNeverRun: 'We have never recorded a copy.',
		backupResticFresh: (age: string) => `Backed up — last snapshot ${age}.`,
		backupResticStale: (age: string) => `No snapshot for ${age}.`,
		backupResticNeverRun: 'No snapshot has ever been taken.',
		backupThresholdLitestream: 'We check the copy every 15 minutes.',
		backupThresholdRestic: 'We expect one every day.',
		backupRepositoryPrefix: 'Stored at',
		backupAgeJustNow: 'just now',
		backupAgeMinutes: (count: number) => (count === 1 ? '1 minute' : `${count} minutes`),
		backupAgeHours: (count: number) => (count === 1 ? '1 hour' : `${count} hours`),
		backupAgeDays: (count: number) => (count === 1 ? '1 day' : `${count} days`),
		backupNeverRunAge: 'never',
		backupRestoreDrillHeading: 'Restore drills',
		backupRestoreDrillBody:
			'Every few months, check that a backup can actually be restored — see docs/ops/RESTORE-DRILL.md for the checklist.',
		linkEmailed: (address: string) => `Sent to ${address}`,
		linkNoAddress: (name: string) => `We don't have an email address for ${name} yet.`,
		contactHeading: 'Contact and notifications',
		contactEmailLabel: 'Their email',
		contactStewardEmailNone: 'No email yet',
		contactStewardEmailHint:
			'A Steward changes their own email from Settings, with their password.',
		notifyNudges: 'When a new question is ready for them',
		notifyDigest: 'Their weekly summary email',
		notifyAnswers: 'When someone answers a question they asked',
		notifyAsked: 'When someone asks me a question',
		notifyExplain: "We only ever email what's ticked here, and only if there's an address.",
		grantsHeading: 'Journals they can read',
		grantsNone: (name: string) => `${name} can't read anyone's journal yet.`,
		grantsRow: (journaler: string) => `${journaler}'s journal`,
		grantAdd: 'Give them another journal to read',
		grantJournalLabel: 'Whose journal?',
		grantSubmit: 'Give them access',
		grantWorking: 'Giving access…',
		grantNoneToAdd: "They can already read everyone else's journal.",
		grantRevoke: 'Take this away',
		grantRevoking: 'Taking it away…',
		grantRevokeExplain:
			"They'll stop seeing this journal straight away. Nothing anyone wrote is deleted, and you can give it back later.",
		giveJournalHeading: 'A journal of their own',
		giveJournalExplainSteward: (name: string) =>
			`${name} looks after everyone else here. They can also keep a journal of their own.`,
		giveJournalExplainReader: (name: string) =>
			`${name} reads other people's journals here. They can start one of their own too.`,
		giveJournalExplainNobody: (name: string) =>
			`${name} isn't reading or writing anything here yet. Give them a journal to start one.`,
		giveJournalHasDevice: (name: string) =>
			`${name} already opens Evertold on a device of their own, so there's nothing for you to send. Their journal will be waiting the next time they open it.`,
		giveJournalNeedsDevice: (name: string) =>
			`${name} hasn't opened Evertold on a device yet, so this comes with a link to get them started.`,
		giveJournalDone: (name: string) =>
			`Done — ${name} has a journal of their own. It'll be there the next time they open Evertold.`,
		giveJournal: 'Give them a journal',
		giveJournalWorking: 'Setting it up…',
		giveJournalHas: (name: string) => `${name} already has a journal.`,
		surfaceHeading: 'Which app opens first',
		surfaceExplain: (name: string) =>
			`${name} does more than one thing here. Choose what opens when they tap the icon on their phone.`,
		surfaceAuto: 'Work it out for them',
		surfaceAdmin: 'Looking after the family',
		surfaceJournal: 'Their own journal',
		surfaceFeed: "Their family's stories",
		removeHeading: 'Take them out of the family',
		removeExplain: (name: string) =>
			`${name} will stop being able to open Evertold, and their name comes off every list. Nothing anyone wrote is deleted, and you can put them back.`,
		removeButton: (name: string) => `Take ${name} out of the family`,
		removeWorking: 'Taking them out…',
		removeDisclose: 'Take them out of the family',
		// Shown when the person writes a journal — the heavy case. Deliberately three separate
		// sentences the Steward reads one at a time, not one long paragraph.
		removeWritesHeading: 'Read this first',
		removeWritesJournal: (name: string, title: string) =>
			`${name} writes ${title}. That journal will stop: no more questions will be sent, and it will disappear from everyone's Evertold.`,
		removeWritesEntries: (count: number, name: string) =>
			count === 1
				? `${name} has written 1 memory. It is not deleted — but nobody in the family will see it any more.`
				: `${name} has written ${count} memories. They are not deleted — but nobody in the family will see them any more.`,
		removeWritesNoEntries: (name: string) =>
			`${name} hasn't written anything yet, so there are no memories to lose.`,
		removeWritesReaders: (count: number) =>
			count === 1
				? '1 person reads this journal. It will vanish from their Evertold.'
				: `${count} people read this journal. It will vanish from their Evertold.`,
		removeExportFirst:
			'If you might want these memories one day, save a copy of the journal before you take them out. You can still do it afterwards — but do it now and you cannot forget.',
		removeExportAction: 'Save a copy of this journal first',
		removeReads: (count: number) =>
			count === 1
				? "They'll stop being able to read 1 journal."
				: `They'll stop being able to read ${count} journals.`,
		removeDevices: (count: number) =>
			count === 1
				? "Their 1 device will be signed out. It won't be signed back in when you put them back — they'll need a new link."
				: `Their ${count} devices will be signed out. They won't be signed back in when you put them back — they'll need new links.`,
		removeBlockedSelf: "You can't take yourself out of the family.",
		removeBlockedLastSteward:
			'There has to be at least one person looking after the family, and right now that is only you.',
		// The removed half of the people list, and the way back.
		removedHeading: 'People you took out',
		removedExplain:
			'They cannot open Evertold and their name is off every list. Everything they were part of is still here, so putting them back gives them the same journals and the same groups.',
		removedOn: (date: string) => `Taken out on ${date}`,
		removedNone: 'Nobody.',
		restoreButton: (name: string) => `Put ${name} back`,
		restoreWorking: 'Putting them back…',
		restoreNote:
			'Their devices stay signed out, so send them a new link. If they write a journal, it comes back with its questions switched off — choose a schedule when you are ready.',
		personRemovedBanner: (name: string) => `${name} is not part of the family right now.`,
		// The journal prompts screen (`admin/journals/[id]/prompts`), shown when the server's
		// page of the pile stops short of the whole thing.
		promptsTruncated: (shown: number) =>
			`Showing the first ${shown} questions. Older ones are further down the list.`
	},
	// Written for the Steward standing next to the elder, so every line is an instruction to
	// give rather than one to follow.
	install: {
		title: 'Put Evertold on their phone',
		intro:
			"Do this once, on their device, while you're with them. It puts Evertold on their home screen like any other app — so they tap a picture, not a web address — and it lets Evertold keep their stories safe on the phone even with no signal.",
		whyHeading: 'Why it matters',
		whyBody:
			'Opened from the home screen, Evertold keeps their writing on the phone far more reliably, and it works with no connection at all. Opened from a web browser, the phone may clear it out after a week of not being used.',
		iosHeading: 'On an iPhone or iPad',
		iosSteps: [
			'Open their link in Safari. It has to be Safari — Chrome on an iPhone cannot do this.',
			'Tap the Share button at the bottom of the screen: a square with an arrow pointing up.',
			'Scroll down the list and tap "Add to Home Screen".',
			'Tap "Add" in the top corner.',
			'Close Safari. Find the Evertold icon on their home screen and open it from there from now on.'
		],
		androidHeading: 'On an Android phone',
		androidSteps: [
			'Open their link in Chrome.',
			'Tap the three dots in the top corner.',
			'Tap "Install app" or "Add to Home screen", then confirm.',
			'Close Chrome and open Evertold from the new icon.'
		],
		desktopHeading: 'On a computer',
		desktopSteps: [
			'Open Evertold in Chrome or Edge.',
			'Click the install icon at the right-hand end of the address bar.',
			'Click "Install".'
		],
		checkHeading: 'How to check it worked',
		checkBody:
			'Open it from the new icon. If there is no address bar across the top, it is installed properly.',
		installNow: 'Install it on this device',
		installed: 'Evertold is installed on this device.'
	},
	audiences: {
		title: 'Groups',
		intro:
			'Groups decide who can read new stories. Everyone in the standing group sees them automatically.',
		journalHeading: (journaler: string) => `${journaler}'s journal`,
		noJournals: 'No journals yet. Add someone who writes first.',
		newGroupLabel: 'Name for a new group',
		newGroupCreate: 'Create group',
		renameLabel: 'Group name',
		save: 'Save',
		saving: 'Saving…',
		saved: 'Saved',
		membersHeading: 'Who is in this group',
		noEligible: 'No one can read this journal yet. Add someone who reads first.',
		noMembers: 'No one yet',
		memberJust: (name: string) => `Just ${name}`,
		memberPair: (a: string, b: string) => `${a} and ${b}`,
		memberMany: (a: string, b: string, rest: number) =>
			`${a}, ${b} and ${rest} ${rest === 1 ? 'other' : 'others'}`,
		defaultHeading: 'Who sees new stories by default',
		defaultExplain: 'When a story is written without choosing anyone, this group can read it.',
		defaultIsSet: 'Everyone in this group sees new stories',
		defaultNone: 'No one yet',
		defaultMissingWarning: 'No group is set, so new stories stay private until someone is chosen.',
		delete: 'Delete group',
		deleting: 'Deleting…',
		// Two-step, inline, same shape as the life-facts remove — but this one really can't be
		// undone, so the count of affected stories rides along instead of a trash promise.
		deleteConfirm: (name: string, sharedCount: number) =>
			sharedCount === 0
				? `Delete "${name}"? This can't be undone.`
				: `Delete "${name}"? This can't be undone. ${sharedCount} ${sharedCount === 1 ? 'story is' : 'stories are'} shared using this group — deleting it removes that sharing too.`
	},
	join: {
		working: 'Opening your journal…',
		stewardGreeting: (name: string) => `You're signed in, ${name} — here's the family.`,
		stewardBody: 'Everything you set up is right where you left it.',
		stewardAction: 'Go to your family',
		journalerGreeting: (name: string) => `Hi ${name} — this is your journal now.`,
		journalerBody: 'Everything you write here is yours. We saved you a place to start.',
		journalerAction: 'Start writing',
		journalerReturningGreeting: (name: string) => `Welcome back, ${name} — your journal is ready.`,
		journalerReturningBody:
			'Everything you write here is yours. Everything you were already reading is still here too.',
		viewerGreeting: (journaler: string) => `You're in — you're viewing ${journaler}'s journal.`,
		viewerBody: 'You can read what gets shared with you, and ask questions back.',
		viewerAction: 'Go to the journal',
		viewerReturningGreeting: (journaler: string) =>
			`You're back in — you're reading ${journaler}'s journal again.`,
		viewerReturningBody: 'This device is signed in again, and nothing you had is gone.',
		emailPrompt: "Want us to let you know when there's something new?",
		emailLabel: 'Your email (optional)',
		emailSave: 'Save my email',
		emailSkip: 'Not right now',
		unusableTitle: 'This link has already been used',
		unusableBody: (steward: string) =>
			`Links work once, and they expire after two weeks. Ask ${steward} to send you a new one — it only takes a moment.`,
		missingToken: 'This link looks incomplete. Ask for a new one.'
	},
	// Where a signed-out arrival lands when their session is gone (UX-PRINCIPLES §15/§14):
	// never a password screen, always a warm explanation and a way out.
	needsLink: {
		title: 'This device needs a new link',
		body: 'Links keep you signed in on one device, and this one has run out. It only takes a moment to get another.',
		action: (steward: string) => `Ask ${steward} for a new link`,
		stewardSignIn: 'Are you the helper? Sign in'
	},
	unsubscribe: {
		// Names the screen, not the outcome: it is the same heading while the token is still
		// being checked, once it has worked, and if it turns out to be an old link.
		title: 'Email preferences',
		working: 'One moment…',
		done: "Done. You won't get any more of these.",
		failed:
			'We could not do that — the link may be from an old email. You can also change this in Settings.',
		resubscribe: 'Actually, keep sending these',
		resubscribed: "You're back on the list.",
		signedOutHint: 'You can turn these back on in Settings any time.'
	},
	// The app shell's own copy — the part of the page nobody sees and a screen-reader user hears
	// on every screen. It lives here for the same reason the visible copy does: it is
	// user-facing, and it was the last hardcoded English string left in the two layouts.
	nav: {
		// Names the bottom tab bar in NVDA's and TalkBack's landmark lists (UX-PRINCIPLES §20).
		// Both layouts use the same word deliberately: a Journaler who also reads somebody's
		// journal moves between the two shells, and a landmark that renames itself between them
		// would be a different place every time (§10).
		mainLabel: 'Main'
	},
	// The one switcher's labels, keyed by surface. Each one names a *place*, not an action, and
	// each is the same word wherever it appears — a door that renames itself between screens is
	// a different door every time (UX-PRINCIPLES §10). `journal` and `admin` keep the exact
	// wording the two one-off links they replace already used, so nothing an elder had learned
	// changes underneath them. `feed` is never `tabFamily`'s word: the Journaler shell omits
	// it (the tab covers it) and the Viewer shell is it, so it only ever renders in the admin
	// header — beside `admin.navPeople`, where "family" already means the people list.
	shellSwitch: {
		journal: 'My Journal',
		feed: 'View Journals',
		admin: 'Look after the family'
	},
	journaler: {
		tabHome: 'Home',
		tabWrite: 'Write',
		tabJournal: 'My Journal',
		tabQuestions: 'Questions',
		// The badge on the Questions tab. Worded for a screen reader (the numeral beside it is
		// `aria-hidden`) — see `+layout.svelte` and `journaler/questionsBadge.ts`.
		questionsWaiting: (count: number) =>
			count === 1
				? '1 question from your family is waiting'
				: `${count} questions from your family are waiting`,
		// The fifth tab, for a Journaler who also reads somebody else's journal.
		tabFamily: 'Family',
		settings: 'Settings',
		close: 'Close',
		// UX-PRINCIPLES §14. Rendered as a tel: link when a number exists.
		needHelpCall: (steward: string) => `Need help? Call ${steward}`,
		needHelpNoPhone: (steward: string) => `Need help? Ask ${steward}.`,
		aboutYou: 'About you',
		signOut: 'Sign out'
	},
	// The Viewer's app (UX-PRINCIPLES §22: a sibling or a spouse is often elderly too, so this
	// copy binds exactly as hard as the Journaler's). No jargon: "question", never "prompt";
	// "their journal", never "audience". Nobody's pronouns are assumed — a name or "they".
	viewer: {
		tabHome: 'Home',
		tabJournal: (name: string) => `${name}'s Journal`,
		tabAsk: 'Ask',
		feedTitle: 'From your family',
		// A feed line is a sentence about a person, not a row in a table — the name comes first
		// because "who wrote" is what a reader scans for. The heading is `entryHeading`, so an
		// untitled story still completes the sentence rather than trailing off.
		feedHeadline: (name: string, heading: string) => `${name} wrote: ${heading}`,
		feedEmpty: 'Nothing new just yet.',
		feedEmptyHint: (name: string) =>
			`${name}'s journal is here whenever you would like to read it.`,
		feedEmptyAction: 'Open the journal',
		// The count on the Home heading; `feedNewChip` is the flag on each unread card.
		feedNewBadge: (count: number) => (count === 1 ? '1 new' : `${count} new`),
		feedNewChip: 'New',
		feedOpen: 'Read',
		switcherLabel: 'Whose journal?',
		readAskAction: (name: string) => `Ask ${name} about this`,
		// Sits above the title as quiet context. Deliberately not "She was answering" — nobody's
		// pronouns are guessed from a name.
		readSparkedBy: 'In answer to:',
		readMissing: 'We could not find that story on this device.',
		readBack: 'Back to Home',
		journalTitle: (name: string) => `${name}'s Journal`,
		journalEmpty: (name: string) =>
			`${name} has not shared anything yet. When they do, it will be here.`,
		// The Ask screen. Phase 6 adds the list of questions already asked and the bell; the
		// copy for both is authored here so the two phases never edit this block at once.
		askTitle: 'Ask a question',
		askLabel: (name: string) => `What would you like to ask ${name}?`,
		askPlaceholder: 'Something you would love them to tell you about…',
		askSubmit: 'Send my question',
		askSent: 'Sent. It is waiting with their other questions.',
		// The audience control under the ask box. Deliberately says what *happens*, not what the
		// setting is called: "public"/"private" are our words, not a family's. §18.
		askWhoHeading: 'Who can see this question?',
		askWhoPublic: 'Everyone who reads this journal',
		askWhoPublicHint:
			'They will see the question, so nobody has to wonder whether it was already asked.',
		askWhoPrivate: (name: string) => `Just ${name} and you`,
		askWhoPrivateHint: (name: string) =>
			`Nobody else will see it, and ${name} will be told the answer is meant for you alone.`,
		askAbout: (title: string) => `About "${title}"`,
		askNobody: 'There is no journal to ask about yet.',
		asksHeading: 'Questions you have asked',
		// §18: the empty state teaches what this list is for rather than reporting emptiness.
		asksEmpty: 'Nothing yet. Anything you ask will wait here until it is answered.',
		askWaiting: 'Waiting for an answer',
		askAnswered: (name: string) => `${name} answered this`,
		askOpenAnswer: 'Read the answer',
		// Changing or taking back a question — only while it waits (prompts/authoring.py locks it
		// once answered). §12: removing lives one level down inside "Change", never beside Save,
		// and is undone rather than confirmed.
		askChange: 'Change this question',
		askChangeLabel: 'Your question',
		askChangeSave: 'Save the change',
		askChangeKeep: 'Keep it as it was',
		askRemove: 'Remove this question',
		askRemoved: 'Your question was removed.',
		askRemoveUndo: 'Undo',
		// The family's questions, on a story and on the Ask screen. §18: the headings say what
		// the list is for, and the empty states teach rather than reporting emptiness. There is
		// deliberately no reply control anywhere near these — a question is something the family
		// can see, not a thread (a possible future feature).
		familyQuestionsOnStory: 'What your family has asked about this',
		familyQuestionsWaiting: (name: string) => `Questions your family has already asked ${name}`,
		// Named rather than "Someone" wherever a name reached us; this is the fallback for a
		// question whose ack has not landed on this device yet.
		familyQuestionAsker: (name: string) => `${name} asked:`,
		familyQuestionAskerUnknown: 'Someone in your family asked:',
		familyQuestionWaiting: 'Waiting for an answer',
		familyQuestionAnswered: (name: string) => `${name} has answered this`,
		familyQuestionsNone: 'Nobody else has asked about this one yet.',
		familyQuestionsNoneWaiting: 'Nothing else is waiting right now.',
		bellLabel: 'What is new',
		bellEmpty: 'Nothing new right now.',
		bellAnswered: (name: string) => `${name} answered your question`,
		bellAsked: (name: string) => `${name} asked you a question`,
		bellMarkAll: 'Mark all as read',
		// `relativeDay` in `#lib/viewer/feed.ts`; every other day is an Intl-formatted date.
		whenToday: 'Today',
		whenYesterday: 'Yesterday',
		// §13: says what is true rather than hiding it. Shown only when the shell could not
		// reach the server, never as a permanent banner.
		offlineNote: 'Showing what is saved on this device.'
	},
	reactions: {
		// §18: the label teaches what the row is for rather than naming a mechanism.
		barLabel: (name: string) => `Let ${name} know you read this`,
		// Each default button's accessible name. A button announced only as "red heart" tells a
		// screen-reader user nothing about what tapping it does (§8).
		send: (label: string) => `Send ${label}`,
		sent: (label: string) => `You sent ${label}. Tap to take it back.`,
		more: 'Something else…',
		moreHeading: 'Pick anything you like',
		otherLabel: 'Or type any emoji',
		otherPlaceholder: '🌻',
		otherSubmit: 'Send it',
		// §13: says plainly what is wrong and what would be right. Never a dialog.
		otherInvalid: 'That looks like a message. A reaction is one emoji.',
		tooMany: "That's plenty of reactions for one memory.",
		failed: 'We could not send that just now. It will go when you are back online.',
		sentence: (name: string, gifts: string) => `${name} sent ${gifts}`,
		joinLast: (rest: string, last: string) => `${rest} and ${last}`,
		// A ZWJ sequence has no single Unicode name. "Jack sent something 👨‍👩‍👧" is honest and
		// readable; "Jack sent 👨‍👩‍👧" is the puzzle this whole module exists to avoid.
		unnamed: 'something',
		// A reactor whose name has not synced yet. Never a blank, never an id.
		someone: 'Someone',
		// The reader's own line. Second person beats their own display name: "You sent a heart"
		// answers "what did I just tap?", which is the question this line exists to answer.
		you: 'You',
		// The entry page's heading for the block. The Journaler's specifically.
		entryHeading: 'Your family said',
		// The Viewer's heading. "Your family said" is the Journaler's — a Viewer *is* the family.
		readHeading: 'The family said',
		// Home's section. §18: it teaches what the section is rather than reporting a count.
		homeHeading: 'Your family has been reading',
		homeAbout: (heading: string) => `about ${heading}`,
		homeOpen: 'Read it again'
	},
	search: {
		title: 'Search — Evertold',
		heading: 'Find a story',
		// §18: the placeholder teaches what search is for. A person's name is the example
		// because it is the thing families actually look for, and the thing stemming would
		// otherwise be least reliable at.
		placeholder: 'A name, a place, a few words…',
		label: 'What are you looking for?',
		submit: 'Search',
		clear: 'Clear',
		searching: 'Looking…',
		// The idle state, before anything has been typed.
		idleHint: 'Type a name or a few words and we will find the stories that mention them.',
		recentHeading: 'You looked for',
		recentClear: 'Clear these',
		resultCount: (count: number) => (count === 1 ? '1 story' : `${count} stories`),
		groupHeading: (name: string) => `In ${name}'s journal`,
		// §13 and §18 together: says what happened, then what to try — and suggests the thing
		// most likely to work, which is a person's name.
		noResults: (query: string) => `Nothing here mentions “${query}”.`,
		noResultsHint: 'Try a person’s name, or fewer words.',
		// The status chip. Never an error dialog (§13) — device results are results.
		sourceDevice: 'Showing what is saved on this device.',
		truncated: 'Showing the first 50. Try a few more words to narrow it down.',
		// On a Journaler's own results only; a Viewer never sees a draft.
		badgeDraft: 'Not shared yet',
		open: 'Read this',
		// The Journaler's entry points.
		journalerAction: 'Search',
		journalFieldLabel: 'Look for a story'
	},
	home: {
		questionHeading: "Today's question",
		write: 'Write something',
		greeting: (name: string) => `Hello, ${name}`,
		// The nameless hello the greeting's own reasoning promises: shown while `fetchMe` is in
		// flight and kept if it never answers, so Home always has its one heading (§20) and an
		// offline boot is greeted rather than started mid-page.
		greetingNoName: 'Hello'
	},
	prompts: {
		answeringHeading: "You're answering:",
		answerIt: 'Answer it',
		skip: 'Skip',
		saveForLater: 'Save for later',
		differentQuestion: 'A different question, please',
		noQuestionYet: 'No question right now.',
		giveMeOne: 'Tap for one',
		// The shared composer (PromptComposer.svelte). The Steward screen overrides the label
		// and the button, because they are writing a question *for* someone else.
		composeLabel: 'Write your own question',
		composePlaceholder: 'Something you would like to be asked about…',
		composeSubmit: 'Add question',
		composeWorking: 'Adding…',
		composeFailed: "We couldn't add that just yet. Your words are still here — try again.",
		// The Journaler's "My questions" screen.
		myQuestionsTitle: 'My questions',
		myQuestionsIntro:
			'These are waiting for you. There is no hurry, and no order you have to answer them in.',
		myQuestionsEmpty: 'Nothing waiting right now. Write your own question below.',
		fromLibrary: 'From the questions library',
		fromFamily: 'Asked by your family',
		// The warmer line, used whenever the server has told us who asked. `fromFamily` stays the
		// fallback for a question nobody in particular asked, or one no name reached us for.
		fromPerson: (name: string) => `From ${name}`,
		aboutAnEntry: 'About one of your stories',
		savedForLaterNote: 'You saved this one for later',
		askedPrivately: (name: string) => `Just between you and ${name}`,
		answerThis: 'Answer this one',
		// The composer's live preview. It shows the *finished* question, never the template —
		// the whole point is that nobody has to picture what `{hometown}` will turn into.
		previewTitle: 'This is what it will say',
		previewMissing: (names: string) =>
			`We don't know ${names} yet, so that part is missing. Your helper can add it.`,
		// §3 one primary action: the button names what it is about to do, so four questions are
		// never queued by someone who believed they were adding one.
		fanoutCount: (count: number) =>
			count === 1 ? 'This will become 1 question' : `This will become ${count} questions`,
		fanoutSubmit: (count: number) =>
			count === 1 ? 'Add 1 question' : `Add all ${count} questions`,
		fanoutMultiple:
			'One question can only be about one group at a time. Please pick just one of them.',
		fanoutEmpty: (group: string) =>
			`There is nobody down as ${group} yet, so there is no one to ask about. Your helper can add them.`,
		// §13: says plainly what happened and promises the words are safe.
		fanoutNeedsConnection:
			'A question like this becomes one question per person, and that needs a connection. Your words are still here — try again when you are back online.',
		// The insert-a-variable chips above the box.
		variableHelperTitle: 'Add something about them',
		variableHelperTitleSelf: 'Add something about you',
		variableHelperMissing: (groups: string) =>
			`Nothing written down about ${groups} yet, so those are not offered.`,
		variableHometown: 'where they grew up',
		variableHometownSelf: 'where you grew up',
		variableSpouse: 'their husband or wife',
		variableSpouseSelf: 'your husband or wife',
		variableAgeIn: 'their age in a year…',
		variableAgeInSelf: 'your age in a year…',
		variableYearWhenAge: 'the year they turned…',
		variableYearWhenAgeSelf: 'the year you turned…',
		variableEachChild: 'for each of their children…',
		variableEachChildSelf: 'for each of your children…',
		variableEachSibling: 'for each of their brothers and sisters…',
		variableEachSiblingSelf: 'for each of your brothers and sisters…',
		// How a relation is named in prose — used by the empty-group lines above.
		relationLabels: {
			sibling: 'brothers and sisters',
			child: 'children',
			spouse: 'a husband or wife or partner',
			parent: 'parents',
			friend: 'friends',
			pet: 'pets',
			other: 'other people'
		} as Record<string, string>,
		// How an unresolved template token names itself in the preview's quiet note. The engine
		// reports `hometown` / `age_in(1972)`; an elder is never shown either.
		variableNames: {
			name: 'their name',
			hometown: 'where they grew up',
			spouse: 'their husband or wife or partner',
			birth_year: 'the year they were born',
			era: 'which time of their life this is about',
			age_in: 'the year they were born',
			year_when_age: 'the year they were born'
		} as Record<string, string>
	},
	// A question sent to several Journalers, and the answers it links together.
	tellings: {
		// "Grandpa", "Grandpa and Ruth", "Grandpa, Ruth and Sam" (no Oxford comma).
		joinNames: (names: readonly string[]): string =>
			names.length <= 1
				? (names[0] ?? '')
				: `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`,
		alsoAsked: (names: readonly string[]): string =>
			`${strings.tellings.joinNames(names)} ${names.length === 1 ? 'was' : 'were'} asked this too.`,
		alsoAskHeading: 'Ask anyone else too?',
		alsoAskOption: (name: string): string => `Also ask ${name}`,
		alsoAskHint: 'Each person answers on their own. They will see who else was asked.',
		alsoAskNotWithStory: 'A question about one story goes to the person who wrote it.',
		otherTellingsHeading: 'Also told by',
		otherTellingLink: (name: string): string => `${name}'s telling`
	},
	// Life facts, on both sides of the app: the elder's guided "About you" form and the
	// Steward's panel over the same rows. Deliberately one section rather than two — the two
	// screens describe the same five things, and a second vocabulary for them would drift.
	facts: {
		// --- the Journaler's guided form ("About you") ---
		title: 'About you',
		intro:
			'A few things about your life, so the questions we ask can be about the people and places you actually know. Answer what you like and leave the rest — nothing here is required.',
		// Words, not a bar (UX-PRINCIPLES §6): "how far along am I" has to be readable at a
		// glance without decoding a graphic.
		progress: (step: number, total: number) => `Question ${step} of ${total}`,
		next: 'Next',
		back: 'Back',
		finish: 'Done',
		skipHint: 'You can leave this empty and carry on.',
		addAnother: 'Add another',
		// One question per card (§3). `label` is the control's own label, which a screen reader
		// reads after the question.
		birthQuestion: 'When were you born?',
		birthLabel: 'The year you were born',
		hometownQuestion: 'Where did you grow up?',
		hometownLabel: 'The town or city',
		spouseQuestion: 'Who did you marry?',
		spouseLabel: 'Their name',
		siblingsQuestion: 'Who are your brothers and sisters?',
		siblingsLabel: 'Their name',
		childrenQuestion: 'Who are your children?',
		childrenLabel: 'Their name',
		yearLabel: 'The year they were born (if you know it)',
		// §13: says what happened, promises the retry, and never asks the elder to do anything —
		// the outbox is already trying. The typed answer stays in the field.
		saveFailed: "We couldn't send that just yet. Your answer is safe here — we'll keep trying.",
		yearNotRight: "That year doesn't look right — please check it.",
		saved: 'Saved',
		// The read-back list under the form. This is what makes a second visit useful.
		knownHeading: "Here's what we know about you",
		knownEmpty: 'Nothing written down yet. The questions above are a good place to start.',
		change: 'Change',
		// One per slot, for the read-back list. Statements, not questions: this half of the
		// screen is an answer sheet, not an interview.
		summaryBirth: 'When you were born',
		summaryHometown: 'Where you grew up',
		summarySpouse: 'Who you married',
		summarySiblings: 'Your brothers and sisters',
		summaryChildren: 'Your children',
		summaryNothing: 'Not yet',
		// "Alan (1938)" — the year in brackets, because it is a footnote to the name.
		summaryNamedYear: (name: string, year: number) => `${name} (${year})`,

		// --- the Steward's panel ---
		adminTitle: 'Their life details',
		adminHeading: (journaler: string) => `${journaler}'s life details`,
		adminIntro:
			'These are the names, places and years a question can be written around. Anything here can go into a question as "their hometown" or "each of their brothers and sisters".',
		navLink: 'Life details',
		suggestionsHeading: 'Suggested by the family',
		suggestionsIntro:
			'A suggestion does nothing until you confirm it — nothing here has changed any question yet.',
		suggestionsEmpty: 'Nothing suggested right now.',
		suggestedBy: (name: string) => `Suggested by ${name}`,
		suggestedByUnknown: 'Suggested by someone in the family',
		confirm: 'Confirm',
		decline: 'Decline',
		// Never "delete": declining is a soft delete into the same trash as everything else
		// (CLAUDE.md: memories are sacred). Purge is disabled and unscheduled in v1
		// (config.py purge_enabled, jobs/purge.py), so this copy must not promise a
		// deletion date — trash is permanent retention until that changes.
		declineExplain: 'Declining moves it to the trash — nothing here is ever deleted.',
		detailsHeading: 'What we know',
		detailsEmpty: 'Nothing recorded yet. Add their birth year and hometown to start.',
		roleSelfHeading: 'Them',
		roleHometownHeading: 'Where they grew up',
		nameColumn: 'Name',
		birthYearColumn: 'Born',
		unknownYear: '—',
		addHeading: 'Add a detail',
		addNameLabel: 'Name or place',
		addYearLabel: 'The year they were born (optional)',
		addGroupLabel: 'What is this?',
		addSubmit: 'Add',
		edit: 'Change',
		editSave: 'Save',
		editCancel: 'Cancel',
		remove: 'Remove',
		// Two-step, inline, and it spells out what removing actually does — this writes into
		// somebody else's journal, so it gets the extra beat.
		removeConfirm: (name: string) =>
			`Remove "${name}"? It moves to the trash — nothing here is ever deleted.`,
		removed: 'Removed. It is in the trash — nothing here is ever deleted.',
		confirmed: 'Confirmed. It can be used in questions now.',
		declined: 'Declined. It is in the trash — nothing here is ever deleted.'
	},
	// The Steward's control panel over one journal's pile. Their vocabulary, not the elder's:
	// this screen is the one place "retire" and "cadence" are the right words.
	adminPrompts: {
		title: 'Questions & cadence',
		heading: (journaler: string) => `Questions for ${journaler}`,
		intro:
			'Questions you add here go to the top of their pile, above anything from the library. Nothing here is ever shown to them as admin — they just see the next question.',
		navLink: 'Questions & cadence',
		composeLabel: 'Ask them something',
		composePlaceholder: 'What would you like them to write about?',
		composeSubmit: 'Add this question',
		// The buttons above only cover brothers/sisters and children -- every other group (parents,
		// friends, pets, other people) still works, just by typing the token yourself. This is the
		// only place that pattern is written down, so it names every token, not just friend's.
		variablesHelpTitle: 'More groups you can ask about',
		variablesHelpBody: (tokens: string) =>
			`Type one of these into the question yourself to ask everyone in that group, one question each: ${tokens}.`,
		pileHeading: 'Waiting to be asked',
		offeredHeading: 'Asked right now',
		answeredHeading: 'Already answered',
		skippedHeading: 'Passed over',
		snoozedHeading: 'Saved for later',
		emptyPile: 'Nothing waiting. Add a question above.',
		sourceCustom: 'Written by the family',
		sourceReservoir: 'From the questions library',
		moveUp: 'Move up',
		moveDown: 'Move down',
		retire: 'Remove this Question',
		keep: 'Keep it as it was',
		retireConfirm: (text: string) =>
			`Retire "${text}"? It moves to the trash — nothing here is ever deleted.`,
		retired: 'Retired. It is in the trash — nothing here is ever deleted.',
		cadenceHeading: 'How often to ask',
		cadenceOff: 'Never — only when they ask for one',
		cadenceDaily: 'Every day',
		cadenceEveryNDays: 'Every few days',
		cadenceWeekly: 'Once a week',
		cadenceNLabel: 'How many days between questions?',
		cadenceTimezoneLabel: 'Which timezone are they in?',
		cadenceSave: 'Save',
		cadenceSaving: 'Saving…',
		cadenceSaved: 'Saved',
		noJournal: "We couldn't find that journal."
	},
	settings: {
		title: 'Settings',
		emailPasswordLabel: 'Your password (needed to change your email)',
		emailSave: 'Save my email',
		textSizeHeading: 'Text size',
		textSizeNormal: 'Normal',
		textSizeLarge: 'Larger',
		textSizeExplain: 'Make every word on every screen bigger.',
		trashHeading: 'Trash',
		trashExplain: 'Anything you remove waits here. Nothing here is ever deleted.',
		trashOpen: 'Open the trash',
		refreshHeading: 'Refresh from the server',
		refreshExplain:
			'Fetches a fresh copy of everything from the server. Nothing you have written is lost — anything still only on this device is sent first.',
		refresh: 'Refresh now',
		refreshWorking: 'Refreshing…',
		refreshDone: 'All up to date.',
		notifyHeading: 'Keeping in touch',
		notifyNudges: "Tell me when there's a new question",
		notifyDigest: 'Send me a weekly note about new stories',
		notifyAnswers: 'Tell me when someone answers my question',
		notifyAsked: 'When someone asks me a question',
		notifyNeedsEmail: "Add an email above and we'll be able to send these.",
		notifySaved: 'Saved'
	},
	about: {
		heading: 'About Evertold',
		intro: 'Evertold is free software. You can see and copy the code that runs it.',
		version: (version: string) => `Version ${version}`,
		versionUnknown: 'We could not check the version just now.',
		licence: 'It is shared under the GNU Affero General Public License, version 3 or later.',
		sourceLink: 'See the source code',
		back: 'Back',
		openLink: 'About Evertold',
		settingsExplain: 'Version, licence and where the code lives.'
	},
	voice: {
		record: 'Record your answer',
		stop: 'Stop recording',
		recording: 'Recording',
		nearLimit: 'Two minutes left in this recording. You can start another one after.',
		savedOnDevice: "Your recording is saved on this phone. We'll send it along as soon as we can.",
		waitingToSend: 'Saved on this phone — waiting to send.',
		saveFailed: "We couldn't put that recording away. It's still here — please try again.",
		tryAgain: 'Try again',
		saveCopy: 'Save a copy to this device',
		releaseCopy: "I've saved it — remove it from this phone",
		denied:
			"We need your permission to use the microphone. You can turn it on in your phone's settings for this app.",
		noMic: "We couldn't find a microphone on this device.",
		failed: "The recording didn't start. Please try again.",
		unsupported: "This device can't record here, but you can still write your answer.",
		recordingHeading: 'Recording',
		recordingsLabel: 'Recordings',
		wordsComing: "We're writing down the words. This can take a little while.",
		// Read by Viewers too, so never "your recording".
		wordsLater: 'This recording is safe. The words will be added later.',
		noWordsHeard: "We couldn't hear any words in this recording.",
		wordsFailed: "We couldn't write down the words for this one.",
		addWords: 'Add these words to my memory',
		wordsAdded: 'These words are in your memory.',
		fixWords: 'Fix the words',
		saveWords: 'Save the words',
		cancel: 'Never mind',
		removeRecording: 'Remove this recording',
		removed: "Removed. It's in the trash for 30 days if you change your mind.",
		needsConnection: 'This needs an internet connection. Your recording is safe.',
		actionFailed: "That didn't work. Please try again in a moment.",
		stuck: {
			tooBig: "This recording is too long for us to take. Please save a copy so it isn't lost.",
			format: "We couldn't read this recording. Please save a copy so it isn't lost.",
			gone: "This memory was removed, so the recording couldn't be added. Please save a copy.",
			other: "This recording couldn't be sent. Please save a copy so it isn't lost."
		}
	},
	uploads: {
		pendingHeading: 'Still on this phone'
	},
	photos: {
		add: 'Add a photo',
		preparing: 'Getting your photo ready…',
		added: (count: number) =>
			count === 1
				? "Your photo is saved on this phone. We'll send it along as soon as we can."
				: `${count} photos are saved on this phone. We'll send them along as soon as we can.`,
		unreadable:
			"We couldn't open that picture on this device. If it's on an iPhone, try adding it from the iPhone.",
		addFailed: "We couldn't put that photo away. Please try again.",
		pendingAlt: 'A photo waiting to be sent',
		dateSuggestion: (when: string) =>
			`This photo looks like it was taken on ${when}. Is that when this memory happened?`,
		useDate: 'Yes, use that date',
		noThanks: 'No thanks',
		photosLabel: 'Photos',
		altFallback: 'A photo from this memory',
		unavailable: "We couldn't show this photo.",
		unavailableOffline: "This photo will show when you're connected.",
		addCaption: 'Add words about this photo',
		editCaption: 'Change the words',
		captionLabel: 'Words about this photo',
		saveCaption: 'Save the words',
		cancel: 'Never mind',
		remove: 'Take this photo off',
		removed: "Taken off. It's in the trash for 30 days if you change your mind.",
		putBack: 'Put it back',
		needsConnection: 'This needs an internet connection. Your photo is safe.',
		actionFailed: "That didn't work. Please try again in a moment.",
		stuck: {
			tooBig: "This photo is too large for us to take. Please save a copy so it isn't lost.",
			format: "We couldn't read this photo. Please save a copy so it isn't lost.",
			full: "This memory already has as many photos and recordings as it can hold. Please save a copy so it isn't lost.",
			gone: "This memory was removed, so the photo couldn't be added. Please save a copy.",
			other: "This photo couldn't be sent. Please save a copy so it isn't lost."
		}
	},
	adminVoice: {
		heading: 'Voice answers',
		loading: 'Loading…',
		recordingLabel: 'Let people record their answers',
		recordingHelp:
			'Adds a Record button to the writing screen. Recordings people already made stay put either way.',
		transcriptionLabel: "Write down what's said in recordings",
		transcriptionHelp:
			'Turns spoken answers into words you can read and search. Needs a helper program running at home.',
		hostNotReady:
			"This computer isn't set up to write down recordings yet — the switch will take effect once it is. See docs/ops/TRANSCRIPTION.md.",
		helperMissing:
			'No helper program is running to write down recordings. They are safe, and will be written down once it runs again.',
		helperNeverSeen: 'The helper program has never checked in.',
		helperSeenToday: 'The helper program last checked in today.',
		helperSeenYesterday: 'The helper program last checked in yesterday.',
		helperSeenOn: (date: string) => `The helper program last checked in on ${date}.`,
		recordingsWaiting: (count: number) =>
			count === 1
				? '1 recording is waiting to be written down.'
				: `${count} recordings are waiting to be written down.`,
		helperGuide: 'How to set up the helper program',
		saved: 'Saved',
		saveFailed: "We couldn't save that change. The switch is back where it was — please try again.",
		loadFailed: "We couldn't load these settings. Please try again in a moment."
	},
	editor: {
		titleLabel: 'Give it a title (optional)',
		titlePlaceholder: 'Untitled',
		bodyLabel: 'Your story',
		bodyPlaceholder: 'Start anywhere. There is no wrong way to begin.',
		savingIdle: '',
		savingPending: 'Saving…',
		savingSaved: 'Saved',
		// §13 truth-telling: what actually happened, in the writer's terms. "Saved" alone
		// would be a half-truth while the text is still only on this phone.
		savedLocally: 'Saved on this device — will be safe when online',
		// "Safe", not "Shared": this only means the write reached the server, nothing about who
		// can read it. `publish.confirmShared`/`makeShared` are the actual audience decision —
		// an entry can sit here at "Safe ✓" while its audience is Private.
		savedShared: 'Safe ✓',
		// §13: quiet failure. This is a chip, never a dialog, and it promises a retry. No
		// longer on the chip path — a failed *network* save is the ordinary offline state
		// now — but kept so phase 5's e2e can assert it is never shown while offline.
		savingFailed: "We couldn't save that yet. We'll keep trying.",
		// Spoken, not seen. The visible chip is terse and uses a glyph ("Safe ✓"); a screen
		// reader wants a sentence, and reads a bare ✓ as "check mark". These strings are what
		// the sr-only live region carries — see journaler/saveAnnouncement.ts for the cadence
		// rule that decides *when* they are spoken (UX-AUDIT Findings #6).
		announceShared: "Your story is saved, and it's safe on the server now.",
		announceSavedLocally: 'Saved on this device. It will be safe when you are back online.',
		announceStillSaving: 'Still saving your story. Nothing is lost.',
		back: 'Back'
	},
	memoryDate: {
		heading: 'When did this happen?',
		explain: "If you're not sure, that's fine — you can leave it or change it later.",
		unknown: "I'm not sure",
		exact: 'A particular day',
		year: 'A year',
		range: 'Between two years',
		era: 'A time in my life',
		dayLabel: 'The day',
		yearLabel: 'The year',
		fromLabel: 'From year',
		toLabel: 'To year',
		eraLabel: 'Which time?',
		summaryUnknown: 'No date yet',
		summaryExact: (day: string) => day,
		summaryYear: (year: number) => `${year}`,
		summaryRange: (from: number, to: number) => `${from} to ${to}`,
		summaryEra: (era: string) => era
	},
	publish: {
		save: 'Save',
		saving: 'Saving…',
		// §13: loud and warm, and it says what actually happened in plain words.
		confirmShared: 'Saved. Your family can read this.',
		confirmPrivate: 'Saved. This one is just for you.',
		confirmCustom: (who: string) => `Saved. ${who} can read this.`,
		// Said on the composer *before* the writer saves, never after. It names the asker and it
		// names the consequence; the widen control is directly underneath it, which is the one
		// obvious way to change the answer (UX-PRINCIPLES 3, 13 — never a modal, never Settings).
		answerPrivateNotice: (name: string) =>
			`${name} asked this just between the two of you, so your answer will go to ${name} alone. You can share it with everyone below.`,
		answerPrivateSomebody: 'the person who asked',
		keepPrivate: 'Keep this private',
		makeShared: 'Let my family read this',
		chooseWho: 'Choose who can see this',
		chooseWhoHeading: 'Who can see this story?',
		chooseWhoStanding: 'Everyone who normally reads my journal',
		chooseWhoPrivate: 'Only me',
		chooseWhoCustom: 'Only the people I pick',
		chooseWhoDone: 'Done',
		noAudiences: 'No groups yet. Ask your helper to set one up.',
		// Custom with nothing ticked would publish to nobody while looking shared, so it
		// falls back to private and says so rather than failing.
		emptyCustomFallback: 'No one is picked yet, so this stays just for you.',
		retry: 'Try again'
	},
	journal: {
		title: 'My Journal',
		empty: 'Nothing here yet. Your first story is waiting to be written.',
		emptyAction: 'Write something',
		badgeDraft: 'Not saved yet',
		badgePrivate: 'Just for you',
		badgeCustom: 'Some people',
		untitled: 'Untitled',
		open: 'Read',
		edit: 'Change this',
		writtenOn: (date: string) => `Written ${date}`,
		trashTitle: 'Trash',
		trashEmpty: 'The trash is empty.',
		trashExplain: 'These wait here. Nothing here is ever deleted.',
		remove: 'Move to trash',
		removed: 'Moved to the trash.',
		restore: 'Put this back',
		restored: 'Put back in your journal.',
		backToJournal: 'Back to My Journal',
		// Under every mirror-backed story list (My Journal, the trash, a Viewer's journal, the
		// family feed) once it holds more than one screenful. A button, not infinite scroll: an
		// elder decides when the list grows, and the list never moves under a finger (§4).
		showOlder: 'Show older stories'
	},
	// The banner `/write` shows when it has picked up an unfinished story rather than opening a
	// blank page. §13: it says plainly what happened and that nothing was lost, and it is a
	// status strip, never a dialog — §11 bans the unsaved-changes modal outright.
	resumeDraft: {
		notice: (date: string) =>
			`You were writing this on ${date} and it's not safe on the server yet. Pick up where you left off — nothing was lost.`,
		dismiss: 'Close this message',
		neverAgain: "Don't show me this again",
		startNew: 'Start a new story instead'
	},
	conflicts: {
		// §13: warm, blameless, and it says plainly that nothing was lost. Never the word
		// "conflict" — that is our vocabulary, not theirs.
		noticeOne: (title: string) => `Two versions of "${title}" were saved.`,
		noticeMany: (count: number) => `${count} stories were saved twice.`,
		noticeAction: 'Take a look',
		title: 'Two versions of this story',
		intro:
			'This happens when a story gets written in two places before they can talk to each other. Nothing was lost — both versions are here. Keep whichever you like, or keep them both.',
		versionKept: 'The version in your journal',
		versionOther: 'The other version',
		keepBoth: 'Keep both',
		// Both cards carry this same label. The card headings above them are what say which
		// version is which; a "Keep the other one" button sitting under "The other version"
		// reads as keeping the one it is not attached to, which is exactly the ambiguity an
		// elder must never have to resolve when a memory is at stake.
		keepThis: 'Keep this one',
		working: 'Just a moment…',
		doneKeptBoth: 'Both are in your journal now.',
		doneKeptOne: 'Done. The other one is in the trash if you want it back.',
		// The suffix that keeps two entries with one title tellable apart in My Journal.
		secondVersionSuffix: (title: string) => `${title} (second version)`,
		back: 'Back to My Journal',
		none: 'Nothing needs a look right now.'
	},
	// The Journaler's own download (settings + `/export`) and the Steward's version of the same
	// action on `/admin/journals/[id]/export`. One vocabulary for both — only the Steward's
	// screen adds the drafts-and-trash note, since only they can see those.
	exportArchive: {
		settingsLink: 'Download my journal',
		action: 'Download my journal',
		explain: 'This makes one file with every memory in it. Keep it somewhere safe.',
		partHeading: 'Just part of it',
		partExplain: 'Choose a year range or a time of life. Leave both blank for everything.',
		eraFilterLabel: 'A time of their life (optional)',
		working: 'Preparing your file…',
		done: 'Downloaded. Keep it somewhere safe.',
		adminHeading: (journaler: string) => `${journaler}'s journal`,
		adminNote: 'This file includes drafts and anything in the trash.',
		// The print-keepsake actions under a single memory (both reading views).
		entryPrint: 'Print this memory',
		entrySave: 'Save this memory as a file'
	},
	// The Steward's import screen (`/admin/import`). Three stages, no modals: choose a file,
	// review what it would do, then confirm. Vocabulary matches `exportArchive` on purpose —
	// an import is just an export read back in.
	importArchive: {
		title: 'Import an archive',
		intro:
			"Bring back memories from a file exported by Evertold — a backup, or someone else's copy of this family's journal.",
		chooseFile: 'Choose a file',
		chooseFileHint: 'A .zip file downloaded from Evertold',
		previewWorking: 'Reading the file…',
		countsHeading: 'What this would do',
		conflictsHeading: 'Where the two disagree',
		conflictsIntro: "Nothing is overwritten — we'll keep both versions of these.",
		replacementsHeading: 'Memories this will replace',
		replacementsIntro:
			"The archive has a newer version of these. We'll keep today's version as a private draft for the writer, then use the archive's.",
		newAudiencesLine: (names: string[]) => `Would also be added to: ${names.join(', ')}`,
		newAudiencesWarning: 'Only tick this if you expect them to see more than they do today.',
		resultPreservedCopies: (count: number) =>
			`Kept ${count} earlier ${count === 1 ? 'version' : 'versions'} as private drafts.`,
		resultWithheldMemberships: (count: number) =>
			`${count} group ${count === 1 ? 'membership was' : 'memberships were'} left out because reading access wasn't ticked.`,
		peopleHeading: 'Choose what to bring back',
		peopleIntro: 'For each person in the file, say whether they are already someone here.',
		personActionLabel: 'What should happen to them?',
		actionMap: 'This is someone already here',
		actionCreate: 'Add as someone new',
		actionSkip: 'Leave them out',
		localPersonLabel: 'Who is this?',
		localPersonPlaceholder: 'Choose who…',
		restoreGrantLabel: 'Let them read this journal again',
		submit: 'Import',
		submitWorking: 'Importing…',
		nothingToDo: 'Nothing to import — everything in this file is already here.',
		resultHeading: 'Done',
		resultConflictCopies: (count: number) =>
			count === 1
				? '1 story was kept as a second version — nothing was lost.'
				: `${count} stories were kept as second versions — nothing was lost.`,
		resultLink: 'Take a look',
		resultBlobCount: (count: number) =>
			count === 1
				? '1 photo or recording brought back.'
				: `${count} photos and recordings brought back.`,
		summaryAllIdentical: 'Everything in this file is already here.',
		summaryNew: (count: number) => `${count} new ${count === 1 ? 'memory' : 'memories'}`,
		summaryUpdated: (count: number) => `${count} updated`,
		summaryAlreadyHere: (count: number) => `${count} already here`,
		summaryNeedsDecision: (count: number) =>
			`${count} ${count === 1 ? 'needs' : 'need'} your decision`,
		matchById: 'Already here',
		matchByName: 'Someone here has this name',
		matchAmbiguous: 'More than one person here has this name',
		matchNone: 'New — nobody here yet',
		problemJournalerSkipped: (name: string) =>
			`${name} can't be left out — they write this journal.`,
		problemMapNeedsTarget: 'Choose who each "already here" person is before importing.',
		problemDuplicateMap: "Two people in this file can't be matched to the same person here."
	}
} as const;
