import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { buildElderPages, walkElderScreens } from './elder-pages';
import { signInAsNewJournaler } from './journaler';
import { uniqueName } from './steward';
import { aFamily, openFeedRow, publishEntry, reloadUntil } from './viewer';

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

/**
 * UX-PRINCIPLES §8, in the form phase 1's real-hardware pass found broken.
 *
 * On a Pixel 9 at maximum Display size *and* maximum Font size, the fourth tab (My Journal) sat
 * off the right-hand edge of a fixed-position row — and because a fixed element adds nothing to
 * the document's scroll height, there was nothing to scroll to reach it (docs/UX-AUDIT.md,
 * finding 2, blocker). "No horizontal scrolling" passed the whole time: the overflow was the
 * bar's, and `documentElement.scrollWidth` never knew about it.
 *
 * So this measures the bar itself rather than the document, on the 200%-font projects as well
 * as the ordinary ones, and asserts three things a tab needs in order to be a tab: it is inside
 * the viewport, nothing is on top of it, and `<main>` reserves at least the room the bar takes
 * so the content it scrolls over is never hidden underneath it.
 */
async function assertTabBarIsReachable(page: Page, homePath: string): Promise<void> {
	await page.goto(homePath);
	await expect(page.locator('nav[aria-label="Main"]')).toBeVisible();
	await assertTabsFitHere(page, homePath);

	// And again at the width the finding was actually reported at. Android's Display-size slider
	// is a second, independent multiplier on top of the font slider: at its maximum a Pixel
	// reports roughly a 320px-wide viewport, which is narrower than any device profile in
	// `playwright.config.ts`. Both sliders at maximum is the combination that hid the tab, and
	// 320px is also the narrowest phone still in use, so it is worth holding every project to.
	const original = page.viewportSize();
	if (original) {
		await page.setViewportSize({ width: 320, height: original.height });
		try {
			await assertTabsFitHere(page, `${homePath} at 320px`);
		} finally {
			await page.setViewportSize(original);
		}
	}
}

async function assertTabsFitHere(page: Page, scope: string): Promise<void> {
	const measure = () =>
		page.evaluate(() => {
			const problems: string[] = [];
			const viewportWidth = document.documentElement.clientWidth;
			const viewportHeight = document.documentElement.clientHeight;
			const tabs = Array.from(document.querySelectorAll<HTMLElement>('[data-testid^="tab-"]'));

			for (const tab of tabs) {
				const id = tab.getAttribute('data-testid') ?? 'tab';
				const box = tab.getBoundingClientRect();
				// The ±1 absorbs sub-pixel rounding, here and below.
				if (box.left < -1 || box.right > viewportWidth + 1) {
					const span = `${Math.round(box.left)}–${Math.round(box.right)}px`;
					problems.push(`${id}: sits at ${span} across a ${viewportWidth}px viewport`);
				}
				if (box.top < -1 || box.bottom > viewportHeight + 1) {
					const span = `${Math.round(box.top)}–${Math.round(box.bottom)}px`;
					problems.push(`${id}: sits at ${span} down a ${viewportHeight}px viewport`);
				}
				// On screen but covered is the same thing as missing, to the person tapping it.
				const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
				if (!hit || !tab.contains(hit)) problems.push(`${id}: something else is on top of it`);
			}

			const main = document.querySelector('main');
			// The bar is the fixed container the tabs live in; `--bottom-bar` is measured from it.
			const bar = tabs[0]?.closest('div');
			if (main && bar) {
				const reserved = Number.parseFloat(getComputedStyle(main).paddingBottom);
				const barHeight = bar.getBoundingClientRect().height;
				if (reserved + 1 < barHeight) {
					problems.push(
						`<main> reserves ${Math.round(reserved)}px for a ${Math.round(barHeight)}px bar`
					);
				}
			}
			return problems;
		});

	// Polled, because the space `<main>` reserves is republished by a ResizeObserver: after a
	// viewport change the bar's new height is a frame away, and a synchronous read would fail on
	// a layout nobody was ever shown. Anything that is still wrong a second later is real.
	await expect.poll(measure, { timeout: 2_000 }).toEqual([]);
	expect(await measure(), `${scope} — every tab must stay reachable`).toEqual([]);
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
		// `openFeedRow`, not `.click()`: at a large OS font scale on a narrow phone the fixed
		// header and tab bar's own rem-scaled touch targets can together approach the viewport
		// height, and a pointer click's target point can resolve underneath the fixed bar
		// however the row is scrolled. See the helper's own comment in `viewer.ts`.
		await openFeedRow(feedRow);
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

test('every tab stays on screen and clear of the content at any font scale', async ({
	browser,
	page
}) => {
	const family = await aFamily(browser, page, 'TabFit');
	try {
		await assertTabBarIsReachable(family.journaler.page, '/home');
		await assertTabBarIsReachable(family.viewer.page, '/feed');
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
	// `buildElderPages` builds a full family (Journaler + Viewer + a signed-out context) before
	// the walk even starts. Fits the default 30s budget on desktop; on a loaded worker pool it
	// does not always, and a timeout here would read as a real §7 regression.
	test.slow();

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
	// A full publish → reload-poll → claim round trip. Fits the default 30s budget on desktop and
	// does not on the 200%-font projects, where every reflow this test waits through costs more.
	test.slow();

	// A short prefix, like most of this file's other `aFamily` callers — `PrimaryFollowup` used
	// to be the odd one out, and it fed straight into the feed card's headline
	// (`strings.viewer.feedHeadline`, "{name} wrote: {title}"), making an already-tall card
	// taller still for no reason this test needs.
	const family = await aFamily(browser, page, 'PFol');
	try {
		const app = family.journaler.page;
		const title = `A walk before supper — ${uniqueName('fu')}`;
		await publishEntry(app, title, 'Nothing eventful, and that was the whole point of it.');

		const reader = family.viewer.page;
		const feedRow = await reloadUntil(reader, '/feed', (target) =>
			target.getByTestId('feed-item').filter({ hasText: title })
		);
		await openFeedRow(feedRow);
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
	//
	// `test.slow()` for the same reason the primary-action sweep above needs it: `buildElderPages`
	// builds a full family before the walk starts, and that cost plus the walk itself can outrun
	// the default 30s budget on a loaded worker pool.
	test.slow();

	const pages = await buildElderPages(browser, page, 'Hover');
	try {
		await walkElderScreens(pages, (target) => assertNoHoverOnly(target));
	} finally {
		await pages.dispose();
	}
});
