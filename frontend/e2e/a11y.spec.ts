import type { Page } from '@playwright/test';
import { signInAsNewJournaler, writeBody } from './journaler';
import { expect, scan, test } from './fixtures';
import { buildElderPages, walkElderScreens } from './elder-pages';
import { aConflictedJournaler } from './conflict';
import { SCREENS } from './screens';
import { createJournaler, signInAsSteward, uniqueName } from './steward';
import { aFamily, answerPileQuestion, openFeedRow, reloadUntil } from './viewer';
import { strings } from '../src/lib/strings';

// One Journaler for every screen state: creating ten would spend ten claim links and ten
// sign-ins from the shared rate-limit bucket to prove the same thing.
test('every journaler screen passes axe', async ({ browser, page }) => {
	// Fifteen axe scans in one session, and each one walks the whole DOM. It fits the default
	// budget on desktop Chromium and does not on the WebKit projects — where, before the two
	// states this phase added (the prefilled editor and the export screen), it just about did.
	// A timeout here would read as an accessibility regression, which is the one thing this file
	// must never say by accident.
	test.slow();

	const journaler = await signInAsNewJournaler(browser, page, 'Axe');
	try {
		const app = journaler.page;

		await expect(app.getByTestId('question-slot')).toBeVisible();
		expect(await scan(app), 'home').toEqual([]);

		// The pile screen carries the app's only free-text form outside the editor, so its
		// label/control pairing is worth a sweep of its own.
		await app.getByTestId('tab-questions').click();
		await expect(app.getByTestId('questions-composer')).toBeVisible();
		expect(await scan(app), 'my questions').toEqual([]);

		await app.getByTestId('tab-journal').click();
		await expect(app.getByTestId('journal-empty')).toBeVisible();
		expect(await scan(app), 'journal (empty)').toEqual([]);

		await app.getByTestId('tab-write').click();
		await expect(app.getByTestId('entry-editor')).toBeVisible();
		expect(await scan(app), 'write (empty)').toEqual([]);

		await writeBody(app, `An afternoon I keep coming back to, ${uniqueName('axe')}.`);
		// The era mode is the densest control in the app: a radio group plus a labelled button
		// group whose selection is carried by aria-pressed alone.
		await app.getByTestId('memory-date-mode-era').check();
		await expect(app.getByTestId('memory-date-era-option').first()).toBeVisible();
		expect(await scan(app), 'write (era picker open)').toEqual([]);

		await app.getByTestId('entry-save').click();
		await expect(app.getByTestId('save-confirmation')).toHaveText(strings.publish.confirmShared);
		expect(await scan(app), 'save confirmation').toEqual([]);

		await app.getByTestId('visibility-choose').click();
		await expect(app.getByTestId('visibility-dialog')).toBeVisible();
		expect(await scan(app), 'visibility dialog').toEqual([]);
		await app.getByTestId('visibility-done').click();

		await app.getByTestId('tab-journal').click();
		await expect(app.getByTestId('journal-entry')).toHaveCount(1);
		expect(await scan(app), 'journal (one entry)').toEqual([]);

		// A query already run, so the results, the group heading, and the <mark> elements
		// are all in the DOM when axe runs — an empty search box would scan almost nothing.
		await app.goto('/find');
		await app.getByTestId('search-input').fill('afternoon');
		await app.getByTestId('search-submit').click();
		await expect(app.getByTestId('search-hit')).toHaveCount(1);
		expect(await scan(app), 'find (journaler search results)').toEqual([]);

		await app.getByRole('link', { name: strings.journal.open }).click();
		await expect(app.getByTestId('entry-read')).toBeVisible();
		expect(await scan(app), 'entry read view').toEqual([]);

		// The editor *prefilled* with a story, which is a different DOM from the empty one swept
		// above: the title carries a value, the era/date control is populated from the saved
		// entry rather than defaulted, and the save chip starts settled instead of blank.
		await app.getByTestId('entry-edit-link').click();
		await expect(app.getByTestId('entry-editor')).toBeVisible();
		await expect(app.getByTestId('entry-body')).not.toHaveValue('');
		expect(await scan(app), 'edit a story').toEqual([]);

		// A dialog is where focus-trap and labelling violations hide.
		await app.getByTestId('settings-open').click();
		await expect(app.getByTestId('settings-sheet')).toBeVisible();
		expect(await scan(app), 'settings sheet').toEqual([]);

		await app.getByTestId('settings-trash-link').click();
		await expect(app.getByRole('heading', { level: 1 })).toHaveText(strings.journal.trashTitle);
		expect(await scan(app), 'settings trash view').toEqual([]);

		// "Export must always work" is a safety invariant, and an elder who cannot operate this
		// screen cannot walk away with their own memories. Reached the way they would reach it —
		// through Settings — rather than by URL, so the link and the screen are both swept.
		await app.getByTestId('settings-open').click();
		await app.getByTestId('settings-export-link').click();
		await expect(app.getByTestId('export-submit')).toBeVisible();
		expect(await scan(app), 'download my journal').toEqual([]);

		// The guided facts form is the app's only multi-step flow, and the one screen where a
		// label/control pairing failing would leave an elder typing into an unnamed box.
		await app.getByTestId('settings-open').click();
		await app.getByTestId('settings-about-link').click();
		await expect(app.getByTestId('fact-slot-birth')).toBeVisible();
		expect(await scan(app), 'about you (first card)').toEqual([]);

		await app.getByTestId('fact-next').click();
		await app.getByTestId('fact-next').click();
		await app.getByTestId('fact-next').click();
		await expect(app.getByTestId('fact-add-another')).toBeVisible();
		expect(await scan(app), 'about you (repeating card)').toEqual([]);
	} finally {
		await journaler.dispose();
	}
});

