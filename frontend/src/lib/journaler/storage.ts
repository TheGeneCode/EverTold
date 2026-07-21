/**
 * Storage can throw outright — Safari private mode, and any browser with site data blocked.
 * A thrown access must never take the app down, so every localStorage user goes through this
 * one guard and degrades to its default when it returns null. Lifted here so `prefs.ts` and
 * `draftCache.ts` share a single implementation (CLAUDE.md: zero duplication).
 */
export function safeStorage(): Storage | null {
	try {
		return typeof localStorage === 'undefined' ? null : localStorage;
	} catch {
		return null;
	}
}
