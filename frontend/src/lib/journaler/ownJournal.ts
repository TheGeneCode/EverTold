import { fetchMe } from '#lib/api/auth.ts';
import { listJournals } from '#lib/api/journals.ts';
import { db } from '#lib/sync/db.ts';
import { readAuth } from '#lib/sync/session.ts';

/**
 * The id of the journal this person writes in — cache first.
 *
 * Cache first rather than network first because both screens that need it, My Journal and
 * Write, have to open with no connection, and the boot gate has already persisted the answer.
 * The network is asked only when no journal id was remembered, and it is allowed to reject:
 * the caller renders that as the same failure it always did.
 *
 * Note the guard is on the remembered *journal id*, not merely on a remembered session: a
 * cached `journal_id: null` still falls through to the network. That is deliberate for a
 * Journaler whose journal did not yet exist when the cache was written, but it means a Viewer
 * — who legitimately has no journal — re-asks on every call and cannot answer offline. Harmless
 * today because no Viewer screen calls this: the `(viewer)` routes read `readAuth` and
 * `cachedJournals` directly. Anything that does wire a Viewer through here must give the
 * Viewer case its own cached answer first.
 *
 * `null` means this person writes no journal at all — a Viewer.
 */
export async function ownJournalId(): Promise<string | null> {
	const cached = await readAuth(db);
	if (cached !== null && cached.journal_id !== null) return cached.journal_id;

	const [me, journals] = await Promise.all([fetchMe(), listJournals()]);
	return journals.find((journal) => journal.journaler_person_id === me.id)?.id ?? null;
}

/**
 * What the family calls this person — cache first, for the same reason as above.
 *
 * The guided facts form writes the `self` life fact under this name, and that screen has to
 * work with no connection. The boot gate persists it on every online launch (`+layout.svelte`),
 * so the network is asked only by a session remembered before that field existed. An empty
 * string means we genuinely do not know, which the caller renders as no name rather than as an
 * error — a nameless screen beats a broken one.
 */
export async function ownDisplayName(): Promise<string> {
	const cached = await readAuth(db);
	if (cached !== null && cached.display_name !== null) return cached.display_name;

	try {
		return (await fetchMe()).display_name;
	} catch {
		return '';
	}
}
