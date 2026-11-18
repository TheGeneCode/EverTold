import type { FullConfig } from '@playwright/test';
import { describe, expect, it, vi } from 'vitest';

/**
 * Three fake instances, independent of the real `INSTANCES` table (whose length depends on
 * `E2E_WORKERS`/`CI`) — the Promise.all-propagation test below needs a fixed, deterministic
 * instance count regardless of which environment runs it.
 */
const instances = [
	{ index: 0, port: 9001, origin: 'http://127.0.0.1:9001', dataDir: '/tmp/i0' },
	{ index: 1, port: 9002, origin: 'http://127.0.0.1:9002', dataDir: '/tmp/i1' },
	{ index: 2, port: 9003, origin: 'http://127.0.0.1:9003', dataDir: '/tmp/i2' }
];

vi.mock('./instances', () => ({ INSTANCES: instances, E2E_SETUP_CODE: 'E2E-SETUP-CODE' }));

const { default: globalSetup } = await import('./global-setup');

function configWith(workers: number): FullConfig {
	return { workers } as FullConfig;
}

describe('globalSetup', () => {
	it('refuses to run when the workers count disagrees with the instance table, before touching the network', async () => {
		const fetchSpy = vi.fn();
		vi.stubGlobal('fetch', fetchSpy);

		await expect(globalSetup(configWith(instances.length + 1))).rejects.toThrow(/E2E_WORKERS/);
		expect(fetchSpy).not.toHaveBeenCalled();

		vi.unstubAllGlobals();
	});

	it('treats a 409 on every instance as success (warm data dir)', async () => {
		vi.stubGlobal(
			'fetch',
			vi.fn(async () => new Response('already bootstrapped', { status: 409 }))
		);

		await expect(globalSetup(configWith(instances.length))).resolves.toBeUndefined();

		vi.unstubAllGlobals();
	});

	it("surfaces one instance's bootstrap failure instead of Promise.all swallowing it", async () => {
		vi.stubGlobal(
			'fetch',
			vi.fn(async (url: string) =>
				url.startsWith(instances[1].origin)
					? new Response('db locked', { status: 500 })
					: new Response('{}', { status: 200 })
			)
		);

		await expect(globalSetup(configWith(instances.length))).rejects.toThrow(
			new RegExp(`${instances[1].origin.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}.*500`)
		);

		vi.unstubAllGlobals();
	});
});
