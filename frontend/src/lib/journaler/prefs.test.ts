import { afterEach, describe, expect, it, vi } from 'vitest';
import {
	applyTextSize,
	readResumeNoticeSuppressed,
	readTextSize,
	suppressResumeNotice,
	writeTextSize
} from '#lib/journaler/prefs.ts';

/**
 * The unit suite runs in the `node` environment (see vite.config.ts): there is no DOM and no
 * `localStorage`. Each test stubs exactly the surface it exercises, so the guards in prefs.ts
 * are tested against the real "storage missing / storage throws" shapes an elder's locked-down
 * browser produces.
 */
afterEach(() => {
	vi.unstubAllGlobals();
});

function fakeElement(initial?: string): HTMLElement {
	const attrs = new Map<string, string>();
	if (initial !== undefined) attrs.set('data-text-size', initial);
	return {
		setAttribute: (name: string, value: string) => void attrs.set(name, value),
		removeAttribute: (name: string) => void attrs.delete(name),
		getAttribute: (name: string) => attrs.get(name) ?? null
	} as unknown as HTMLElement;
}

describe('readTextSize', () => {
	it('defaults to normal when nothing is stored', () => {
		vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {} });
		expect(readTextSize()).toBe('normal');
	});

	it('returns xl when xl is stored', () => {
		vi.stubGlobal('localStorage', { getItem: () => 'xl', setItem: () => {} });
		expect(readTextSize()).toBe('xl');
	});

	it('survives a storage whose getItem throws, returning the default', () => {
		vi.stubGlobal('localStorage', {
			getItem: () => {
				throw new Error('site data blocked');
			},
			setItem: () => {}
		});
		expect(readTextSize()).toBe('normal');
	});
});

describe('writeTextSize', () => {
	it('survives a storage whose setItem throws', () => {
		vi.stubGlobal('localStorage', {
			getItem: () => null,
			setItem: () => {
				throw new Error('quota exceeded / private mode');
			}
		});
		expect(() => writeTextSize('xl')).not.toThrow();
	});
});

describe('readResumeNoticeSuppressed', () => {
	it('defaults to false (show the banner) when nothing is stored', () => {
		vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {} });
		expect(readResumeNoticeSuppressed()).toBe(false);
	});

	it('returns true only when the stored value is exactly "off"', () => {
		vi.stubGlobal('localStorage', { getItem: () => 'off', setItem: () => {} });
		expect(readResumeNoticeSuppressed()).toBe(true);
	});

	it('treats any other stored value as not suppressed, same as readTextSize does for xl', () => {
		vi.stubGlobal('localStorage', { getItem: () => 'true', setItem: () => {} });
		expect(readResumeNoticeSuppressed()).toBe(false);
	});

	it('survives a storage whose getItem throws, defaulting to false — fail-safe is explaining, not hiding', () => {
		vi.stubGlobal('localStorage', {
			getItem: () => {
				throw new Error('site data blocked');
			},
			setItem: () => {}
		});
		expect(readResumeNoticeSuppressed()).toBe(false);
	});
});

describe('suppressResumeNotice', () => {
	it('stores the "off" sentinel under its own key', () => {
		const store = new Map<string, string>();
		vi.stubGlobal('localStorage', {
			getItem: (key: string) => store.get(key) ?? null,
			setItem: (key: string, value: string) => void store.set(key, value)
		});

		suppressResumeNotice();

		expect(store.get('evertold.resumeNoticeOff')).toBe('off');
		// Distinct key from the text-size preference — writing one must not disturb the other.
		expect(store.has('evertold.textSize')).toBe(false);
	});

	it('survives a storage whose setItem throws', () => {
		vi.stubGlobal('localStorage', {
			getItem: () => null,
			setItem: () => {
				throw new Error('quota exceeded / private mode');
			}
		});
		expect(() => suppressResumeNotice()).not.toThrow();
	});
});

describe('applyTextSize', () => {
	it('sets the attribute for xl', () => {
		const el = fakeElement();
		applyTextSize('xl', el);
		expect(el.getAttribute('data-text-size')).toBe('xl');
	});

	it('removes the attribute for normal rather than setting a value', () => {
		const el = fakeElement('xl');
		applyTextSize('normal', el);
		expect(el.getAttribute('data-text-size')).toBeNull();
	});
});
