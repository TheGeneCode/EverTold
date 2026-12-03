import type { MirrorEntry } from '#lib/sync/db.ts';
import { getEntry } from '#lib/sync/entries.ts';

/**
 * The reading pages' lookup. A miss means "not in this device's mirror", which covers gone,
 * never-visible and not-pulled-yet alike. A missing id or a failed read is folded into the same
 * `null`: each page shows its own kind copy and never crashes, because following an old link
 * is not a mistake.
 */
export async function loadEntryForPage(id: string | undefined): Promise<MirrorEntry | null> {
	if (!id) return null;
	try {
		return (await getEntry(id)) ?? null;
	} catch {
		return null;
	}
}
