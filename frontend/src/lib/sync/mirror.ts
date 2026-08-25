import type { Entry } from '$lib/api/entries';
import type { LifeFact } from '$lib/api/facts';
import type { Journal } from '$lib/api/journals';
import type { Prompt } from '$lib/api/prompts';
import type { Reaction } from '$lib/api/reactions';
import {
	CURSOR_KEY,
	type EvertoldDb,
	type MirrorEntry,
	type MirrorFact,
	type MirrorJournal,
	type MirrorPrompt,
	type MirrorReaction,
	toMirrorEntry,
	toMirrorFact,
	toMirrorJournal,
	toMirrorPrompt,
	toMirrorReaction
} from '$lib/sync/db';

export interface PullResponse {
	entries: Entry[];
	prompts: Prompt[];
	facts: LifeFact[];
	reactions: Reaction[];
	entry_tombstones: { id: string; rev: number }[];
	prompt_tombstones: { id: string; rev: number }[];
	fact_tombstones: { id: string; rev: number }[];
	reaction_tombstones: { id: string; rev: number }[];
	new_cursor: number;
	has_more: boolean;
}

export async function readCursor(db: EvertoldDb): Promise<number> {
	const row = await db.meta.get(CURSOR_KEY);
	return typeof row?.value === 'number' ? row.value : 0;
}

/**
 * Apply one pull page: upsert rows, drop tombstoned ids, advance the cursor — all in one
 * transaction.
 *
 * Atomicity is the whole point. If the cursor advanced and the rows did not, the next pull
 * would ask for `rev > new_cursor` and those entries would never be sent again — a silently
 * missing memory, which is the failure this project cares about most.
 *
 * A tombstone means "forget this id": the row was trashed, or it is no longer visible to
 * this person. Both need the same local action, so they arrive as one list.
 *
 * A page whose `new_cursor` is *behind* what is already stored is dropped whole. That can
 * only mean this page is stale -- most likely two overlapping pull requests resolving out of
 * order -- and applying it anyway would let its tombstones delete a row a newer, already-
 * applied page just confirmed as live. A page whose cursor merely repeats the stored one
 * (an exact retry) is still applied: bulkPut/bulkDelete are idempotent, so replaying it is
 * harmless.
 */
export async function applyPull(db: EvertoldDb, page: PullResponse): Promise<void> {
	await db.transaction('rw', db.entries, db.prompts, db.facts, db.reactions, db.meta, async () => {
		if (page.new_cursor < (await readCursor(db))) return;
		if (page.entries.length > 0) {
			await db.entries.bulkPut(page.entries.map(toMirrorEntry));
		}
		if (page.entry_tombstones.length > 0) {
			await db.entries.bulkDelete(page.entry_tombstones.map((stone) => stone.id));
		}
		if (page.prompts.length > 0) {
			await db.prompts.bulkPut(page.prompts.map(toMirrorPrompt));
		}
		if (page.prompt_tombstones.length > 0) {
			await db.prompts.bulkDelete(page.prompt_tombstones.map((stone) => stone.id));
		}
		if (page.facts.length > 0) {
			await db.facts.bulkPut(page.facts.map(toMirrorFact));
		}
		if (page.fact_tombstones.length > 0) {
			await db.facts.bulkDelete(page.fact_tombstones.map((stone) => stone.id));
		}
		if (page.reactions.length > 0) {
			await db.reactions.bulkPut(page.reactions.map(toMirrorReaction));
		}
		if (page.reaction_tombstones.length > 0) {
			await db.reactions.bulkDelete(page.reaction_tombstones.map((stone) => stone.id));
		}
		await db.meta.put({ key: CURSOR_KEY, value: page.new_cursor });
	});
}

/**
 * Upsert a single row the server just confirmed (a push ack). Does not touch the cursor:
 * the pull that carries this rev is what may advance it.
 */
export async function putEntry(db: EvertoldDb, entry: Entry): Promise<void> {
	await db.entries.put(toMirrorEntry(entry));
}

/** Upsert a single prompt row the server just confirmed. Same contract as `putEntry`. */
export async function putPrompt(db: EvertoldDb, prompt: Prompt): Promise<void> {
	await db.prompts.put(toMirrorPrompt(prompt));
}

/** Upsert a single fact row the server just confirmed. Same contract as `putEntry`. */
export async function putFact(db: EvertoldDb, fact: LifeFact): Promise<void> {
	await db.facts.put(toMirrorFact(fact));
}

/** Upsert a single reaction row the server just confirmed. Same contract as `putEntry`. */
export async function putReaction(db: EvertoldDb, reaction: Reaction): Promise<void> {
	await db.reactions.put(toMirrorReaction(reaction));
}

