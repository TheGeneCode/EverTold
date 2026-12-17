import { describe, expect, it, vi } from 'vitest';
import { request } from '#lib/api/client.ts';
import { syncPull } from '#lib/sync/api.ts';

vi.mock('#lib/api/client.ts', () => ({ request: vi.fn().mockResolvedValue({}) }));

describe('syncPull', () => {
	it('opts in to resync and echoes the last marker', async () => {
		await syncPull(7);
		expect(request).toHaveBeenLastCalledWith('/sync/pull', {
			method: 'POST',
			body: { cursor: 7, limit: 200, resync_ok: true, resync_seen: 0 }
		});
		await syncPull(7, 5);
		expect(vi.mocked(request).mock.lastCall?.[1]).toMatchObject({
			body: { resync_seen: 5 }
		});
	});
});
