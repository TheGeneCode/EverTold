/**
 * A stand-in for SvelteKit's `resolve` (`$app/paths`) in unit specs that mock that module.
 *
 * Behaves like the real one for this app, which sets no `paths.base`: route groups such as
 * `(journaler)` are dropped, `[param]` segments are filled from `params`, and a `?search` or
 * `#hash` suffix is kept. So a spec asserts the URL a person would actually see (`/find`), not
 * the route id the component passed (`/(journaler)/find`). A missing param throws rather than
 * rendering `undefined` into an href.
 *
 * Use as: `vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));`
 */
export function fakeResolve(route: string, params: Record<string, string> = {}): string {
	const cut = route.search(/[?#]/);
	const path = cut === -1 ? route : route.slice(0, cut);
	const suffix = cut === -1 ? '' : route.slice(cut);
	const segments = path
		.split('/')
		.filter((segment) => segment !== '' && !/^\(.+\)$/.test(segment))
		.map((segment) =>
			segment.replace(/\[(\w+)\]/g, (_match, name: string) => {
				const value = params[name];
				if (value === undefined) throw new Error(`fakeResolve: no "${name}" for ${route}`);
				return value;
			})
		);
	return `/${segments.join('/')}${suffix}`;
}

export function appPaths(): { resolve: typeof fakeResolve } {
	return { resolve: fakeResolve };
}