/**
 * §21's gate is "core screens", and the Viewer's screens are now core — so they are swept
 * here rather than in a file of their own.
 *
 * One Viewer for every state, for the same reason the Journaler sweep uses one Journaler. The
 * order is load-bearing: the empty feed can only be scanned before anything has been published
 * to it, so it comes first and the family is then built up around the same reader.
 *
 * `/journals/[id]` — the Viewer's own journal page — is swept below as 'one journal': the tab
 * bar's journal tab links straight at it, so clicking that tab *is* navigating to the dynamic
 * route, and it is scanned populated rather than empty.
 *
 * What remains deliberately missing is only the journal **switcher**, the extra control that
 * renders on that same page for a Viewer who can read two journals. Nothing in the product can
 * produce one — a Viewer's grant is created with their person (`create_viewer`, one journal),
 * reissuing a link copies the grant payload it already had, and there is no endpoint that adds
 * a second. When a surface for that lands, its scan belongs here.
 */
test('every viewer screen passes axe', async ({ browser, page }) => {
	// Three identities, a full question round trip, and eight axe scans in one test. Alone it
	// finishes well inside the default budget; sharing eight workers with the rest of the suite
	// it does not, and a timeout here would read as an accessibility regression.
	test.slow();

	const family = await aFamily(browser, page, 'AxeV');
	const { journaler: writer, viewer: reader, journalerName } = family;
	const app = reader.page;
	try {
		// Empty first: publishing anything makes this state unreachable for this reader, and the
		// empty state is markup of its own (a heading, a line of guidance, and a call to action).
		await expect(app.getByTestId('feed-empty')).toBeVisible();
		expect(await scan(app), 'feed (empty)').toEqual([]);

		await app.getByTestId('tab-ask').click();
		await expect(app.getByTestId('asks-empty')).toBeVisible();
		expect(await scan(app), 'ask (nothing asked yet)').toEqual([]);

		// A free-standing question, so the answer that follows carries a sparking question the
		// reading view will render as context.
		const question = `What did the house smell like, ${uniqueName('axeq')}?`;
		await app.getByTestId('ask-composer-text').fill(question);
		await app.getByTestId('ask-composer-submit').click();
		await expect(app.getByTestId('ask-status')).toHaveText(strings.viewer.askSent);

		const answerTitle = `Bread and coal — ${uniqueName('axea')}`;
		await reloadUntil(writer.page, '/questions', (target) =>
			target.getByTestId('question-row').filter({ hasText: question })
		);
		await answerPileQuestion(
			writer.page,
			question,
			answerTitle,
			'Bread on a Tuesday and coal the rest of the week.'
		);

		const feedRow = await reloadUntil(app, '/feed', (target) =>
			target.getByTestId('feed-item').filter({ hasText: answerTitle })
		);
		expect(await scan(app), 'feed (populated)').toEqual([]);

		await app.getByTestId('tab-journal').click();
		await expect(app.getByTestId('viewer-journal-list')).toBeVisible();
		expect(await scan(app), 'one journal').toEqual([]);

		// The reading view *with* the sparking-question line: an extra block above the heading,
		// and the one arrangement where a heading-order violation could appear.
		await app.goto('/feed');
		// `openFeedRow`, not `.click()`: at a large OS font scale on a narrow phone the fixed
		// header and tab bar's own rem-scaled touch targets can together approach the viewport
		// height, and a pointer click's target point can resolve underneath the fixed bar
		// however the row is scrolled. See the helper's own comment in `viewer.ts`.
		await openFeedRow(feedRow);
		await expect(app.getByTestId('viewer-entry-sparked')).toBeVisible();
		expect(await scan(app), 'reading view (sparked by a question)').toEqual([]);

		await app.getByTestId('viewer-entry-ask').click();
		await expect(app.getByTestId('viewer-followup-text')).toBeVisible();
		expect(await scan(app), 'reading view (follow-up composer open)').toEqual([]);

		await app.getByTestId('tab-ask').click();
		await expect(app.getByTestId('asks-list')).toBeVisible();
		expect(await scan(app), 'ask (questions asked)').toEqual([]);

		// A query already run, so the results, the group heading, and the <mark> elements are
		// all in the DOM when axe runs — an empty search box would scan almost nothing.
		await app.goto('/search');
		await app.getByTestId('search-input').fill('bread');
		await app.getByTestId('search-submit').click();
		await expect(app.getByTestId('search-hit')).toHaveCount(1);
		expect(await scan(app), 'search (viewer search results)').toEqual([]);

		// A <dialog> is where focus-trap and labelling failures actually live, so it is scanned
		// open rather than closed — closed it is markup nobody can reach.
		await expect(app.getByTestId('bell-count')).toHaveText('1');
		await app.getByTestId('bell-open').click();
		await expect(app.getByTestId('bell-item')).toHaveCount(1);
		expect(await scan(app), 'notification bell (open)').toEqual([]);

		// The header carries the writer's name in the tab label; if that ever stopped rendering
		// the sweep above would still pass against a shell missing its main navigation.
		await expect(app.getByTestId('tab-journal')).toContainText(journalerName);
	} finally {
		await family.dispose();
	}
});

