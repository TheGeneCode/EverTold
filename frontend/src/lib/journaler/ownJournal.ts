import { fetchMe } from '#lib/api/auth.ts';
import { listJournals } from '#lib/api/journals.ts';
import { db } from '#lib/sync/db.ts';
import { readAuth } from '#lib/sync/session.ts';

/**
 * The id of the journal this person writes in — cache first.
 *
 * Cache first rather than network first because every
 * journaler screen (through `openOwnJournal`) has to open with no connection, and the boot gate has already persisted the answer.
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

/** What a journaler screen does with the answer from `openOwnJournal`. */
export interface OwnJournalHandlers {
	/** Runs with this person's journal id. A rejection here counts as a failure, as it always has. */
	onJournal: (journalId: string) => void | Promise<void>;
	/** No journal (this person is a Viewer), or the lookup or `onJournal` rejected. */
	onFailed: () => void;
	/** After either outcome — where a screen clears its loading flag. */
	onSettled?: () => void;
}

/**
 * The offline contract every journaler screen opens with: cache first via `ownJournalId`, then
 * hand the id to the screen's own loader. One place, so a change to that contract (a retry, a
 * distinct "no journal yet" state) is made once. Never rejects; call it as
 * `void openOwnJournal(...)` inside an `$effect`.
 */
export async function openOwnJournal({
	onJournal,
	onFailed,
	onSettled
}: OwnJournalHandlers): Promise<void> {
	try {
		const id = await ownJournalId();
		if (id === null) onFailed();
		else await onJournal(id);
	} catch {
		onFailed();
	} finally {
		onSettled?.();
	}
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
