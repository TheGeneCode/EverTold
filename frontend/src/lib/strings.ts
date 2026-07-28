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
		setup: 'Welcome — Evertold',
		login: 'Sign in — Evertold',
		join: 'Your invitation — Evertold',
		admin: 'Your family — Evertold',
		groups: 'Groups — Evertold',
		install: 'Put it on their phone — Evertold',
		person: 'Their details — Evertold',
		home: 'Home — Evertold',
		write: 'Write — Evertold',
		journal: 'My Journal — Evertold',
		questions: 'My questions — Evertold',
		adminPrompts: 'Questions & cadence — Evertold',
		trash: 'Trash — Evertold',
		entry: 'A story — Evertold',
		entryEdit: 'Change this story — Evertold',
		conflict: 'Two versions — Evertold'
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
		navInstall: 'Put it on their phone',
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
		lastSeenToday: 'Last used today',
		lastSeenYesterday: 'Last used yesterday',
		lastSeenOn: (date: string) => `Last used on ${date}`,
		deviceRevoked: 'Signed out by you',
		revoke: 'Sign this device out',
		revoking: 'Signing out…',
		revokeExplain: 'They will need a new link to get back in.',
		revokeCurrent: "This is the device you're using right now."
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
		defaultMissingWarning: 'No group is set, so new stories stay private until someone is chosen.'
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
	},
	journaler: {
		tabHome: 'Home',
		tabWrite: 'Write',
		tabJournal: 'My Journal',
		tabQuestions: 'Questions',
		settings: 'Settings',
		close: 'Close',
		// UX-PRINCIPLES §14. Rendered as a tel: link when a number exists.
		needHelpCall: (steward: string) => `Need help? Call ${steward}`,
		needHelpNoPhone: (steward: string) => `Need help? Ask ${steward}.`,
		signOut: 'Sign out'
	},
	home: {
		questionHeading: "Today's question",
		write: 'Write something',
		greeting: (name: string) => `Hello, ${name}`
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
		savedForLaterNote: 'You saved this one for later',
		answerThis: 'Answer this one'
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
		retire: 'Retire',
		retireConfirm: (text: string) =>
			`Retire "${text}"? It moves to the trash for 30 days — nothing is deleted.`,
		retired: 'Retired. It is in the trash for 30 days.',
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
		textSizeHeading: 'Text size',
		textSizeNormal: 'Normal',
		textSizeLarge: 'Larger',
		textSizeExplain: 'Make every word on every screen bigger.',
		trashHeading: 'Trash',
		trashExplain: 'Anything you remove waits here for 30 days. Nothing is ever lost.',
		trashOpen: 'Open the trash',
		refreshHeading: 'Refresh from the server',
		refreshExplain:
			'Fetches a fresh copy of everything from the server. Nothing you have written is lost — anything not yet shared is sent first.',
		refresh: 'Refresh now',
		refreshWorking: 'Refreshing…',
		refreshDone: 'All up to date.'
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
		savedLocally: 'Saved on this device — will share when online',
		savedShared: 'Shared ✓',
		// §13: quiet failure. This is a chip, never a dialog, and it promises a retry. No
		// longer on the chip path — a failed *network* save is the ordinary offline state
		// now — but kept so phase 5's e2e can assert it is never shown while offline.
		savingFailed: "We couldn't save that yet. We'll keep trying.",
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
		trashExplain: 'These wait here for 30 days. Nothing is ever lost.',
		remove: 'Move to trash',
		removed: 'Moved to the trash.',
		restore: 'Put this back',
		restored: 'Put back in your journal.',
		backToJournal: 'Back to My Journal'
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
	}
} as const;
