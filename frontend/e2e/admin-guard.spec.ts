import { expect, test } from '@playwright/test';
import { signInAsNewJournaler } from './journaler';
import { aFamily } from './viewer';

// BACKLOG.md #3: nothing under routes/admin/ guards against a signed-in non-Steward. A stale
// bookmark, browser back/forward, or a mistyped/pasted URL lands a Journaler or Viewer on the
// Steward's admin shell — steward-only nav links and a "Sign out" button that sends them to
// /login, the one screen an elder must never see (UX-PRINCIPLES §15).
test('a signed-in Journaler who navigates to /admin is redirected away, not shown the Steward shell', async ({
	browser,
	page
}) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Guard');
	try {
		await journaler.page.goto('/admin');

		await expect(journaler.page).toHaveURL(/\/home$/);
		await expect(journaler.page.getByTestId('admin-sign-out')).not.toBeVisible();
	} finally {
		await journaler.dispose();
	}
});

// A Viewer is a different equivalence class from a Journaler: `landingRouteFor` sends them
// somewhere else (`/feed`, from `has_grants` rather than `has_own_journal`), so the guard's
// redirect-destination branch was otherwise only ever exercised by a Journaler.
test('a signed-in Viewer who navigates to /admin is redirected away, not shown the Steward shell', async ({
	browser,
	page
}) => {
	const family = await aFamily(browser, page, 'GuardV');
	try {
		await family.viewer.page.goto('/admin');

		await expect(family.viewer.page).toHaveURL(/\/feed$/);
		await expect(family.viewer.page.getByTestId('admin-sign-out')).not.toBeVisible();
	} finally {
		await family.dispose();
	}
});

// The bug this guard fixes was reachable four ways, and `page.goto` above only reproduces one
// of them: a full navigation. A same-session client-side navigation — the SvelteKit router
// mounting `/admin`'s layout without a full page load, exactly what a pasted or bookmarked
// in-app link produces — never went through a full load at all, so it is exercised here by
// clicking a real same-origin anchor injected into the already-booted app rather than by
// `page.goto`.
test('a signed-in Journaler who client-side-navigates to /admin is redirected away, not shown the Steward shell', async ({
	browser,
	page
}) => {
	const journaler = await signInAsNewJournaler(browser, page, 'GuardNav');
	try {
		// `link.click()` inside the page, not a Playwright locator click: the fixed bottom tab
		// bar (§4's rule that it never shrinks or scrolls away) covers wherever a plain
		// `appendChild`ed element lands, so a real pointer click here just fights that bar
		// forever. Firing the click in-page reaches the same document-level listener SvelteKit's
		// router installs and is otherwise exactly what a pointer click would do.
		await journaler.page.evaluate(() => {
			const link = document.createElement('a');
			link.href = '/admin';
			link.textContent = 'admin';
			link.setAttribute('data-testid', 'inject-admin-link');
			document.body.appendChild(link);
			link.click();
		});

		await expect(journaler.page).toHaveURL(/\/home$/);
		await expect(journaler.page.getByTestId('admin-sign-out')).not.toBeVisible();
	} finally {
		await journaler.dispose();
	}
});
