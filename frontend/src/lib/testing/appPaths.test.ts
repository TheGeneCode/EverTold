import { describe, expect, it } from 'vitest';
import { appPaths, fakeResolve } from '#lib/testing/appPaths.ts';

describe('fakeResolve', () => {
	it('strips a route group', () => {
		expect(fakeResolve('/(journaler)/find')).toBe('/find');
	});

	it('fills a param inside a group', () => {
		expect(fakeResolve('/(viewer)/read/[id]', { id: 'e1' })).toBe('/read/e1');
	});

	it('keeps search and hash', () => {
		expect(fakeResolve('/(journaler)/write?prompt=p1')).toBe('/write?prompt=p1');
		expect(fakeResolve('/(journaler)/journal#top')).toBe('/journal#top');
	});

	it('leaves the root as the root', () => {
		expect(fakeResolve('/')).toBe('/');
	});

	it('leaves an ungrouped admin route unchanged', () => {
		expect(fakeResolve('/admin/people/[id]', { id: 'x' })).toBe('/admin/people/x');
	});

	it('throws on a missing param', () => {
		expect(() => fakeResolve('/(viewer)/read/[id]')).toThrow(/no "id"/);
	});

	it('fills every param in a multi-param route', () => {
		expect(fakeResolve('/(viewer)/[a]/x/[b]', { a: '1', b: '2' })).toBe('/1/x/2');
	});

	it('does not split on a ? inside a param value', () => {
		expect(fakeResolve('/(viewer)/read/[id]', { id: 'a?b' })).toBe('/read/a?b');
	});
});

describe('appPaths', () => {
	it('exposes fakeResolve as the module `resolve`', () => {
		expect(appPaths().resolve).toBe(fakeResolve);
	});
});