/**
 * The Steward's facts panel: a table of live controls, a select, and a two-step destructive
 * action — the densest admin screen in the app, and the one an axe regression would hide in.
 */
test('the steward facts panel passes axe', async ({ page }) => {
	await signInAsSteward(page);
	await createJournaler(page, uniqueName('AxeS'));
	await page.getByTestId('person-facts-link').click();

	await expect(page.getByTestId('admin-facts-add')).toBeVisible();
	expect(await scan(page), 'admin facts (empty)').toEqual([]);

	await page.getByTestId('admin-facts-add-group').selectOption('sibling');
	await page.getByTestId('admin-facts-add-name').fill('Alan');
	await page.getByTestId('admin-facts-add-submit').click();
	await expect(page.getByTestId('admin-fact-row')).toHaveCount(1);
	expect(await scan(page), 'admin facts (one row)').toEqual([]);

	await page.getByTestId('admin-fact-remove').click();
	await expect(page.getByTestId('admin-fact-remove-confirm')).toBeVisible();
	expect(await scan(page), 'admin facts (remove confirm)').toEqual([]);
});

/**
 * Everything a URL alone can reach: the Steward's whole admin area, and the screens a
 * signed-out deep link can land on.
 *
 * §22: "The Steward admin area may be denser, but inherits type/contrast rules." These screens
 * were never swept — the sweeps above follow the elder's path, and the elder's path never
 * arrives here. A Steward is frequently the one family member with nobody to ask for help, so a
 * broken control on their screens is worse, not better, than one on an elder's.
 *
 * Generated from `SCREENS` rather than listed, so an admin route added later without an entry
 * in the inventory is the only thing that can escape this — which is the same single failure
 * `ux-rules.spec.ts` already depends on.
 */
