/**
 * The last few things somebody searched for, on this device.
 *
 * Never synced. A search history is not a memory, and it is the one thing in this app that is
 * genuinely per-device — the list on an elder's iPad has nothing to say to the one on the
 * Steward's laptop. Stored through `safeStorage` for the same reason every other preference
 * is: a browser with site data blocked must degrade to "no history", never to a crash.
 */
import { safeStorage } from '#lib/journaler/storage.ts';

const KEY = 'evertold:recent-searches';

/** Five is what fits on screen above the fold without pushing the input up. */
export const MAX_RECENT = 5;

/** Most recent first. Returns [] on a device that has never searched, or in SSR. */
export function readRecent(): string[] {
	try {
		const stored = safeStorage()?.getItem(KEY);
		if (!stored) return [];
		const parsed: unknown = JSON.parse(stored);
		// A hand-edited or half-written value must not take the search screen down with it. An
		// unreadable history is worth exactly nothing, so it costs nothing to discard.
		if (!Array.isArray(parsed)) return [];
		return parsed.filter((item): item is string => typeof item === 'string').slice(0, MAX_RECENT);
	} catch {
		return [];
	}
}

/**
 * Remember a search. Case-insensitively de-duplicated and moved to the front, so searching
 * "Ruth" twice leaves one entry rather than two, and the list stays a shortcut rather than a
 * log. Blank queries are not remembered.
 */
export function rememberSearch(query: string): void {
	const trimmed = query.trim();
	if (trimmed === '') return;
	const folded = trimmed.toLowerCase();
	const kept = [trimmed, ...readRecent().filter((item) => item.toLowerCase() !== folded)];
	write(kept.slice(0, MAX_RECENT));
}

/** Forget everything. Wired to a "Clear" control on the search screen in phase 4. */
export function clearRecent(): void {
	try {
		safeStorage()?.removeItem(KEY);
	} catch {
		// Nothing to do and nothing to say: a history that cannot be cleared is not worth an
		// error in front of somebody who was only tidying up.
	}
}

function write(queries: readonly string[]): void {
	try {
		safeStorage()?.setItem(KEY, JSON.stringify(queries));
	} catch {
		// A full or blocked store costs this device its shortcuts, never its search.
	}
}
