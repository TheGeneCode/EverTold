import type { CachedAuth } from '#lib/sync/session.ts';

let current = $state.raw<CachedAuth | null>(null);

/**
 * The session facts every shell reads, held reactively so they can change *during* a session.
 *
 * Both shells used to copy `journal_id`, `has_grants` and `is_steward` out of Dexie once in
 * `onMount` and never look again — correct for a person whose roles are fixed, wrong for the
 * one this feature is about: a Viewer given a journal while their app is open sees nothing
 * change until the PWA is relaunched, and an elder's PWA never signs out.
 *
 * A live view of the Dexie cache, not a second copy of it: `identity()` writes both, `readAuth`
 * stays the offline-boot authority, and nothing here is persisted.
 *
 * `$state.raw`, not `$state`, and that is load-bearing rather than an optimisation. A plain
 * `$state` deep-proxies the object it holds, so `authState.current.status` handed back to
 * `identity()` by `refreshIdentity()` arrives at `rememberAuth` as a Proxy — and IndexedDB
 * cannot structured-clone one. Dexie threw `DataCloneError`, `identity()` rethrew, and
 * `refreshIdentity()` swallowed it exactly as it is designed to: the refresh silently did
 * nothing, forever, while boot (whose `status` comes straight off the wire) kept working. Every
 * write here replaces the whole object rather than mutating a field, which is precisely the
 * shape `$state.raw` is for.
 *
 * The `.svelte.ts` extension is required — runes are only compiled in `.svelte` and `.svelte.ts`
 * files, and a plain `.ts` module using `$state` fails to build. The getter/setter object is
 * required too: a bare `export let current` would export the value, not the reactive binding.
 */
export const authState = {
	get current(): CachedAuth | null {
		return current;
	},
	set(auth: CachedAuth | null): void {
		current = auth;
	}
};