const DEEP_LINK_SUFFIX: Readonly<Record<string, string>> = {
	// The unsubscribe token rides in the fragment. An unknown one still reaches the same "done"
	// markup a real one would (`unsubscribe.py` never distinguishes the two — see its own
	// docstring), so this scans the real screen without needing a live email.
	unsubscribe: '?kind=all#not-a-real-token'
};

test.describe('the steward and signed-out screens pass axe', () => {
	// `/`, `/setup` and `/join` are absent by construction, not by omission: all three are
	// `dynamic: true` in the inventory and so fall out of this filter. `/` only ever redirects;
	// `/setup`'s single bootstrap was consumed by `global-setup.ts` before any spec ran; `/join`
	// needs a live single-use token, and is scanned inside the phase-5 onboarding drill instead.
	const reachableByUrl = SCREENS.filter(
		(screen) => !screen.dynamic && (screen.persona === 'steward' || screen.persona === 'public')
	);

	for (const screen of reachableByUrl) {
		test(screen.id, async ({ page }) => {
			if (screen.persona === 'steward') await signInAsSteward(page);

			await page.goto(`${screen.path}${DEEP_LINK_SUFFIX[screen.id] ?? ''}`);
			await expect(page.getByTestId(screen.ready), screen.id).toBeVisible();
			expect(await scan(page), screen.id).toEqual([]);
		});
	}

	// The three admin routes that need a person to exist before they have anything to render.
	// Each makes its own: a shared one would make these three tests order-dependent against a
	// database every other spec is also writing to.
	test('admin-person', async ({ page }) => {
		await signInAsSteward(page);
		// Lands on the person page, freshly created, with the one-time claim link on screen —
		// the densest state this route has.
		await createJournaler(page, uniqueName('AxeP'));
		expect(await scan(page), 'admin-person').toEqual([]);
	});

	test('admin-prompts', async ({ page }) => {
		await signInAsSteward(page);
		await createJournaler(page, uniqueName('AxeQ'));

		await page.getByTestId('person-prompts-link').click();
		await expect(page.getByTestId('cadence-form')).toBeVisible();
		expect(await scan(page), 'admin-prompts').toEqual([]);
	});

	test('admin-export', async ({ page }) => {
		await signInAsSteward(page);
		const name = uniqueName('AxeX');
		await createJournaler(page, name);

		// The export link lives on the people list, not on the person page — nesting a second
		// anchor inside the row's own link would be invalid markup (see admin/+page.svelte).
		await page.goto('/admin');
		await expect(page.getByTestId('admin-people')).toBeVisible();
		await page
			.locator('li')
			.filter({ hasText: name })
			.getByTestId('admin-person-export-link')
			.click();

		await expect(page.getByTestId('admin-export-submit')).toBeVisible();
		expect(await scan(page), 'admin-export').toEqual([]);
	});
});

/**
 * `/conflicts/[id]`: the one screen in the app where an elder is asked to make a decision about
 * their own words, and the screen a violation would be least forgivable on.
 *
 * A test of its own rather than a step inside the Journaler sweep above, because reaching it
 * needs `context.setOffline` — which is Chromium-only under Playwright (see `offline.spec.ts`),
 * while the sweeps run on every device-matrix project including WebKit ones. Folding it in
 * would have made those projects skip the whole Journaler sweep to get this one state.
 */
