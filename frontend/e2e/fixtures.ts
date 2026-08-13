import AxeBuilder from '@axe-core/playwright';
import { test as base, type Page } from '@playwright/test';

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
		if (fontScale !== 1) {
			await page.addInitScript((scale) => {
				document.documentElement.style.fontSize = `${scale * 100}%`;
			}, fontScale);
		}
		await use(page);
	}
});

export { expect } from '@playwright/test';
