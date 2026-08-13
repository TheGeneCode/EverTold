import type { Browser, Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { signInAsNewJournaler } from './journaler';
import { uniqueName } from './steward';
import { ELDER_SCREENS, type Screen } from './screens';
import { aFamily, publishEntry, reloadUntil } from './viewer';

/**
 * The mechanical half of the UX-PRINCIPLES audit (docs/UX-AUDIT.md), run on every project —
 * including the device-matrix ones `playwright.config.ts` filters to this file plus `a11y.spec.ts`.
 *
 * Every screen this file walks is drawn from `ELDER_SCREENS`, so a route added later without an
 * entry there is invisible here too — `screens.ts` is the single source of truth for what "every
 * elder-facing screen" means.
 */

const PHONE_PROJECTS = new Set([
	'mobile-iphone',
	'iphone-200pct',
	'android-pixel',
	'android-pixel-200pct'
]);

/**
 * Every visible tappable on `page`, aggregated into one failure rather than the first one found
 * — a 12-target screen otherwise takes 12 test runs to fix.
 *
 * A radio/checkbox wrapped in a `<label>` is measured by its label, not its own tiny native
 * control: clicking anywhere in the label toggles the input, so the label *is* the real target —
 * exactly the pattern `MemoryDatePicker` and the audiences/admin-prompts default pickers already
 * use (a `min-h-touch` label around a small native `<input>`).
 */
async function assertTouchTargets(page: Page, scope: string): Promise<void> {
	const failures = await page.evaluate(() => {
		const SELECTOR =
			'a[href], button, input:not([type="hidden"]), select, textarea, [role="button"]';
		const found: { label: string; height: number }[] = [];
		for (const element of Array.from(document.querySelectorAll<HTMLElement>(SELECTOR))) {
			const style = getComputedStyle(element);
			// `display: contents` lays out nothing of its own; hidden elements are never tappable.
			if (style.display === 'contents' || style.display === 'none') continue;
			if (style.visibility === 'hidden') continue;

			const isBoxInput =
				element instanceof HTMLInputElement &&
				(element.type === 'radio' || element.type === 'checkbox');
			const measured = (isBoxInput ? element.closest('label') : null) ?? element;

			const box = measured.getBoundingClientRect();
			if (box.width === 0 && box.height === 0) continue;
			if (box.height < 48) {
				const testId = element.getAttribute('data-testid');
				found.push({
					label: testId ? `[data-testid="${testId}"]` : element.tagName.toLowerCase(),
					height: Math.round(box.height)
				});
			}
		}
		return found;
	});

	expect(
		failures.map((failure) => `${failure.label}: ${failure.height}px`),
		`${scope} — touch targets under 48px`
	).toEqual([]);
}

/**
 * The root font-size scale currently in effect, read back from the DOM rather than trusted from
 * the fixture value directly — `fixtures.ts` only writes the init script when `fontScale !== 1`,
 * so an unset style genuinely means "1", not "unknown".
 */
async function currentFontScale(page: Page): Promise<number> {
	const raw = await page.evaluate(() => document.documentElement.style.fontSize);
	if (!raw) return 1;
	const percent = Number.parseFloat(raw);
	return Number.isFinite(percent) && percent > 0 ? percent / 100 : 1;
}

/** UX-PRINCIPLES §1: body text scales with the root, and its line-height stays generous. */
async function assertBodyType(page: Page): Promise<void> {
	const scale = await currentFontScale(page);
	const body = await page.evaluate(() => {
		const style = getComputedStyle(document.body);
		return {
			fontSize: Number.parseFloat(style.fontSize),
			lineHeight: Number.parseFloat(style.lineHeight)
		};
	});
	expect(body.fontSize, `body font-size at ${scale}x scale`).toBeGreaterThanOrEqual(18 * scale);
	expect(body.lineHeight / body.fontSize, 'body line-height / font-size').toBeGreaterThanOrEqual(
		1.5
	);
}

/** UX-PRINCIPLES §8: worded tabs, a named landmark, and never a hamburger. */
async function assertTabBar(
	page: Page,
	homePath: string,
	allowedCounts: readonly number[]
): Promise<void> {
	await page.goto(homePath);
	const nav = page.locator('nav[aria-label="Main"]');
	await expect(nav).toBeVisible();

	const tabs = page.locator('[data-testid^="tab-"]');
	const minCount = Math.min(...allowedCounts);
	await expect.poll(() => tabs.count()).toBeGreaterThanOrEqual(minCount);
	const count = await tabs.count();
	expect(allowedCounts, `tab count ${count}`).toContain(count);

	for (const tab of await tabs.all()) {
		await expect(tab, 'a tab must carry a word label, not just an icon').not.toBeEmpty();
	}

	await expect(page.locator('[aria-label*="menu" i], [data-testid*="hamburger" i]')).toHaveCount(0);
}

/** UX-PRINCIPLES §5: nothing whose only cue is a tooltip or a mouseover-only handler. */
async function assertNoHoverOnly(page: Page): Promise<void> {
	const result = await page.evaluate(() => {
		const bodyText = document.body.textContent ?? '';
		const orphanTitles: string[] = [];
		for (const element of Array.from(document.querySelectorAll<HTMLElement>('[title]'))) {
			const title = element.getAttribute('title')?.trim();
			if (title && !bodyText.includes(title)) orphanTitles.push(title);
		}
		return {
			orphanTitles,
			inlineHoverHandlers: document.querySelectorAll('[onmouseover], [onmouseenter]').length
		};
	});
	expect(result.orphanTitles, 'title text with no visible counterpart').toEqual([]);
	expect(result.inlineHoverHandlers, 'inline onmouseover/onmouseenter handlers').toBe(0);
}

/**
 * UX-PRINCIPLES §7, generalized: `[data-primary]` is what makes "one primary action per screen"
 * mechanically checkable at all, and three components now carry it (`TodaysQuestion`, `SaveBar`,
 * `PromptComposer`) across five-plus elder screens — but only `/home` was ever swept for it (see
 * the dedicated test below, which predates this one and keeps its extra ≥56px/width assertions).
 * A screen combining two of those components would reproduce the exact §7 bug this phase already
 * found and fixed on `/home`, just on a different route, with nothing here catching it. This
 * generalizes the check to every non-dynamic elder-facing screen `walkElderScreens` can reach.
 */
async function assertAtMostOnePrimaryAction(page: Page, scope: string): Promise<void> {
	const count = await page.locator('[data-primary]').count();
	expect(count, `${scope} — [data-primary] count`).toBeLessThanOrEqual(1);
}

interface ElderPages {
	readonly public: Page;
	readonly journaler: Page;
	readonly viewer: Page;
	dispose(): Promise<void>;
}

/**
 * One of each persona `ELDER_SCREENS` needs: a signed-out page for the public rows, and a
 * Journaler + Viewer pair (via `aFamily`) for the rest. Every screen this builds `SCREENS` names
 * as elder-facing settles on an *empty* state (`journal-empty`, `feed-empty`, `asks-empty`), so a
 * fresh family with nothing published is exactly what the walk needs — no entries to seed.
 */
async function buildElderPages(browser: Browser, page: Page, prefix: string): Promise<ElderPages> {
	const family = await aFamily(browser, page, prefix);
	const publicContext = await browser.newContext();
	const publicPage = await publicContext.newPage();
	return {
		public: publicPage,
		journaler: family.journaler.page,
		viewer: family.viewer.page,
		dispose: async () => {
			await family.dispose();
			await publicContext.close();
		}
	};
}

/** Navigate every non-dynamic elder-facing screen and run `assertion` once it has settled. */
async function walkElderScreens(
	pages: ElderPages,
	assertion: (page: Page, screen: Screen) => Promise<void>
): Promise<void> {
	for (const screen of ELDER_SCREENS) {
		if (screen.dynamic) continue;
		const target = pages[screen.persona as 'public' | 'journaler' | 'viewer'];
		await target.goto(screen.path);
		await expect(target.getByTestId(screen.ready), screen.id).toBeVisible();
		await assertion(target, screen);
	}
}

test('every elder-facing screen keeps ≥48px touch targets', async ({ browser, page }) => {
	// Roughly a dozen elder-facing screens, each read fully rather than short-circuited on the
	// first failing target — see `assertTouchTargets`'s own reasoning.
	test.slow();
	const pages = await buildElderPages(browser, page, 'Touch');
	try {
		await walkElderScreens(pages, (target, screen) => assertTouchTargets(target, screen.id));
	} finally {
		await pages.dispose();
	}
});

test('body type is at least 18px and lines are at least 1.5', async ({ browser, page }) => {
	const family = await aFamily(browser, page, 'Type');
	try {
		const app = family.journaler.page;
		for (const path of ['/home', '/write', '/journal']) {
			await app.goto(path);
			await assertBodyType(app);
		}

		const reader = family.viewer.page;
		await reader.goto('/feed');
		await assertBodyType(reader);

		// A real entry to reach the reading view (`/read/[id]`): published as the Journaler, then
		// opened as the Viewer through the feed, exactly as a family actually would.
		const title = `A quiet Tuesday — ${uniqueName('type')}`;
		await publishEntry(app, title, 'Nothing much happened, and that was rather the point.');
		const feedRow = await reloadUntil(reader, '/feed', (target) =>
			target.getByTestId('feed-item').filter({ hasText: title })
		);
		await feedRow.click();
		await expect(reader.getByTestId('viewer-entry-read')).toBeVisible();
		await assertBodyType(reader);

		// §1's iOS-zoom floor for the editor textarea — this test replaces the check that used to
		// live in a11y.spec.ts's "phone layout" test, now that both of its assertions live here.
		await app.goto('/write');
		const editorFontSize = await app
			.getByTestId('entry-body')
			.evaluate((element) => Number.parseFloat(getComputedStyle(element).fontSize));
		expect(editorFontSize).toBeGreaterThanOrEqual(16);
	} finally {
		await family.dispose();
	}
});

test('the bottom tab bar is present, labelled in words, and never a hamburger', async ({
	browser,
	page
}) => {
	const family = await aFamily(browser, page, 'Tabs');
	try {
		await assertTabBar(family.journaler.page, '/home', [4, 5]);
		await assertTabBar(family.viewer.page, '/feed', [3, 4]);
	} finally {
		await family.dispose();
	}
});

test('no elder-facing screen scrolls horizontally', async ({ browser, page }) => {
	const pages = await buildElderPages(browser, page, 'Scroll');
	try {
		await walkElderScreens(pages, async (target, screen) => {
			const overflow = await target.evaluate(() => ({
				scrollWidth: document.documentElement.scrollWidth,
				clientWidth: document.documentElement.clientWidth
			}));
			// The +1 absorbs sub-pixel rounding. This is the test that earns the 200%-font
			// projects their keep — reflow at 200% is exactly what a fixed-width control fails at.
			expect(
				overflow.scrollWidth,
				`${screen.id}: scrollWidth ${overflow.scrollWidth} vs clientWidth ${overflow.clientWidth}`
			).toBeLessThanOrEqual(overflow.clientWidth + 1);
		});
	} finally {
		await pages.dispose();
	}
});

test('the journaler home offers one primary action', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Primary');
	try {
		const app = journaler.page;
		await app.goto('/home');
		await expect(app.getByTestId('question-slot')).toBeVisible();

		const primaries = app.locator('[data-primary]');
		await expect(primaries).toHaveCount(1);

		const box = await primaries.first().boundingBox();
		expect(box, 'the primary action must be laid out').not.toBeNull();
		expect(box!.height).toBeGreaterThanOrEqual(56);

		if (PHONE_PROJECTS.has(test.info().project.name)) {
			// main's own *content* width, not its border-box: `main` carries `px-4` of its own, and
			// a full-width primary action can never fill space its own container reserves for
			// itself. `main`'s outer box always includes that padding, so comparing against it would
			// forbid "full-width" from ever passing by construction.
			const mainContentWidth = await app
				.locator('main')
				.first()
				.evaluate((element) => {
					const style = getComputedStyle(element);
					return (
						element.clientWidth -
						Number.parseFloat(style.paddingLeft) -
						Number.parseFloat(style.paddingRight)
					);
				});
			expect(box!.width / mainContentWidth).toBeGreaterThanOrEqual(0.9);
		}
	} finally {
		await journaler.dispose();
	}
});

