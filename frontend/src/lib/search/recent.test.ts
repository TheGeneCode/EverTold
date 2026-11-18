import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { clearRecent, MAX_RECENT, readRecent, rememberSearch } from '#lib/search/recent.ts';

/**
 * The unit suite runs in the `node` environment, which has no `localStorage` — the same shape
 * `prefs.test.ts` works against. Each test installs exactly the storage it needs, including
 * the hostile ones an elder's locked-down browser produces.
 */
function fakeStorage(initial: Record<string, string> = {}): Storage {
	const items = new Map(Object.entries(initial));
	return {
		getItem: (key: string) => items.get(key) ?? null,
		setItem: (key: string, value: string) => void items.set(key, value),
		removeItem: (key: string) => void items.delete(key),
		clear: () => items.clear(),
		key: (index: number) => [...items.keys()][index] ?? null,
		get length() {
			return items.size;
		}
	} as Storage;
}

beforeEach(() => {
	vi.stubGlobal('localStorage', fakeStorage());
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('readRecent', () => {
	it('returns nothing on a device that has never searched', () => {
		expect(readRecent()).toEqual([]);
	});

	it('survives a corrupt stored value', () => {
		vi.stubGlobal('localStorage', fakeStorage({ 'evertold:recent-searches': 'not json' }));
		expect(readRecent()).toEqual([]);
	});

	it('survives a stored value that is JSON but not a list', () => {
		vi.stubGlobal('localStorage', fakeStorage({ 'evertold:recent-searches': '{"a":1}' }));
		expect(readRecent()).toEqual([]);
	});

	it('drops non-string members rather than handing them to a renderer', () => {
		vi.stubGlobal('localStorage', fakeStorage({ 'evertold:recent-searches': '["ruth",7,null]' }));
		expect(readRecent()).toEqual(['ruth']);
	});

	it('returns [] when there is no storage at all, as in SSR', () => {
		vi.stubGlobal('localStorage', undefined);
		expect(readRecent()).toEqual([]);
	});

	it('survives a storage whose getItem throws', () => {
		vi.stubGlobal('localStorage', {
			getItem: () => {
				throw new Error('site data blocked');
			}
		});
		expect(readRecent()).toEqual([]);
	});

	it('truncates a stored list that is already longer than MAX_RECENT', () => {
		// A cap change or a hand-edited value could leave more than five entries on disk;
		// `readRecent` must still enforce the cap on the way out, not just `rememberSearch` on
		// the way in.
		const long = ['one', 'two', 'three', 'four', 'five', 'six', 'seven'];
		vi.stubGlobal(
			'localStorage',
			fakeStorage({ 'evertold:recent-searches': JSON.stringify(long) })
		);
		expect(readRecent()).toEqual(['one', 'two', 'three', 'four', 'five']);
	});
});

describe('rememberSearch', () => {
	it('puts the newest search first', () => {
		rememberSearch('ruth');
		rememberSearch('wedding');
		expect(readRecent()).toEqual(['wedding', 'ruth']);
	});

	it('de-duplicates case-insensitively, keeping what was typed last', () => {
		rememberSearch('Ruth');
		rememberSearch('ruth');
		expect(readRecent()).toEqual(['ruth']);
	});

	it('moves a repeated search back to the front', () => {
		rememberSearch('ruth');
		rememberSearch('wedding');
		rememberSearch('ruth');
		expect(readRecent()).toEqual(['ruth', 'wedding']);
	});

	it('caps at five, dropping the oldest', () => {
		for (const query of ['one', 'two', 'three', 'four', 'five', 'six']) rememberSearch(query);
		expect(readRecent()).toEqual(['six', 'five', 'four', 'three', 'two']);
		expect(readRecent()).toHaveLength(MAX_RECENT);
	});

	it.each(['   ', '', '\n\t'])('ignores the blank query %p', (query) => {
		rememberSearch('ruth');
		rememberSearch(query);
		expect(readRecent()).toEqual(['ruth']);
	});

	it('stores the trimmed query', () => {
		rememberSearch('  ruth  ');
		expect(readRecent()).toEqual(['ruth']);
	});

	it('survives a storage whose setItem throws', () => {
		vi.stubGlobal('localStorage', {
			getItem: () => null,
			setItem: () => {
				throw new Error('quota exceeded / private mode');
			}
		});
		expect(() => rememberSearch('ruth')).not.toThrow();
	});

	it('does not throw when there is no storage at all, as in SSR', () => {
		vi.stubGlobal('localStorage', undefined);
		expect(() => rememberSearch('ruth')).not.toThrow();
	});
});

describe('clearRecent', () => {
	it('forgets everything', () => {
		rememberSearch('ruth');
		clearRecent();
		expect(readRecent()).toEqual([]);
	});

	it('survives a storage whose removeItem throws', () => {
		vi.stubGlobal('localStorage', {
			getItem: () => null,
			removeItem: () => {
				throw new Error('site data blocked');
			}
		});
		expect(() => clearRecent()).not.toThrow();
	});

	it('does not throw when there is no storage at all, as in SSR', () => {
		vi.stubGlobal('localStorage', undefined);
		expect(() => clearRecent()).not.toThrow();
	});
});
