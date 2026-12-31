import type { Page } from '@playwright/test';
import { strings } from '../src/lib/strings';
import { expect, test } from './fixtures';

// Every request must be visible to `page.route`, so no service worker may answer one first.
test.use({ serviceWorkers: 'block' });

const styleOf = (page: Page, testId: string, pseudo?: string) =>
	page.getByTestId(testId).evaluate((el, p) => {
		const s = getComputedStyle(el, p);
		return {
			shadow: s.boxShadow,
			cursor: s.cursor,
			opacity: s.opacity,
			animation: s.animationName,
			content: s.content
		};
	}, pseudo);

/** Keep `url` unanswered until the returned function is called, then run `answer`. */
async function hold(
	page: Page,
	url: string,
	answer: (route: Parameters<Parameters<Page['route']>[1]>[0]) => Promise<void>
): Promise<() => void> {
	let release!: () => void;
	const held = new Promise<void>((resolve) => (release = resolve));
	await page.route(url, async (route) => {
		await held;
		await answer(route);
	});
	return release;
}

async function submitHeldLogin(page: Page): Promise<() => void> {
	const release = await hold(page, '**/api/auth/login', (route) =>
		route.fulfill({ status: 401, contentType: 'application/json', body: '{"detail":"no"}' })
	);
	await page.goto('/login');
	await page.getByTestId('login-name').fill('someone');
	await page.getByTestId('login-password').fill('not-the-password');
	await page.getByTestId('login-submit').click();
	await expect(page.getByTestId('login-submit')).toHaveText(strings.login.working);
	return release;
}

test('a button shows a pointer and a tint under the mouse', async ({ page, isMobile }) => {
	test.skip(isMobile, 'a phone has no hover');
	await page.goto('/login');
	const before = await styleOf(page, 'login-submit');
	expect(before.cursor).toBe('pointer');
	expect(before.shadow).toBe('none');

	await page.getByTestId('login-submit').hover();
	expect((await styleOf(page, 'login-submit')).shadow).not.toBe('none');
});

test('pressing a button looks different from hovering it', async ({ page, isMobile }) => {
	test.skip(isMobile, 'a phone has no hover');
	let logins = 0;
	page.on('request', (request) => {
		if (request.url().includes('/api/auth/login')) logins += 1;
	});
	await page.goto('/login');
	await page.getByTestId('login-submit').hover();
	const hovered = (await styleOf(page, 'login-submit')).shadow;

	await page.mouse.down();
	const pressed = (await styleOf(page, 'login-submit')).shadow;
	// Released off the button, so this is never a click.
	await page.mouse.move(0, 0);
	await page.mouse.up();

	expect(pressed).not.toBe(hovered);
	expect(logins).toBe(0);
});

test('a working button says so and spins', async ({ page }) => {
	const release = await submitHeldLogin(page);
	const submit = page.getByTestId('login-submit');
	await expect(submit).toHaveAttribute('data-busy', '');
	expect((await styleOf(page, 'login-submit')).opacity).toBe('1');
	expect((await styleOf(page, 'login-submit', '::before')).animation).toContain('busy-spin');

	release();
	await expect(page.getByTestId('auth-error')).toBeVisible();
	await expect(submit).not.toHaveAttribute('data-busy');
});

test('with reduced motion a working button changes its words only', async ({ page }) => {
	await page.emulateMedia({ reducedMotion: 'reduce' });
	const release = await submitHeldLogin(page);
	expect((await styleOf(page, 'login-submit', '::before')).content).toBe('none');
	release();
});

test('a slow start says it is loading', async ({ page }) => {
	const release = await hold(page, '**/api/auth/status', (route) => route.continue());
	await page.goto('/login');
	await expect(page.getByTestId('boot-loading')).toBeVisible();

	release();
	await expect(page.getByTestId('login-submit')).toBeVisible();
	await expect(page.getByTestId('boot-loading')).toHaveCount(0);
});