/**
 * Drop one locally-minted reaction row by id.
 *
 * Used only by the ack path, and only when the server answered with a *different* id for the
 * same (entry, person, emoji) triple — another of this person's devices got there first. The
 * authoritative row is written before this runs, so a reader in between sees one row, never
 * none.
 */
export async function dropReaction(db: EvertoldDb, reactionId: string): Promise<void> {
	await db.reactions.delete(reactionId);
}

/**
 * Cache the journals this person can reach. Not part of `applyPull` — journals carry no `rev`
 * and are not a synced entity — so the boot path refreshes them from `GET /api/journals` and
 * the feed renders from whatever was last seen when there is no signal.
 *
 * This **replaces** the cache rather than merging into it. `GET /api/journals` answers with the
 * whole set every time, and journals have no tombstone stream to remove one the way entries and
 * prompts do — so an upsert-only cache would keep naming a journal whose grant a Steward has
 * revoked, in the switcher and in the tab bar, until the next sign-out. Callers must therefore
 * pass a complete list, never a subset.
 */
export async function putJournals(db: EvertoldDb, journals: Journal[]): Promise<void> {
	const rows = journals.map(toMirrorJournal);
	const live = new Set(rows.map((row) => row.id));
	await db.transaction('rw', db.journals, async () => {
		const stale = (await db.journals.toCollection().primaryKeys()).filter((id) => !live.has(id));
		if (stale.length > 0) await db.journals.bulkDelete(stale);
		if (rows.length > 0) await db.journals.bulkPut(rows);
	});
}

export function listMirrorJournals(db: EvertoldDb): Promise<MirrorJournal[]> {
	return db.journals.orderBy('id').toArray();
}

export function getMirrorJournal(
	db: EvertoldDb,
	journalId: string
): Promise<MirrorJournal | undefined> {
	return db.journals.get(journalId);
}

/**
 * Newest-written first, with a descending-id tiebreak.
 *
 * Shared by every mirror list that has an online twin, because the server orders
 * `created_at desc, id desc` and two rows minted in the same millisecond would otherwise let
 * the offline and online lists disagree about which comes first. Ids are UUIDv7, so descending
 * id *is* newest-first.
 */
function newestFirst<T extends { id: string; created_at: string }>(a: T, b: T): number {
	return a.created_at === b.created_at
		? b.id.localeCompare(a.id)
		: b.created_at.localeCompare(a.created_at);
}

/**
 * Questions this person asked, newest first. Live rows only — a retired question is
 * tombstoned out of the mirror by `applyPull`, so nothing extra to filter but the soft-delete
 * flag and the hidden fan-out parents.
 *
 * The `id` tiebreak is not decoration: it is what the server's `list_asks` orders by. See
 * `newestFirst`.
 */
export async function myAsks(db: EvertoldDb, personId: string): Promise<MirrorPrompt[]> {
	const rows = await db.prompts.where('author_person_id').equals(personId).toArray();
	return rows.filter((row) => row.is_deleted === 0 && row.state !== 'template').sort(newestFirst);
}

/**
 * The public questions the family has asked about one story, newest first.
 *
 * Mirror-only, and that is the whole security model here: the server decides who receives a
 * public prompt row (`sync/service.py::_prompt_visible_to`) and tombstones it out the moment
 * they may not, so anything in this table is already something this reader may see. This
 * function must therefore never widen that — it filters, it does not authorise.
 *
 * `excludePersonId` drops the reader's own questions: those already have a home in "Questions
 * you have asked", and listing them twice makes the family's list read as an echo of yourself.
 */
export async function publicQuestionsAbout(
	db: EvertoldDb,
	entryId: string,
	excludePersonId: string | null
): Promise<MirrorPrompt[]> {
	const rows = await db.prompts
		.where('[about_entry_id+visibility]')
		.equals([entryId, 'public'])
		.toArray();
	return rows
		.filter(
			(row) =>
				row.is_deleted === 0 &&
				row.state !== 'template' &&
				row.author_person_id !== null &&
				row.author_person_id !== excludePersonId
		)
		.sort(newestFirst);
}

/**
 * The public questions already waiting for one journal's writer, newest first.
 *
 * The free-standing counterpart to `publicQuestionsAbout`, and the one that stops the duplicate
 * this feature exists to stop: it is on the Ask screen, above the box somebody is about to type
 * the same question into. Same mirror-only reasoning, same self-exclusion.
 */
