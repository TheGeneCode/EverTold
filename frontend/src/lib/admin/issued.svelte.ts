import type { IssuedLink } from '#lib/api/admin.ts';

/**
 * The most recently issued link, held in memory only between the create screen and the
 * person screen.
 *
 * Never persisted: the raw token must not reach localStorage, sessionStorage, or a URL.
 * The server returns it exactly once, so this hand-off is the only way the person screen
 * can show it — and losing it means re-issuing, which the copy says plainly.
 *
 * The `.svelte.ts` extension is required: runes are only compiled in `.svelte` and
 * `.svelte.ts` files, so a plain `.ts` module using `$state` fails to build.
 */
let held = $state<{ personId: string; link: IssuedLink } | null>(null);

export function holdIssued(personId: string, link: IssuedLink): void {
	held = { personId, link };
}

/** Reads and clears. Returns null unless the held link belongs to `personId`. */
export function takeIssued(personId: string): IssuedLink | null {
	if (held === null || held.personId !== personId) return null;
	const { link } = held;
	held = null;
	return link;
}
