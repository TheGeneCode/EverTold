import type { FullConfig } from '@playwright/test';
import { E2E_SETUP_CODE, INSTANCES, type Instance } from './instances';
import { STEWARD_NAME, STEWARD_PASSWORD } from './steward';

/**
 * Bootstrap a Steward on every instance, once, before any spec runs.
 *
 * Bootstrap can only ever succeed once per instance, and `fullyParallel` runs specs from
 * different files concurrently — so letting the specs race for it meant one won and the rest sat
 * on /setup holding a 409. `test.describe.configure({ mode: 'serial' })` cannot fix that: it
 * orders tests *within* a file, not across files.
 *
 * This stayed in global setup rather than becoming a per-worker fixture when each worker got its
 * own backend, and deliberately: bootstrap is an instance-lifecycle fact, not seeding, and doing
 * it here keeps the invariant every spec is written against — `signInAsSteward` just signs in,
 * because by the time any spec runs the Steward already exists. A per-worker fixture would have
 * to thread through `steward.ts`, `journaler.ts` and `viewer.ts`, all of which take a bare
 * `Page`, for no gain: with an instance each there is no longer a race to serialize. Playwright
 * starts every `webServer` before global setup, so all the ports below are already listening.
 *
 * A 409 is success too: it means that instance's data directory was warm. To exercise the *setup
 * screen* itself, delete `frontend/test-results/e2e-data-*` — or run `just drill-onboarding`,
 * whose config has no global setup at all because its first assertion IS the bootstrap.
 */
export default async function globalSetup(config: FullConfig): Promise<void> {
	if (config.workers !== INSTANCES.length) {
		throw new Error(
			`e2e bootstrap refused: ${config.workers} workers but ${INSTANCES.length} backends. ` +
				'Worker N talks to INSTANCES[N] (e2e/fixtures.ts), so any worker past the last ' +
				'instance would have no server to reach. `workers`, the `webServer` array and ' +
				'`use.instanceOrigins` are all built from e2e/instances.ts — override E2E_WORKERS ' +
				'rather than passing --workers.'
		);
	}

	await Promise.all(INSTANCES.map(bootstrap));
}

async function bootstrap(instance: Instance): Promise<void> {
	const response = await fetch(`${instance.origin}/api/auth/bootstrap`, {
		method: 'POST',
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify({
			setup_code: E2E_SETUP_CODE,
			display_name: STEWARD_NAME,
			password: STEWARD_PASSWORD
		})
	});

	if (!response.ok && response.status !== 409) {
		throw new Error(
			`e2e bootstrap failed on ${instance.origin} (worker ${instance.index}): ` +
				`${response.status} ${await response.text()}. Every spec on that worker signs in as ` +
				'this Steward, so nothing downstream can pass.'
		);
	}
}