export async function publicQuestionsFor(
	db: EvertoldDb,
	journalId: string,
	excludePersonId: string | null
): Promise<MirrorPrompt[]> {
	const rows = await db.prompts
		.where('[journal_id+visibility]')
		.equals([journalId, 'public'])
		.toArray();
	return rows
		.filter(
			(row) =>
				row.is_deleted === 0 &&
				row.state !== 'template' &&
				row.author_person_id !== null &&
				row.author_person_id !== excludePersonId
		)
		.sort(newestFirst);
}

/**
 * A journal's live facts, ordered role holders first, then by relation, then by name — the
 * same ordering the server's `list_facts` uses, so a mirror list and a pulled list agree.
 * Suggestions are included: the Steward's inbox reads them (they just cannot personalize).
 */
export async function listMirrorFacts(db: EvertoldDb, journalId: string): Promise<MirrorFact[]> {
	const rows = await db.facts.where('journal_id').equals(journalId).toArray();
	return rows
		.filter((row) => row.is_deleted === 0)
		.sort((a, b) => {
			if ((a.role === null) !== (b.role === null)) return a.role === null ? 1 : -1;
			const role = (a.role ?? '').localeCompare(b.role ?? '');
			if (role !== 0) return role;
			const relation = (a.relation ?? '').localeCompare(b.relation ?? '');
			if (relation !== 0) return relation;
			return a.name.localeCompare(b.name);
		});
}

/**
 * The only facts that may personalize a prompt: live and `confirmed`. Phase 7's preview
 * builds its context from exactly this — a `suggested` fact in the mirror must never feed it,
 * mirroring the server's `confirmed_facts`.
 */
export async function confirmedFacts(db: EvertoldDb, journalId: string): Promise<MirrorFact[]> {
	const rows = await listMirrorFacts(db, journalId);
	return rows.filter((row) => row.status === 'confirmed');
}

export const RESOLVED_CONFLICTS_KEY = 'resolved_conflicts';

/**
 * The conflict copies this device has already had a decision made about.
 *
 * The server keeps `conflict_of_entry_id` on the row forever — it is its record of what
 * happened, and the mirror must not contradict it — so every pull and every push ack rebuilds
 * `is_conflict = 1` from it. Without a separate local record of the decision, the notice would
 * reappear on the very next sync cycle, and a copy that "Keep both" deliberately put into My
 * Journal would hide itself again. Hence a small durable set of ids, kept in `meta` so it
 * survives `wipeMirror` (which clears entries and the cursor, not this).
 */
export async function readResolvedConflicts(db: EvertoldDb): Promise<Set<string>> {
	const row = await db.meta.get(RESOLVED_CONFLICTS_KEY);
	return new Set(Array.isArray(row?.value) ? (row.value as string[]) : []);
}

export async function markConflictResolved(db: EvertoldDb, entryId: string): Promise<void> {
	const resolved = await readResolvedConflicts(db);
	resolved.add(entryId);
	await db.meta.put({ key: RESOLVED_CONFLICTS_KEY, value: [...resolved] });
}

/** My Journal's list: live entries, newest-written first, unresolved conflict copies excluded. */
export async function listMirrorEntries(
	db: EvertoldDb,
	journalId: string,
	options: { trashed?: boolean } = {}
): Promise<MirrorEntry[]> {
	const wanted = options.trashed === true ? 1 : 0;
	const resolved = await readResolvedConflicts(db);
	const rows = await db.entries.where('journal_id').equals(journalId).toArray();
	return rows
		.filter((row) => row.is_deleted === wanted && (row.is_conflict === 0 || resolved.has(row.id)))
		.sort(newestFirst);
}

/**
 * Every live entry in the mirror, newest-written first — across every journal this device has
 * pulled.
 *
 * The Viewer's family feed reads this rather than looping `listMirrorEntries` once per journal:
 * one Dexie pass answers a feed of any width, and a journal the mirror holds entries for but
 * whose row has not been cached yet cannot silently drop out of the list. Same filters as
 * `listMirrorEntries` — live rows, and an unresolved conflict copy stays hidden until its owner
 * has decided. Deciding *whose* entries belong on a feed is `viewer/feed.ts`'s job, not this
 * one's.
 */
export async function listAllMirrorEntries(db: EvertoldDb): Promise<MirrorEntry[]> {
	const resolved = await readResolvedConflicts(db);
	const rows = await db.entries.toArray();
	return rows
		.filter((row) => row.is_deleted === 0 && (row.is_conflict === 0 || resolved.has(row.id)))
		.sort(newestFirst);
}

export function getMirrorEntry(db: EvertoldDb, entryId: string): Promise<MirrorEntry | undefined> {
	return db.entries.get(entryId);
}

