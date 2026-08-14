import AxeBuilder from '@axe-core/playwright';
import { test as base, type Browser, type BrowserContext, type Page } from '@playwright/test';

/**
 * UX-PRINCIPLES §21: the core screens pass axe, and a regression fails the suite.
 *
 * Filtered to serious and critical impact deliberately. Asserting zero violations at every
 * impact level makes the gate noisy enough that people start switching it off; serious and
 * critical is the band where an elder genuinely cannot use the screen.
 */
export async function scan(page: Page): Promise<string[]> {
	const results = await new AxeBuilder({ page })
		.withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
		.analyze();

	return results.violations
		.filter((violation) => violation.impact === 'serious' || violation.impact === 'critical')
		.map(
			(violation) =>
				`${violation.id} (${violation.impact}): ${violation.nodes
					.map((node) => node.target.join(' '))
					.join(', ')}`
		);
}

/**
 * OS/browser font scaling, emulated.
 *
 * Playwright has no OS-font-scale control. `layout.css` pins `html { font-size: 100% }` and
 * defines the entire type scale in rem, so moving the root font size is precisely what an OS
 * scale does to this app — including how it reflows. A `deviceScaleFactor` would zoom pixels
 * instead and prove nothing about reflow.
 *
 * `addInitScript` rather than a post-load `evaluate`: the scale has to be in place for first
 * paint, or a layout assertion can read a frame laid out at 100%.
 *
 * The `page` override must come *after* the `fontScale` option declaration below and must call
 * `use(page)` exactly once.
 */
export const test = base.extend<{ fontScale: number }>({
	fontScale: [1, { option: true }],
	page: async ({ page, fontScale }, use) => {
		await applyFontScale(page, fontScale);
		await use(page);
	}
});

/**
 * Put the scale in place before first paint. Shared by the fixture and `newScaledContext`.
 *
 * The `DOMContentLoaded` listener is not belt-and-braces, it is the whole thing working: an init
 * script is evaluated before the page's own scripts, which is *also* before the parser has
 * created `<html>`, so the original one-line version assigned to a `document.documentElement`
 * that was still null and threw. Every 200%-font project has therefore been running at 100%
 * since phase 1 — a silent pass, which is the worst kind. `ux-rules.spec.ts` reads the scale
 * back off the DOM rather than trusting the option, so its §1 assertions quietly relaxed to the
 * 100% thresholds instead of failing.
 *
 * Inline style rather than an injected rule: it beats `layout.css`'s `html { font-size: 100% }`
 * without `!important`, which is exactly what an OS-level scale does to this app.
 */
async function applyFontScale(target: Page | BrowserContext, scale: number): Promise<void> {
	if (scale === 1) return;
	await target.addInitScript((value) => {
		const apply = () => {
			document.documentElement.style.fontSize = `${value * 100}%`;
		};
		if (document.documentElement) apply();
		document.addEventListener('DOMContentLoaded', apply);
	}, scale);
}

/**
 * The running project's `fontScale`, read from the project config rather than the fixture.
 *
 * `newScaledContext` below is called from plain helpers (`claimAsJournaler`, `claimAsViewer`,
 * `buildElderPages`) that have no fixtures in scope and are also used by specs running on the
 * base `test`. `test.info()` is available to all of them and knows which project is running.
 */
function projectFontScale(): number {
	return (test.info().project.use as { fontScale?: number }).fontScale ?? 1;
}

/**
 * A fresh context that carries the project's font scale — use this instead of
 * `browser.newContext()` anywhere an audited page is created.
 *
 * Why it has to exist: the `page` override above only scales the fixture's own page, and that
 * page is the *Steward's*. Every elder-facing page in this suite is created by a helper calling
 * `browser.newContext()` (a claim sets a session cookie, so each identity needs its own jar) —
 * so the whole point of the `iphone-200pct` and `android-pixel-200pct` projects, auditing the
 * elder's screens at 200%, was running at 100% and finding nothing. Phase 1's manual pass on
 * real hardware found the tab bar unusable at that scale (docs/UX-AUDIT.md, finding 2) on
 * screens these projects were reporting green.
 */
export async function newScaledContext(browser: Browser): Promise<BrowserContext> {
	const context = await browser.newContext();
	await applyFontScale(context, projectFontScale());
	return context;
}

export { expect } from '@playwright/test';
