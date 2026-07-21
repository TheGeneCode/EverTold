import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
	clearDraft,
	draftKey,
	readDraft,
	writeDraft,
	type CachedDraft
} from '$lib/journaler/draftCache';

/**
 * The unit suite runs in the `node` environment, so there is no real `localStorage`. Each test
 * stubs the exact storage shape it exercises — including the ones that throw, which is what a
 * locked-down or private-mode browser actually gives us.
 */
function fakeStorage(initial: Record<string, string> = {}) {
	const map = new Map(Object.entries(initial));
	return {
		getItem: (key: string) => map.get(key) ?? null,
		setItem: (key: string, value: string) => void map.set(key, value),
		removeItem: (key: string) => void map.delete(key),
		size: () => map.size
	};
}

let storage: ReturnType<typeof fakeStorage>;

beforeEach(() => {
	storage = fakeStorage();
	vi.stubGlobal('localStorage', storage);
});

afterEach(() => {
	vi.unstubAllGlobals();
});

const draft: CachedDraft = {
	entryId: 'entry-1',
	title: 'The summer we moved',
	body: 'It rained the whole way there.',
	savedAt: 1_700_000_000_000
};

describe('draftKey', () => {
	it('namespaces an existing entry by id', () => {
		expect(draftKey('entry-1')).toBe('evertold.draft.entry-1');
	});

	it('gives an unsaved entry its own slot', () => {
		expect(draftKey(null)).toBe('evertold.draft.new');
	});

	// `entryId ?? 'new'` only substitutes on null/undefined, not on falsy-but-present strings, so
	// an empty-string id (should never happen upstream, but nothing stops it type-wise) lands in
	// its own bare slot rather than colliding with `null`'s.
	it('treats an empty-string id as distinct from null rather than falling back to it', () => {
		expect(draftKey('')).toBe('evertold.draft.');
		expect(draftKey('')).not.toBe(draftKey(null));
	});
});

describe('readDraft', () => {
	it('returns null for a missing key', () => {
		expect(readDraft(draftKey('nope'))).toBeNull();
	});

	it('returns null for malformed JSON rather than throwing', () => {
		storage.setItem(draftKey('entry-1'), '{not json');
		expect(() => readDraft(draftKey('entry-1'))).not.toThrow();
		expect(readDraft(draftKey('entry-1'))).toBeNull();
	});

	it('returns null for JSON of the wrong shape', () => {
		// A different build (or a different tab) could have written this. Trusting it would put
		// `undefined` into the editor's body.
		storage.setItem(draftKey('entry-1'), JSON.stringify({ body: 42 }));
		expect(readDraft(draftKey('entry-1'))).toBeNull();
	});

	it('returns null when body is absent entirely', () => {
		storage.setItem(
			draftKey('entry-1'),
			JSON.stringify({ entryId: 'entry-1', title: null, savedAt: 1 })
		);
		expect(readDraft(draftKey('entry-1'))).toBeNull();
	});

	it('returns null when savedAt is a string instead of a number', () => {
		storage.setItem(
			draftKey('entry-1'),
			JSON.stringify({ entryId: 'entry-1', title: null, body: 'x', savedAt: '1700000000000' })
		);
		expect(readDraft(draftKey('entry-1'))).toBeNull();
	});

	it('returns null when entryId is the wrong type', () => {
		storage.setItem(
			draftKey('entry-1'),
			JSON.stringify({ entryId: 42, title: null, body: 'x', savedAt: 1 })
		);
		expect(readDraft(draftKey('entry-1'))).toBeNull();
	});

	it('returns null for JSON that parses to an array', () => {
		storage.setItem(draftKey('entry-1'), JSON.stringify(['not', 'a', 'draft']));
		expect(readDraft(draftKey('entry-1'))).toBeNull();
	});

	it('returns null for JSON that parses to a bare primitive', () => {
		storage.setItem(draftKey('entry-1'), JSON.stringify('just a string'));
		expect(readDraft(draftKey('entry-1'))).toBeNull();
	});

	it('returns null for the literal JSON value null', () => {
		storage.setItem(draftKey('entry-1'), JSON.stringify(null));
		expect(readDraft(draftKey('entry-1'))).toBeNull();
	});

	it('returns null when storage itself throws', () => {
		vi.stubGlobal('localStorage', {
			getItem: () => {
				throw new Error('site data blocked');
			},
			setItem: () => {},
			removeItem: () => {}
		});
		expect(readDraft(draftKey('entry-1'))).toBeNull();
	});
});

describe('writeDraft', () => {
	it('round-trips through readDraft', () => {
		const key = draftKey(draft.entryId);
		writeDraft(key, draft);
		expect(readDraft(key)).toEqual(draft);
	});

	it('round-trips a brand-new entry with a null id and no title', () => {
		const key = draftKey(null);
		const fresh: CachedDraft = { entryId: null, title: null, body: 'first words', savedAt: 1 };
		writeDraft(key, fresh);
		expect(readDraft(key)).toEqual(fresh);
	});

	it('survives a storage whose setItem throws', () => {
		vi.stubGlobal('localStorage', {
			getItem: () => null,
			setItem: () => {
				throw new Error('quota exceeded');
			},
			removeItem: () => {}
		});
		expect(() => writeDraft(draftKey(null), draft)).not.toThrow();
	});
});

describe('clearDraft', () => {
	it('removes a written draft', () => {
		const key = draftKey(draft.entryId);
		writeDraft(key, draft);
		clearDraft(key);
		expect(readDraft(key)).toBeNull();
	});

	it('is a no-op for a key that was never written', () => {
		expect(() => clearDraft(draftKey('never'))).not.toThrow();
	});

	it('survives a storage whose removeItem throws', () => {
		vi.stubGlobal('localStorage', {
			getItem: () => null,
			setItem: () => {},
			removeItem: () => {
				throw new Error('site data blocked');
			}
		});
		expect(() => clearDraft(draftKey('entry-1'))).not.toThrow();
	});
});