test('the two-versions screen passes axe', async ({ browser, page, playwright, browserName }) => {
	test.skip(browserName !== 'chromium', 'context.setOffline + service workers need Chromium');
	test.slow();

	const conflicted = await aConflictedJournaler(browser, page, playwright, 'AxeC');
	try {
		const app = conflicted.journaler.page;

		// The notice itself, on `/journal`, is markup of its own — an alert an elder meets before
		// they have chosen to go anywhere.
		expect(await scan(app), 'conflict notice').toEqual([]);

		await app.getByTestId('conflict-notice-action').click();
		// Both versions rendered, not merely the route loaded: scanning it any earlier would scan
		// a loading state and call the screen clean.
		await expect(app.getByTestId('conflict-version-kept')).toContainText('version B');
		await expect(app.getByTestId('conflict-version-other')).toContainText('version A');
		expect(await scan(app), 'two versions').toEqual([]);
	} finally {
		await conflicted.dispose();
	}
});

/**
 * §20's structural half, which axe deliberately does not enforce for us.
 *
 * `page-has-heading-one` and `landmark-one-main` are `moderate` impact, and `scan()` filters
 * moderate out on purpose (see `fixtures.ts`) — so this test is what makes that filter safe to
 * keep rather than a hole. A screen with no `h1`, two `<main>`s, or an unnamed `nav` is one a
 * screen-reader user has to explore linearly instead of jumping straight to the content.
 */
test('every elder-facing screen has one main, one h1, and no skipped heading levels', async ({
	browser,
	page
}) => {
	test.slow();

	const pages = await buildElderPages(browser, page, 'Landmark');
	try {
		await walkElderScreens(pages, async (target, screen) => {
			const structure = await target.evaluate(() => {
				const textOf = (id: string) => (document.getElementById(id)?.textContent ?? '').trim();
				const accessibleName = (nav: HTMLElement) => {
					const label = (nav.getAttribute('aria-label') ?? '').trim();
					if (label) return label;
					return (nav.getAttribute('aria-labelledby') ?? '')
						.split(/\s+/)
						.filter(Boolean)
						.map(textOf)
						.join(' ')
						.trim();
				};

				return {
					mains: document.querySelectorAll('main').length,
					h1s: Array.from(document.querySelectorAll('h1')).map((heading) =>
						(heading.textContent ?? '').trim()
					),
					unnamedNavs: Array.from(document.querySelectorAll<HTMLElement>('nav')).filter(
						(nav) => !accessibleName(nav)
					).length,
					levels: Array.from(document.querySelectorAll('h1, h2, h3, h4, h5, h6')).map((heading) =>
						Number(heading.tagName.slice(1))
					)
				};
			});

			expect(structure.mains, `${screen.id} — <main> count`).toBe(1);
			expect(structure.h1s, `${screen.id} — <h1> text`).toHaveLength(1);
			expect(structure.h1s[0] ?? '', `${screen.id} — the <h1> must name the screen`).not.toBe('');
			expect(structure.unnamedNavs, `${screen.id} — <nav> elements with no accessible name`).toBe(
				0
			);

			// A level may hold, or drop by any amount (a new section), but may only ever climb by
			// one: h2 → h4 tells a screen-reader user a heading is missing between them.
			const skips = structure.levels
				.map((level, index) => ({ level, previous: structure.levels[index - 1] }))
				.filter((step) => step.previous !== undefined && step.level > step.previous + 1)
				.map((step) => `h${step.previous} → h${step.level}`);
			expect(skips, `${screen.id} — skipped heading levels`).toEqual([]);
		});
	} finally {
		await pages.dispose();
	}
});

/**
 * Everything the browser will move focus to with a Tab, in DOM order.
 *
 * Focus *order* is deliberately not asserted anywhere in this file: Playwright can only observe
 * the order the browser gives it, so an assertion that DOM order matches focus order would
 * compare a list to itself and pass whatever the screen looked like. That check is a scripted
 * manual step (this phase's Manual validation section, with NVDA).
 */
const FOCUSABLE =
	'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), ' +
	'select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

interface Ring {
	outlineStyle: string;
	outlineWidth: number;
	boxShadow: string;
}

