import { afterEach, describe, expect, it, vi } from 'vitest';
import { requestPersistence } from './storage';

/**
 * `navigator` does not exist in the node test environment, so each case installs exactly the
 * shape it is describing and the afterEach puts the global back the way it found it.
 */
function withStorage(storage: unknown): void {
	vi.stubGlobal('navigator', storage === undefined ? {} : { storage });
}

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('requestPersistence', () => {
	it('requests persistence when it has not been granted yet', async () => {
		const persist = vi.fn().mockResolvedValue(true);
		withStorage({ persisted: vi.fn().mockResolvedValue(false), persist });

		await expect(requestPersistence()).resolves.toBe(true);
		expect(persist).toHaveBeenCalledOnce();
	});

	it('does not re-request when the browser has already persisted', async () => {
		const persist = vi.fn().mockResolvedValue(true);
		withStorage({ persisted: vi.fn().mockResolvedValue(true), persist });

		await expect(requestPersistence()).resolves.toBe(true);
		expect(persist).not.toHaveBeenCalled();
	});

	it('reports the browser refusing without treating it as an error', async () => {
		withStorage({
			persisted: vi.fn().mockResolvedValue(false),
			persist: vi.fn().mockResolvedValue(false)
		});

		await expect(requestPersistence()).resolves.toBe(false);
	});

	it('returns false when the Storage API is absent', async () => {
		withStorage(undefined);

		await expect(requestPersistence()).resolves.toBe(false);
	});

	it('returns false when storage exists but persist does not', async () => {
		withStorage({ persisted: vi.fn().mockResolvedValue(false) });

		await expect(requestPersistence()).resolves.toBe(false);
	});

	it('returns false when persist rejects, rather than breaking boot', async () => {
		withStorage({
			persisted: vi.fn().mockResolvedValue(false),
			persist: vi.fn().mockRejectedValue(new Error('denied'))
		});

		await expect(requestPersistence()).resolves.toBe(false);
	});

	it('returns false when persisted() itself rejects', async () => {
		withStorage({
			persisted: vi.fn().mockRejectedValue(new Error('denied')),
			persist: vi.fn().mockResolvedValue(true)
		});

		await expect(requestPersistence()).resolves.toBe(false);
	});

	it('returns false when there is no navigator at all', async () => {
		vi.stubGlobal('navigator', undefined);

		await expect(requestPersistence()).resolves.toBe(false);
	});
});
