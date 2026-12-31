import { readFileSync, globSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Page } from '@playwright/test';
import { expect, test } from './fixtures';
import { buildElderPages, walkElderScreens } from './elder-pages';
import { openOnlyEntry, signInAsNewJournaler, writeBody } from './journaler';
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

	// The help footer arrives after its own fetch and makes the bar a row taller. Measuring before
	// it is there would pass on the shorter bar and never check the one the reader is left with.
	await expect(page.getByTestId('help-footer')).toBeVisible();

	// Polled, because the space `<main>` reserves is republished by a ResizeObserver: whenever the
	// bar's height changes there is a moment before the next paint when the two disagree, and a
	// synchronous read would fail on a layout nobody was ever shown. So no second, unpolled read
	// after this one either. Anything that is still wrong two seconds later is real.
	await expect
		.poll(measure, { message: `${scope} — every tab must stay reachable`, timeout: 2_000 })
		.toEqual([]);
}

/**
 * UX-PRINCIPLES §10 and §19. Search and Settings deliberately live in the
 * header rather than the tab bar — a sixth tab does not fit at 200% font scale, per
 * `(journaler)/+layout.svelte`'s own comment — which makes the header their only doorway. A
 * doorway that scrolls off the top is one an elder pays for again on every long journal, and
 * §19 says 500 items must look as intentional as 0.
 *
 * The header is allowed to give up its place when there is genuinely no room for it:
 * `#lib/shell/stickyHeader.ts` pins it only while the header and the fixed bottom bar together
 * leave at least half the viewport for content, because at 200% font scale on a 390px phone the
 * bar alone takes about half of it (docs/UX-AUDIT.md finding #4). So this asserts the *pairing*
 * rather than stickiness: a control may only be off-screen on a screen whose chrome budget was
 * actually exceeded, never merely because the reader scrolled.
 */
