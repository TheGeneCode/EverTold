import { beforeEach, describe, expect, it, vi } from 'vitest';

// Mock the HTTP wrapper so the tests assert the exact path and body each helper builds,
// without a network. `vi.hoisted` makes the spy available to the hoisted `vi.mock` factory.
const { requestMock } = vi.hoisted(() => ({ requestMock: vi.fn() }));
vi.mock('$lib/api/client', () => ({ request: requestMock }));

import { listEntries, setVisibility } from '$lib/api/entries';

beforeEach(() => {
	requestMock.mockReset();
	requestMock.mockResolvedValue(undefined);
});

describe('listEntries query building', () => {
	it('builds the written-order query', () => {
		listEntries('j1', { order: 'written' });
		expect(requestMock).toHaveBeenCalledWith('/journals/j1/entries?order=written');
	});

	it('omits the query entirely when no options are given', () => {
		listEntries('j1');
		expect(requestMock).toHaveBeenCalledWith('/journals/j1/entries');
	});
});

describe('setVisibility', () => {
	it('always sends both target arrays, even when none are passed', () => {
		setVisibility('e1', 'private');
		expect(requestMock).toHaveBeenCalledWith('/entries/e1/visibility', {
			method: 'PUT',
			body: { visibility: 'private', audience_ids: [], person_ids: [] }
		});
	});
});
