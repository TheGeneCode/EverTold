import type { Browser, Page } from '@playwright/test';
import { expect, newScaledContext } from './fixtures';
import { ELDER_SCREENS, type Screen } from './screens';
import { aFamily } from './viewer';

/**
 * One signed-in page per persona `ELDER_SCREENS` names, plus the walk over those screens.
 *
 * Extracted from `ux-rules.spec.ts` when `a11y.spec.ts` needed the same three-persona walk for
 * the landmark, focus-ring and reduced-motion guards: two copies of "build a family, then visit
 * every elder screen in order" would drift the moment a screen gained a settling condition, and
 * the two files would then be auditing different subsets of the same list while both claiming
 * to audit all of it.
 */
export interface ElderPages {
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
export async function buildElderPages(
	browser: Browser,
	page: Page,
	prefix: string
): Promise<ElderPages> {
	const family = await aFamily(browser, page, prefix);
	const publicContext = await newScaledContext(browser);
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
export async function walkElderScreens(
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