test('no elder-facing screen shows more than one primary action', async ({ browser, page }) => {
	const pages = await buildElderPages(browser, page, 'PrimarySweep');
	try {
		await walkElderScreens(pages, (target, screen) =>
			assertAtMostOnePrimaryAction(target, screen.id)
		);
	} finally {
		await pages.dispose();
	}
});

/**
 * The one dynamic elder screen state `walkElderScreens` cannot reach on its own: the Viewer's
 * reading view with the follow-up composer open (`asking`). `PromptComposer`'s submit button
 * carries `data-primary` there, same as everywhere else it's used — worth pinning explicitly
 * since `viewer-read` is `dynamic: true` and so sits outside the generic sweep above.
 */
test('the viewer reading view has one primary action once the follow-up composer is open', async ({
	browser,
	page
}) => {
	const family = await aFamily(browser, page, 'PrimaryFollowup');
	try {
		const app = family.journaler.page;
		const title = `A walk before supper — ${uniqueName('primaryfu')}`;
		await publishEntry(app, title, 'Nothing eventful, and that was the whole point of it.');

		const reader = family.viewer.page;
		const feedRow = await reloadUntil(reader, '/feed', (target) =>
			target.getByTestId('feed-item').filter({ hasText: title })
		);
		await feedRow.click();
		await expect(reader.getByTestId('viewer-entry-read')).toBeVisible();

		// Before the composer opens: nothing on this screen carries data-primary at all yet.
		await expect(reader.locator('[data-primary]')).toHaveCount(0);

		await reader.getByTestId('viewer-entry-ask').click();
		await expect(reader.getByTestId('viewer-followup-section')).toBeVisible();
		await expect(reader.locator('[data-primary]')).toHaveCount(1);
	} finally {
		await family.dispose();
	}
});

test('nothing is reachable by hover alone', async ({ browser, page }) => {
	// The general form of §5 (no affordance that only appears on `:hover`) is not mechanically
	// checkable cross-browser — it is scripted as a manual check in this plan's Manual validation
	// section instead. This test asserts the narrower, checkable rule described above.
	const pages = await buildElderPages(browser, page, 'Hover');
	try {
		await walkElderScreens(pages, (target) => assertNoHoverOnly(target));
	} finally {
		await pages.dispose();
	}
});