/**
 * §20: "visible focus rings". Every stop on the tab ring must *gain* something visible when it
 * takes focus.
 *
 * The comparison against each element's own unfocused style is the whole point. Asserting the
 * absolute form — "the focused element has an outline" — passes vacuously on any control with a
 * border of its own, which is most of them here, and would keep passing after somebody set
 * `outline: none`. So every focusable is measured *before* anything has focus, tagged with an
 * index so the walk can find its own baseline back, and then re-measured while focused.
 */
async function assertVisibleFocusRing(page: Page, scope: string): Promise<void> {
	const baselines = await page.evaluate((selector) => {
		const rings: Record<string, Ring> = {};
		Array.from(document.querySelectorAll<HTMLElement>(selector)).forEach((element, index) => {
			element.setAttribute('data-focus-probe', String(index));
			const style = getComputedStyle(element);
			rings[String(index)] = {
				outlineStyle: style.outlineStyle,
				outlineWidth: Number.parseFloat(style.outlineWidth) || 0,
				boxShadow: style.boxShadow
			};
		});
		return rings;
	}, FOCUSABLE);

	const ringless: string[] = [];
	const visited = new Set<string>();

	for (let press = 0; press < 40; press += 1) {
		await page.keyboard.press('Tab');

		const stop = await page.evaluate(() => {
			const element = document.activeElement;
			if (!(element instanceof HTMLElement) || element === document.body) return null;

			const style = getComputedStyle(element);
			const testId = element.getAttribute('data-testid');
			return {
				probe: element.getAttribute('data-focus-probe'),
				label: testId ? `[data-testid="${testId}"]` : element.tagName.toLowerCase(),
				focused: {
					outlineStyle: style.outlineStyle,
					outlineWidth: Number.parseFloat(style.outlineWidth) || 0,
					boxShadow: style.boxShadow
				} satisfies Ring
			};
		});

		// `null` is the end of the ring: focus has left the document for the browser's own UI.
		if (!stop) break;
		const key = stop.probe ?? `unprobed:${stop.label}`;
		// Tab has wrapped back round to somewhere already measured — every stop has been seen.
		if (visited.has(key)) break;
		visited.add(key);

		// An element that appeared only once something else had focus (a disclosure opening, say)
		// has no baseline, and is held to the absolute rule instead — weaker, but never vacuous:
		// a ≥2px outline or a box-shadow is not something a resting control has by accident.
		const baseline = stop.probe === null ? null : baselines[stop.probe];
		const gainedOutline =
			stop.focused.outlineStyle !== 'none' &&
			stop.focused.outlineWidth >= 2 &&
			(baseline === null ||
				baseline.outlineStyle !== stop.focused.outlineStyle ||
				baseline.outlineWidth !== stop.focused.outlineWidth);
		const gainedShadow =
			stop.focused.boxShadow !== 'none' &&
			(baseline === null || baseline.boxShadow !== stop.focused.boxShadow);

		if (!gainedOutline && !gainedShadow) ringless.push(stop.label);
	}

	// Guards the walk itself: a screen with controls on it that yields no tab stops means the
	// Tab presses went somewhere else, and `ringless` would then be empty for the wrong reason.
	// Signed-out `/unsubscribe` really does have nothing to tab to — it is one sentence telling
	// somebody they have been unsubscribed — so "no focusables at all" is not a failure.
	if (Object.keys(baselines).length > 0) {
		expect(visited.size, `${scope} — has controls, but nothing takes focus`).toBeGreaterThan(0);
	}
	expect(ringless, `${scope} — focus stops with no visible ring`).toEqual([]);
}

