import { safeStorage } from '$lib/journaler/storage';

/**
 * The belt-and-braces local mirror of whatever is in the editor.
 *
 * CLAUDE.md: "a local unsynced draft must never be silently lost." The autosave engine writes
 * here *before* it touches the network, so a request that never lands still leaves the text on
 * disk and a reload recovers it. Phase 5 replaces this with the Dexie outbox; until then this
 * is the only thing standing between a dropped connection and a lost memory.
 *
 * Every read is total: a corrupt or half-written cache returns null rather than throwing,
 * because an editor that refuses to open is worse than one that starts empty.
 */
export interface CachedDraft {
	entryId: string | null;
	title: string | null;
	body: string;
	/** `Date.now()` at write time, compared against `entry.updated_at` to decide who wins. */
	savedAt: number;
}

const PREFIX = 'evertold.draft.';

/** `entryId` is null until the server-side draft exists, so a brand-new entry has its own slot. */
export function draftKey(entryId: string | null): string {
	return `${PREFIX}${entryId ?? 'new'}`;
}

export function readDraft(key: string): CachedDraft | null {
	let raw: string | null;
	try {
		raw = safeStorage()?.getItem(key) ?? null;
	} catch {
		return null;
	}
	if (raw === null) return null;

	try {
		const parsed: unknown = JSON.parse(raw);
		return isCachedDraft(parsed) ? parsed : null;
	} catch {
		return null;
	}
}

export function writeDraft(key: string, draft: CachedDraft): void {
	try {
		safeStorage()?.setItem(key, JSON.stringify(draft));
	} catch {
		// Quota exhausted or storage blocked. The server save still runs; losing the mirror is
		// a degraded safety net, never a reason to interrupt someone mid-sentence.
	}
}

export function clearDraft(key: string): void {
	try {
		safeStorage()?.removeItem(key);
	} catch {
		// Nothing to do — a stale mirror is harmless once the server has the text.
	}
}

/**
 * Shape-check rather than trust: this value crossed a JSON boundary and an older build (or a
 * different tab) may have written a different shape. A partial object that merely parses would
 * put `undefined` into the editor's body.
 */
function isCachedDraft(value: unknown): value is CachedDraft {
	if (typeof value !== 'object' || value === null) return false;
	const draft = value as Record<string, unknown>;
	return (
		(typeof draft.entryId === 'string' || draft.entryId === null) &&
		(typeof draft.title === 'string' || draft.title === null) &&
		typeof draft.body === 'string' &&
		typeof draft.savedAt === 'number'
	);
}
