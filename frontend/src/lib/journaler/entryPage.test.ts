import { beforeEach, describe, expect, it, vi } from 'vitest';
import { loadEntryForPage } from '#lib/journaler/entryPage.ts';
import { getEntry } from '#lib/sync/entries.ts';
import { toMirrorEntry } from '#lib/sync/db.ts';
import { makeEntry } from '#lib/sync/test-helpers.ts';

vi.mock('#lib/sync/entries.ts', () => ({ getEntry: vi.fn() }));

describe('loadEntryForPage', () => {
	beforeEach(() => {
		vi.mocked(getEntry).mockReset();
	});

	it('returns the entry on a mirror hit', async () => {
		const entry = toMirrorEntry(makeEntry());
		vi.mocked(getEntry).mockResolvedValue(entry);
		await expect(loadEntryForPage(entry.id)).resolves.toEqual(entry);
		expect(getEntry).toHaveBeenCalledWith(entry.id);
	});

	it('returns null on a miss', async () => {
		vi.mocked(getEntry).mockResolvedValue(undefined);
		await expect(loadEntryForPage('gone')).resolves.toBeNull();
	});

	it.each([undefined, ''])('returns null for id %j without a lookup', async (id) => {
		await expect(loadEntryForPage(id)).resolves.toBeNull();
		expect(getEntry).not.toHaveBeenCalled();
	});

	it('resolves null when the read fails', async () => {
		vi.mocked(getEntry).mockRejectedValue(new Error('db closed'));
		await expect(loadEntryForPage('e1')).resolves.toBeNull();
	});
});
