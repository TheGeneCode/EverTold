import { expect, test } from '@playwright/test';
import { warmShell } from './journaler';
import { uniqueName } from './steward';
import { aFamily, publishEntry, reloadUntil } from './viewer';
import { strings } from '../src/lib/strings';

/**
 * The offline half of the search promise: a Journaler on a train can still find their own
 * story, and the chip says so honestly (§13) rather than pretending the server answered.
 *
 * Chromium only, for the same reason `offline.spec.ts` is: `context.setOffline` plus
 * service-worker registration is not reliable in WebKit under Playwright.
 */
test.skip(
	({ browserName }) => browserName !== 'chromium',
	'context.setOffline + service workers need Chromium'
);

test('a journaler finds their own story with no network', async ({ browser, page }) => {
	test.slow();

	const family = await aFamily(browser, page, 'FOff');
	try {
		const app = family.journaler.page;
		const term = uniqueName('carousel');
		const title = `The carousel painter — ${uniqueName('story')}`;
		await publishEntry(app, title, `A ${term} stood by the pier all summer.`);

		await warmShell(app, '/journal');
		// The mirror must hold the entry before the network goes away — a UI signal, not a timeout.
		await reloadUntil(app, '/journal', (target) => target.getByText(title));

		await app.context().setOffline(true);

		await app.goto('/find');
		await app.getByTestId('search-input').fill(term);
		await app.getByTestId('search-submit').click();

		await expect(app.getByTestId('search-hit')).toHaveCount(1);
		// The honesty requirement: a device result must say so, not look identical to a server one.
		await expect(app.getByTestId('search-source')).toHaveText(strings.search.sourceDevice);

		// Back online, the same search must still find it — and prove the fallback is a fallback,
		// not the only path, by the chip disappearing.
		await app.context().setOffline(false);
		await app.goto('/find');
		await app.getByTestId('search-input').fill(term);
		await app.getByTestId('search-submit').click();

		await expect(app.getByTestId('search-hit')).toHaveCount(1);
		await expect(app.getByTestId('search-source')).toHaveCount(0);
	} finally {
		await family.dispose();
	}
});