async function assertHeaderStaysReachable(
	page: Page,
	path: string,
	controls: string[]
): Promise<void> {
	await page.goto(path);
	for (const control of controls) await expect(page.getByTestId(control)).toBeVisible();
	// The help footer makes the bar a row taller when its fetch lands, which counts against the
	// chrome budget above — so judge the header against the bar the reader is left with.
	await expect(page.getByTestId('help-footer')).toBeVisible();

	// A page long enough to scroll, without publishing the 500 entries §19 is written about: the
	// defect is about scroll offset, and any overflowing page produces the same offset. The
	// filler goes inside `<main>`, laid out exactly where a long list would be.
	await page.evaluate(() => {
		const filler = document.createElement('div');
		filler.setAttribute('data-testid', 'scroll-filler');
		filler.style.height = '4000px';
		document.querySelector('main')?.append(filler);
		window.scrollTo(0, document.documentElement.scrollHeight);
	});
	await expect
		.poll(() => page.evaluate(() => window.scrollY), { timeout: 2_000 })
		.toBeGreaterThan(0);

	const verdict = async (): Promise<string> =>
		page.evaluate((ids: string[]) => {
			const root = document.documentElement;
			const viewportHeight = root.clientHeight;
			const header = document.querySelector('header');
			const bar = document
				.querySelector<HTMLElement>('nav[aria-label="Main"]')
				?.closest('div.fixed');
			const chrome =
				(header?.getBoundingClientRect().height ?? 0) + (bar?.getBoundingClientRect().height ?? 0);

			const stranded: string[] = [];
			for (const id of ids) {
				const control = document.querySelector<HTMLElement>(`[data-testid="${id}"]`);
				if (!control) {
					stranded.push(`${id}: not rendered at all`);
					continue;
				}
				const box = control.getBoundingClientRect();
				// The ±1 absorbs sub-pixel rounding, as `assertTabsFitHere` above does.
				if (box.top < -1 || box.bottom > viewportHeight + 1) {
					const span = `${Math.round(box.top)}–${Math.round(box.bottom)}px`;
					stranded.push(`${id}: sits at ${span} down a ${viewportHeight}px viewport`);
					continue;
				}
				// On screen but covered is the same thing as missing, to the person tapping it.
				const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
				if (!hit || !control.contains(hit)) stranded.push(`${id}: something else is on top of it`);
			}
			if (stranded.length === 0) return 'reachable';
			// The one legitimate reason to be unreachable: there was no room to keep it. Anything
			// else is the header having scrolled away from a reader who had room for it.
			if (chrome > viewportHeight * 0.5) return 'reachable';
			return `${stranded.join('; ')} — with only ${Math.round(chrome)}px of chrome on a ${viewportHeight}px viewport, there was room to keep it`;
		}, controls);

	// Polled for the same reason `assertTabsFitHere` polls: the sticky decision is republished by
	// a ResizeObserver, so a synchronous read can land a frame before the answer.
	await expect
		.poll(verdict, {
			message: `${path} — the header's controls must stay reachable`,
			timeout: 2_000
		})
		.toBe('reachable');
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

test("the header's controls stay reachable however far a screen is scrolled", async ({
	browser,
	page
}) => {
	const family = await aFamily(browser, page, 'HeaderFit');
	try {
		await assertHeaderStaysReachable(family.journaler.page, '/journal', [
			'journaler-search',
			'settings-open'
		]);
		await assertHeaderStaysReachable(family.viewer.page, '/feed', ['settings-open']);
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

/**
 * Phase 6: the remaining UX-PRINCIPLES rules with no mechanical evidence before this phase —
 * §3, §5's source-level half, §6, §10, and §12. See `docs/UX-AUDIT.md` for the rule text and
 * where each row's Status cell now points back here.
 */

/** UX-PRINCIPLES §3: no thin type, no all-caps prose, no text laid over a background image. */
async function assertTypeHygiene(page: Page, scope: string): Promise<void> {
	const problems = await page.evaluate(() => {
		const found: string[] = [];
		for (const element of Array.from(document.querySelectorAll<HTMLElement>('*'))) {
			// Only an element that owns a real text node itself — not one whose "text" is entirely
			// its children's — so a violation is attributed to the element actually rendering it.
			const hasOwnText = Array.from(element.childNodes).some(
				(node) => node.nodeType === Node.TEXT_NODE && (node.textContent ?? '').trim() !== ''
			);
			if (!hasOwnText) continue;

			const text = (element.textContent ?? '').trim();
			const style = getComputedStyle(element);
			const testId = element.getAttribute('data-testid');
			const label = testId ? `[data-testid="${testId}"]` : element.tagName.toLowerCase();

			const weight = Number.parseInt(style.fontWeight, 10);
			if (Number.isFinite(weight) && weight < 400) found.push(`${label}: fontWeight ${weight}`);

			// More than three words: a short all-caps label (a badge, a tab) is a legitimate UI
			// convention: this app has none today, but §3's rule is specifically about *prose*.
			if (style.textTransform === 'uppercase' && text.split(/\s+/).length > 3) {
				found.push(`${label}: uppercase prose "${text.slice(0, 40)}"`);
			}

			if (style.backgroundImage !== 'none') found.push(`${label}: text over a background-image`);
		}
		return found;
	});
	expect(problems, `${scope} — §3 type hygiene`).toEqual([]);
}

test('no elder-facing screen uses thin type, all-caps prose, or text over an image', async ({
	browser,
	page
}) => {
	test.slow();
	const pages = await buildElderPages(browser, page, 'TypeHygiene');
	try {
		await walkElderScreens(pages, (target, screen) => assertTypeHygiene(target, screen.id));
	} finally {
		await pages.dispose();
	}
});

const srcDir = join(dirname(fileURLToPath(import.meta.url)), '..', 'src');

/** Every line of every `.svelte`/`.ts` source file under `frontend/src`, tagged with its file:line. */
function sourceLines(): { file: string; line: number; text: string }[] {
	const lines: { file: string; line: number; text: string }[] = [];
	for (const file of globSync(join(srcDir, '**/*.{svelte,ts}'))) {
		readFileSync(file, 'utf-8')
			.split('\n')
			.forEach((text, index) => lines.push({ file, line: index + 1, text }));
	}
	return lines;
}

function grepSource(patterns: readonly RegExp[]): string[] {
	return sourceLines()
		.filter(({ text }) => patterns.some((pattern) => pattern.test(text)))
		.map(({ file, line, text }) => `${file}:${line}: ${text.trim()}`);
}

/**
 * UX-PRINCIPLES §5: no drag-and-drop, no double-tap, no right-click/long-press-only semantics.
 *
 * Phase 1's touch-target and hover sweeps cover the checkable DOM-level subset; the rest — no
 * component *binds* one of these handlers at all, anywhere in the app — is a source read, not
 * something a running page can prove a negative about. Recorded as `grep -rn
 * "ondrag\|ondrop\|ondblclick\|oncontextmenu\|draggable" frontend/src`: zero hits. Kept as an
 * assertion so it stays that way.
 */
test('nothing elder-facing needs a drag, a double-tap, or a long press', () => {
	const hits = grepSource([
		/\bondrag\w*\s*=/i,
		/\bondrop\s*=/i,
		/\bondblclick\s*=/i,
		/\boncontextmenu\s*=/i,
		/\bdraggable\s*=/i,
		/addEventListener\(\s*['"](dragstart|drop|dblclick|contextmenu)['"]/i
	]);
	expect(hits, '§5 — drag/drop/double-tap/long-press handlers under frontend/src').toEqual([]);
});

/**
 * UX-PRINCIPLES §6: scrolling is vertical only — no carousels, no swipe-to-act.
 *
 * Phase 1's horizontal-scroll test covers the layout half (nothing overflows sideways); this is
 * the other half — no component binds a touch-swipe handler at all.
 */
test('no elder-facing screen binds a swipe gesture', () => {
	const hits = grepSource([
		/\bontouchstart\s*=/i,
		/\bontouchmove\s*=/i,
		/addEventListener\(\s*['"](touchstart|touchmove)['"]/i
	]);
	expect(hits, '§6 — touchstart/touchmove handlers under frontend/src').toEqual([]);
});

interface LayoutBox {
	x: number;
	y: number;
	width: number;
	height: number;
}

interface LayoutBoxes {
	tabBar: LayoutBox | null;
	primary: LayoutBox | null;
}

/** The tab bar's and `[data-primary]`'s current position, rounded — see `captureLayoutBoxes`. */
function roundBox(box: LayoutBox | null): LayoutBox | null {
	if (box === null) return null;
	return {
		x: Math.round(box.x),
		y: Math.round(box.y),
		width: Math.round(box.width),
		height: Math.round(box.height)
	};
}

/**
 * UX-PRINCIPLES §10: same button, same place, every screen — no layout that reflows controls
 * between visits.
 *
 * Rounded to the nearest pixel: sub-pixel jitter between two otherwise-identical layout passes
 * is a rendering artifact, not a reflow, and would make this test assert something nobody could
 * ever see.
 *
 * Polled until two consecutive reads agree, for the same reason `assertTabsFitHere` above
 * polls: the bar's own height is republished by a `ResizeObserver` (`#lib/shell/bottomBar.ts`)
 * a frame after layout settles, so a single synchronous read right after navigation can catch a
 * mid-transition value — reproduced on `mobile-iphone`, where `viewer-search`'s bar read back at
 * double height on the second visit before settling to the first visit's value.
 */
async function captureLayoutBoxes(page: Page): Promise<LayoutBoxes> {
	const read = async (): Promise<LayoutBoxes> => {
		const tabBar = page.locator('nav[aria-label="Main"]');
		const primary = page.locator('[data-primary]');
		return {
			tabBar: roundBox((await tabBar.count()) > 0 ? await tabBar.boundingBox() : null),
			primary: roundBox((await primary.count()) > 0 ? await primary.first().boundingBox() : null)
		};
	};

	let previous = await read();
	await expect
		.poll(
			async () => {
				const next = await read();
				const stable = JSON.stringify(next) === JSON.stringify(previous);
				previous = next;
				return stable;
			},
			{ timeout: 2_000 }
		)
		.toBe(true);
	return previous;
}

test('controls stay in the same place between visits', async ({ browser, page }) => {
	// A full walk of every elder-facing screen, three times over (twice in-session, once after a
	// reload) — the same cost shape as the other full-suite walks in this file.
	test.slow();

	const pages = await buildElderPages(browser, page, 'Placement');
	try {
		await walkElderScreens(pages, async (target, screen) => {
			const firstVisit = await captureLayoutBoxes(target);

			await target.goto(screen.path);
			await expect(target.getByTestId(screen.ready), screen.id).toBeVisible();
			const secondVisit = await captureLayoutBoxes(target);

			await target.reload();
			await expect(target.getByTestId(screen.ready), screen.id).toBeVisible();
			const afterReload = await captureLayoutBoxes(target);

			expect(secondVisit, `${screen.id} — second visit vs first`).toEqual(firstVisit);
			expect(afterReload, `${screen.id} — after a reload vs first`).toEqual(firstVisit);
		});
	} finally {
		await pages.dispose();
	}
});

/**
 * UX-PRINCIPLES §12: undo instead of confirm; delete = trash, one level down, never beside Save.
 *
 * `SaveBar.svelte` and `entries/[id]/+page.svelte` both say as much in their own comments; this
 * is the regression test that keeps it true. A control counts as "beside Save" if it is a DOM
 * sibling of the save button and its accessible name reads as destructive — the exact mis-tap
 * shape §12 rules out.
 */
async function assertNoDestructiveSiblingOfSave(page: Page, scope: string): Promise<void> {
	const problems = await page.evaluate((label) => {
		const accessibleName = (element: Element): string =>
			(element.getAttribute('aria-label') ?? element.textContent ?? '').trim();
		const found: string[] = [];
		for (const save of Array.from(document.querySelectorAll('[data-testid="entry-save"]'))) {
			const parent = save.parentElement;
			if (!parent) continue;
			for (const sibling of Array.from(parent.children)) {
				if (sibling === save) continue;
				const name = accessibleName(sibling);
				if (/delete|remove|discard/i.test(name)) found.push(`${label}: sibling "${name}"`);
			}
		}
		return found;
	}, scope);
	expect(problems, `${scope} — §12 nothing destructive beside Save`).toEqual([]);
}

test('nothing destructive sits beside Save', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Destr');
	try {
		const app = journaler.page;

		await app.goto('/write');
		await writeBody(app, `A quiet afternoon by the window — ${uniqueName('destr')}.`);
		await assertNoDestructiveSiblingOfSave(app, 'write (editor)');

		await app.getByTestId('entry-save').click();
		await expect(app.getByTestId('save-confirmation')).toBeVisible();

		await app.getByTestId('tab-journal').click();
		await openOnlyEntry(app);
		// entry-read carries no save control of its own, so this is a vacuous but cheap pass —
		// worth asserting anyway so an editor merged onto this screen later stays covered.
		await assertNoDestructiveSiblingOfSave(app, 'entry-read');

		await app.getByTestId('entry-edit-link').click();
		await expect(app.getByTestId('entry-editor')).toBeVisible();
		await assertNoDestructiveSiblingOfSave(app, 'entry-edit (editor)');

		// The second half of §12: trash lives one level down, reachable only through Settings —
		// never as a direct control on the screen a writer normally sees.
		await app.goto('/journal');
		await expect(app.getByRole('link', { name: /trash/i })).toHaveCount(0);
		await expect(app.getByRole('button', { name: /trash/i })).toHaveCount(0);
		await app.getByTestId('settings-open').click();
		await expect(app.getByTestId('settings-trash-link')).toBeVisible();
	} finally {
		await journaler.dispose();
	}
});