test('every elder-facing screen shows a visible focus ring on every stop', async ({
	browser,
	page,
	browserName
}) => {
	// WebKit tabs only between form controls: reaching links with Tab is Safari's "Press Tab to
	// highlight each item on a webpage" preference, off by default, and nothing the app can set.
	// Under WebKit this walk therefore finds almost no stops and would pass vacuously — worse
	// than not running. Chromium (desktop, `android-pixel`, `laptop-small`) is where it counts,
	// and the rings it asserts are declared once globally in `layout.css`, not per browser.
	test.skip(browserName === 'webkit', 'WebKit does not tab to links unless Safari is told to');
	test.slow();

	const pages = await buildElderPages(browser, page, 'Focus');
	try {
		await walkElderScreens(pages, (target, screen) => assertVisibleFocusRing(target, screen.id));
	} finally {
		await pages.dispose();
	}
});

/**
 * §20's "full keyboard operability", reduced to the one path that must never break: somebody
 * who cannot use a mouse or a touchscreen sits down at Home and answers today's question.
 *
 * Tab, then Enter, then the editor — no clicks anywhere in this test.
 */
test('the journaler can reach and trigger the primary action with the keyboard alone', async ({
	browser,
	page,
	browserName
}) => {
	// Same Safari preference as the sweep above: the button *is* a tab stop under WebKit, but the
	// links before it are not, so this would measure a different journey there than the one an
	// elder with a keyboard actually takes.
	test.skip(browserName === 'webkit', 'WebKit does not tab to links unless Safari is told to');

	const journaler = await signInAsNewJournaler(browser, page, 'Keys');
	try {
		const app = journaler.page;
		await app.goto('/home');
		await expect(app.getByTestId('question-slot')).toBeVisible();

		let stops = 0;
		let reached = false;
		while (stops < 40 && !reached) {
			await app.keyboard.press('Tab');
			stops += 1;
			reached = await app.evaluate(
				() => document.activeElement?.hasAttribute('data-primary') ?? false
			);
		}
		expect(reached, 'the primary action must be reachable by Tab alone').toBe(true);

		await app.keyboard.press('Enter');
		await expect(app.getByTestId('entry-editor')).toBeVisible();
	} finally {
		await journaler.dispose();
	}
});

/**
 * §20: "prefers-reduced-motion respected (animations are decorative only)."
 *
 * Today the app has no transitions and no animations at all, so the rule passes by
 * construction — which is exactly the state that quietly stops being true the first time
 * someone adds a fade. This asserts the invariant at runtime rather than trusting a grep:
 * under `prefers-reduced-motion: reduce`, no element on any elder-facing screen may report a
 * non-zero transition-duration or a named animation.
 *
 * The threshold is 1ms, not zero, because `layout.css`'s backstop for this preference collapses
 * every duration to `0.01ms` rather than to `0` — a real reduced-motion override, which must not
 * then trip the guard that asked for it.
 */
const MOTIONLESS_SECONDS = 0.001;

test('the app has no motion to reduce', async ({ browser, page }) => {
	test.slow();

	const pages = await buildElderPages(browser, page, 'Motion');
	try {
		// `emulateMedia` per page rather than `browser.newContext({ reducedMotion })`: the three
		// pages are built by `aFamily`, which owns their contexts, and the preference is a page-
		// level media state either way.
		for (const target of [pages.public, pages.journaler, pages.viewer]) {
			await target.emulateMedia({ reducedMotion: 'reduce' });
		}

		await walkElderScreens(pages, async (target, screen) => {
			const moving = await target.evaluate((threshold) => {
				const longest = (durations: string) =>
					Math.max(
						...durations.split(',').map((part) => {
							const value = Number.parseFloat(part);
							if (!Number.isFinite(value)) return 0;
							return part.trim().endsWith('ms') ? value / 1000 : value;
						})
					);

				return Array.from(document.querySelectorAll<HTMLElement>('*'))
					.filter((element) => {
						const style = getComputedStyle(element);
						return style.animationName !== 'none' || longest(style.transitionDuration) > threshold;
					})
					.map((element) => {
						const testId = element.getAttribute('data-testid');
						return testId ? `[data-testid="${testId}"]` : element.tagName.toLowerCase();
					});
			}, MOTIONLESS_SECONDS);

			expect(moving, `${screen.id} — elements still animating under reduced motion`).toEqual([]);
		});
	} finally {
		await pages.dispose();
	}
});