export function getMirrorPrompt(
	db: EvertoldDb,
	promptId: string
): Promise<MirrorPrompt | undefined> {
	return db.prompts.get(promptId);
}

export function getMirrorFact(db: EvertoldDb, factId: string): Promise<MirrorFact | undefined> {
	return db.facts.get(factId);
}

/**
 * The pile: prompts a Journaler can still be offered, custom questions first (a Journaler
 * wrote it on purpose, so it outranks the reservoir), then by `position` within that group.
 */
export async function pilePrompts(db: EvertoldDb, journalId: string): Promise<MirrorPrompt[]> {
	const rows = await db.prompts.where('journal_id').equals(journalId).toArray();
	return rows
		.filter((row) => row.is_deleted === 0 && (row.state === 'pile' || row.state === 'snoozed'))
		.sort((a, b) => {
			if (a.source === 'custom' && b.source !== 'custom') return -1;
			if (a.source !== 'custom' && b.source === 'custom') return 1;
			if (a.position !== b.position) return a.position - b.position;
			return a.created_at.localeCompare(b.created_at);
		});
}

/** The one prompt currently offered to a Journaler, if any. */
export async function offeredPrompt(
	db: EvertoldDb,
	journalId: string
): Promise<MirrorPrompt | undefined> {
	const rows = await db.prompts.where('journal_id').equals(journalId).toArray();
	return rows
		.filter((row) => row.is_deleted === 0 && row.state === 'offered')
		.sort((a, b) => (b.offered_at ?? '').localeCompare(a.offered_at ?? ''))[0];
}

/** Conflict copies awaiting a decision, newest first. Phase 5 renders these. */
export async function listConflicts(db: EvertoldDb, journalId: string): Promise<MirrorEntry[]> {
	const resolved = await readResolvedConflicts(db);
	const rows = await db.entries.where('journal_id').equals(journalId).toArray();
	return rows
		.filter((row) => row.is_conflict === 1 && row.is_deleted === 0 && !resolved.has(row.id))
		.sort((a, b) => b.created_at.localeCompare(a.created_at));
}

/**
 * Throw the mirror away and forget the cursor, so the next sync re-pulls from 0.
 *
 * The outbox is deliberately left alone: it holds writes the server has never seen, and
 * wiping it would lose exactly the unsynced draft CLAUDE.md forbids losing.
 *
 * `db.journals` is cleared alongside the rest even though it never came from `pull`: a stale
 * journal cache surviving a sign-out would name somebody else's journal on the next person's
 * feed.
 */
export async function wipeMirror(db: EvertoldDb): Promise<void> {
	await db.transaction(
		'rw',
		[db.entries, db.prompts, db.facts, db.reactions, db.journals, db.meta],
		async () => {
			await db.entries.clear();
			await db.prompts.clear();
			await db.facts.clear();
			await db.reactions.clear();
			await db.journals.clear();
			await db.meta.delete(CURSOR_KEY);
		}
	);
}

/** Live reactions on one memory, oldest first — the order the server's `list_for_entry` uses. */
export async function entryReactions(db: EvertoldDb, entryId: string): Promise<MirrorReaction[]> {
	const rows = await db.reactions.where('entry_id').equals(entryId).toArray();
	return rows
		.filter((row) => row.is_deleted === 0)
		.sort((a, b) =>
			a.created_at === b.created_at
				? a.id.localeCompare(b.id)
				: a.created_at.localeCompare(b.created_at)
		);
}

/**
 * This person's row for one triple, tombstoned or not.
 *
 * Deliberately returns a tombstoned row too: re-reacting must reuse that row's id, both so the
 * server's UNIQUE index sees a restore rather than a second insert and so the outbox keeps
 * coalescing onto one op.
 */
export function reactionFor(
	db: EvertoldDb,
	entryId: string,
	personId: string,
	emoji: string
): Promise<MirrorReaction | undefined> {
	return db.reactions
		.where('[entry_id+person_id+emoji]')
		.equals([entryId, personId, emoji])
		.first();
}

/**
 * Every live reaction the mirror holds, newest first — what the Journaler's Home reads.
 * Deciding *whose* reactions belong on a screen is the caller's job, not this one's.
 */
export async function listAllMirrorReactions(db: EvertoldDb): Promise<MirrorReaction[]> {
	const rows = await db.reactions.toArray();
	return rows
		.filter((row) => row.is_deleted === 0)
		.sort((a, b) =>
			a.created_at === b.created_at
				? b.id.localeCompare(a.id)
				: b.created_at.localeCompare(a.created_at)
		);
}
