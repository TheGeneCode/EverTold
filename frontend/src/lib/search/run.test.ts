import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '#lib/api/client.ts';
import { searchEntries } from '#lib/api/search.ts';
import { searchThisDevice } from '#lib/search/local.ts';
import { MAX_QUERY_LEN, runSearch } from '#lib/search/run.ts';
import { EMPTY_RESULT, type SearchResult } from '#lib/search/types.ts';

// Both halves are stubbed: this suite is about which one is called and when, and the real
// `local` module reaches for Dexie.
vi.mock('#lib/api/search.ts', () => ({ searchEntries: vi.fn() }));
vi.mock('#lib/search/local.ts', () => ({ searchThisDevice: vi.fn() }));

const serverResult: SearchResult = {
	query: 'ruth',
	source: 'server',
	groups: [
		{
			journal_id: 'mary-journal',
			journal_title: "Mary's journal",
			journaler_display_name: 'Mary',
			hits: []
		}
	],
	truncated: false
};

const deviceResult: SearchResult = {
	query: 'ruth',
	source: 'device',
	groups: [],
	truncated: false
};

beforeEach(() => {
	vi.mocked(searchEntries).mockReset();
	vi.mocked(searchThisDevice).mockReset();
	vi.mocked(searchThisDevice).mockResolvedValue(deviceResult);
});

describe('runSearch', () => {
	it('returns server results untouched when online', async () => {
		vi.mocked(searchEntries).mockResolvedValue(serverResult);
		await expect(runSearch('ruth')).resolves.toBe(serverResult);
		expect(searchThisDevice).not.toHaveBeenCalled();
	});

	it('falls back to this device when offline', async () => {
		vi.mocked(searchEntries).mockRejectedValue(new ApiError(0, 'You are offline'));
		await expect(runSearch('ruth')).resolves.toBe(deviceResult);
		expect(searchThisDevice).toHaveBeenCalledTimes(1);
		expect(searchThisDevice).toHaveBeenCalledWith('ruth');
	});

	it.each([500, 503, 404, 403])('falls back on a %i', async (status) => {
		vi.mocked(searchEntries).mockRejectedValue(new ApiError(status, 'Something went wrong'));
		await expect(runSearch('ruth')).resolves.toBe(deviceResult);
	});

	it('falls back when the failure is not an ApiError at all', async () => {
		vi.mocked(searchEntries).mockRejectedValue(new TypeError('fetch exploded'));
		await expect(runSearch('ruth')).resolves.toBe(deviceResult);
	});

	it('rethrows a 401 rather than showing results it cannot vouch for', async () => {
		const unauthorised = new ApiError(401, 'Please sign in again');
		vi.mocked(searchEntries).mockRejectedValue(unauthorised);
		await expect(runSearch('ruth')).rejects.toBe(unauthorised);
		expect(searchThisDevice).not.toHaveBeenCalled();
	});

	it.each(['  ', '', '!!!'])('short-circuits %p without calling either path', async (query) => {
		await expect(runSearch(query)).resolves.toBe(EMPTY_RESULT);
		expect(searchEntries).not.toHaveBeenCalled();
		expect(searchThisDevice).not.toHaveBeenCalled();
	});

	it('clamps an oversized query rather than letting it become a 422', async () => {
		vi.mocked(searchEntries).mockResolvedValue(serverResult);
		await runSearch('r'.repeat(MAX_QUERY_LEN + 50));
		expect(vi.mocked(searchEntries).mock.calls[0][0]).toHaveLength(MAX_QUERY_LEN);
	});

	it('clamps by code point, never cutting an emoji in half', async () => {
		vi.mocked(searchEntries).mockResolvedValue(serverResult);
		// An emoji straddling the boundary: a UTF-16 `slice` would leave an unpaired surrogate,
		// which `encodeURIComponent` refuses outright. Counting code points is also how the
		// server counts its `max_length`, so this is the clamp that agrees with the 422 it avoids.
		await runSearch('a'.repeat(MAX_QUERY_LEN - 1) + '🎂🎉');
		const sent = vi.mocked(searchEntries).mock.calls[0][0];
		expect([...sent]).toHaveLength(MAX_QUERY_LEN);
		expect(sent.endsWith('🎂')).toBe(true);
		expect(() => encodeURIComponent(sent)).not.toThrow();
	});

	it('strips markup before clamping, so a tag straddling the boundary is never severed', async () => {
		vi.mocked(searchEntries).mockResolvedValue(serverResult);
		// Clamped raw first, this would cut "<b>wedding</b>" down to a dangling "<b" — no closing
		// ">", so `without_markup` could not recognise it as a tag, and "b" would survive into a
		// spurious mandatory token. Search "boundary" isolates the case: the padding is chosen so
		// only the tag straddles character 200, not any real word.
		await runSearch('a'.repeat(198) + '<b>wedding</b>');
		const sent = vi.mocked(searchEntries).mock.calls[0][0];
		expect(sent).not.toContain('<');
		expect(sent).not.toContain('>');
		expect([...sent]).toHaveLength(MAX_QUERY_LEN);
	});
});
