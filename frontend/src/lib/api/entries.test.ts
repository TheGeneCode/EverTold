import { beforeEach, describe, expect, it, vi } from 'vitest';

// Mock the HTTP wrapper so the tests assert the exact path and body each helper builds,
// without a network. `vi.hoisted` makes the spy available to the hoisted `vi.mock` factory.
const { requestMock } = vi.hoisted(() => ({ requestMock: vi.fn() }));
vi.mock('#lib/api/client.ts', () => ({ request: requestMock }));

import { listEntries, setVisibility } from '#lib/api/entries.ts';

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

	it('sends limit and offset when given', () => {
		listEntries('j1', { limit: 25, offset: 50 });
		expect(requestMock).toHaveBeenCalledWith('/journals/j1/entries?limit=25&offset=50');
	});

	it('omits paging params when not given', () => {
		listEntries('j1');
		expect(requestMock).toHaveBeenCalledWith('/journals/j1/entries');
	});

	it('sends offset alone', () => {
		listEntries('j1', { offset: 15 });
		expect(requestMock).toHaveBeenCalledWith('/journals/j1/entries?offset=15');
	});

	it('sends limit alone', () => {
		listEntries('j1', { limit: 5 });
		expect(requestMock).toHaveBeenCalledWith('/journals/j1/entries?limit=5');
	});

	it('sends limit=0 through unchanged (falsy-but-explicit boundary)', () => {
		listEntries('j1', { limit: 0 });
		expect(requestMock).toHaveBeenCalledWith('/journals/j1/entries?limit=0');
	});

	it('sends offset=0 through unchanged (falsy-but-explicit boundary)', () => {
		listEntries('j1', { offset: 0 });
		expect(requestMock).toHaveBeenCalledWith('/journals/j1/entries?offset=0');
	});

	it('combines status, order, limit, and offset all at once, in declaration order', () => {
		listEntries('j1', { status: 'trashed', order: 'occurred', limit: 10, offset: 20 });
		expect(requestMock).toHaveBeenCalledWith(
			'/journals/j1/entries?status=trashed&order=occurred&limit=10&offset=20'
		);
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
