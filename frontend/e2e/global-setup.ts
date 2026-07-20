import { STEWARD_NAME, STEWARD_PASSWORD } from './steward';

/**
 * Bootstrap the Steward exactly once, before any spec runs.
 *
 * `fullyParallel` runs specs from different files concurrently against one uvicorn server
 * and one SQLite file, and bootstrap can only ever succeed once — so letting the specs race
 * for it meant one won and the rest sat on /setup holding a 409. `test.describe.configure({
 * mode: 'serial' })` cannot fix that: it orders tests *within* a file, not across files.
 *
 * Doing it here instead makes the starting state deterministic — by the time any spec runs,
 * the instance is set up and every spec simply signs in. Playwright starts `webServer`
 * before global setup, so the API is already listening.
 *
 * A 409 is success too: it means the data directory was warm. To exercise the *setup screen*
 * itself, delete `frontend/test-results/e2e-data` and run the dedicated spec in
 * `e2e/setup.spec.ts`, which owns that flow.
 */
export default async function globalSetup(): Promise<void> {
	const baseURL = 'http://127.0.0.1:8173';

	const response = await fetch(`${baseURL}/api/auth/bootstrap`, {
		method: 'POST',
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify({ display_name: STEWARD_NAME, password: STEWARD_PASSWORD })
	});

	if (!response.ok && response.status !== 409) {
		throw new Error(
			`e2e bootstrap failed: ${response.status} ${await response.text()}. ` +
				'Every spec signs in as this Steward, so nothing downstream can pass.'
		);
	}
}
