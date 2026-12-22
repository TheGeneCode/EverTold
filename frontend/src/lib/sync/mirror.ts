import Dexie, { type Collection, type IndexableType, type Table } from 'dexie';
import type { Entry } from '#lib/api/entries.ts';
import type { LifeFact } from '#lib/api/facts.ts';
import type { Journal } from '#lib/api/journals.ts';
import type { Prompt } from '#lib/api/prompts.ts';
import type { Reaction } from '#lib/api/reactions.ts';
import {
	CURSOR_KEY,
	type DeferredPull,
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
} from '#lib/sync/db.ts';
import { pendingEntityIds } from '#lib/sync/outbox.ts';
import { pruneUnreachable, recordResyncSeen } from '#lib/sync/reach.ts';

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
	/** Every journal the caller can reach at pull time; absent only in hand-built test pages. */
	journal_ids?: string[];
	/** The server asks the client to restart from cursor 0. */
	resync?: boolean;
	/** The person's resync marker (0 when `resync_ok` was false); echoed as `resync_seen`. */
	resync_rev?: number;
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
 *
 * A row or tombstone whose id has an unacked local outbox op is parked in `deferredPulls`
 * rather than applied — see `applyEntityPage` — so a pull landing mid-push cannot overwrite a
 * local write with the server's pre-push snapshot. The cursor still advances: the parked value
 * is what makes that safe, because `flushDeferredPulls` replays it once the local op settles.
 */
export async function applyPull(db: EvertoldDb, page: PullResponse): Promise<void> {
	await db.transaction(
		'rw',
		[db.entries, db.prompts, db.facts, db.reactions, db.deferredPulls, db.outbox, db.meta],
		async () => {
			if (page.new_cursor < (await readCursor(db))) return;
			await applyEntityPage(
				db,
				'entry',
				db.entries,
				page.entries,
				page.entry_tombstones,
				toMirrorEntry
			);
			await applyEntityPage(
				db,
				'prompt',
				db.prompts,
				page.prompts,
				page.prompt_tombstones,
				toMirrorPrompt
			);
			await applyEntityPage(db, 'fact', db.facts, page.facts, page.fact_tombstones, toMirrorFact);
			await applyEntityPage(
				db,
				'reaction',
				db.reactions,
				page.reactions,
				page.reaction_tombstones,
				toMirrorReaction
			);
			// The stale-page early return above also skips this prune and the marker write, which
			// is intended: a stale page's `journal_ids` and `resync_rev` are stale too.
			if (page.journal_ids !== undefined) await pruneUnreachable(db, page.journal_ids);
			if (typeof page.resync_rev === 'number') {
				await recordResyncSeen(db, page.resync_rev, { monotonic: true });
			}
			await db.meta.put({ key: CURSOR_KEY, value: page.new_cursor });
		}
	);
}

function deferredKey(entity: DeferredPull['entity'], entityId: string): string {
	return `${entity}:${entityId}`;
}

/**
 * Apply one entity's rows and tombstones, parking anything whose id has a pending local
 * outbox op instead of overwriting it. A put is applied (or parked) before a tombstone for
 * the same id within this function, so an id appearing in both this page's rows and its
 * tombstones still resolves tombstone-wins, exactly as `applyPull` did before this helper
 * existed.
 */
async function applyEntityPage<Wire extends { id: string }, Mirror extends { id: string }>(
	db: EvertoldDb,
	entity: DeferredPull['entity'],
	table: Table<Mirror, string>,
	rows: Wire[],
	tombstones: { id: string; rev: number }[],
	toMirror: (row: Wire) => Mirror
): Promise<void> {
	if (rows.length === 0 && tombstones.length === 0) return;

	const deleteIds = tombstones.map((stone) => stone.id);
	// A row with no id (only reachable via a malformed test fixture) must still reach
	// `bulkPut` and throw there, exactly as it did before this function existed -- never
	// silently treated as "not pending" and dropped from the page.
	const idsToCheck = [...new Set([...rows.map((row) => row.id), ...deleteIds])].filter(
		(id): id is string => typeof id === 'string'
	);
	const pending = await pendingEntityIds(db, idsToCheck);

	const putsToApply = rows.filter((row) => !pending.has(row.id));
	const putsToDefer = rows.filter((row) => pending.has(row.id));
	const deletesToApply = deleteIds.filter((id) => !pending.has(id));
	const deletesToDefer = deleteIds.filter((id) => pending.has(id));

	if (putsToApply.length > 0) await table.bulkPut(putsToApply.map((row) => toMirror(row)));
	if (deletesToApply.length > 0) await table.bulkDelete(deletesToApply);

	// Either branch just gave these ids a definitive mirror state, superseding anything
	// parked for them from an earlier page.
	const settledIds = [...putsToApply.map((row) => row.id), ...deletesToApply];
	if (settledIds.length > 0) {
		await db.deferredPulls.bulkDelete(settledIds.map((id) => deferredKey(entity, id)));
	}

	if (putsToDefer.length > 0) {
		await db.deferredPulls.bulkPut(
			putsToDefer.map((row) => ({
				key: deferredKey(entity, row.id),
				entity,
				entity_id: row.id,
				kind: 'put' as const,
				// `Wire` is a generic type parameter here, but every real instantiation (Entry,
				// Prompt, LifeFact, Reaction) is one of `DeferredPull['row']`'s union members.
				row: row as unknown as DeferredPull['row']
			}))
		);
	}
	if (deletesToDefer.length > 0) {
		await db.deferredPulls.bulkPut(
			deletesToDefer.map((id) => ({
				key: deferredKey(entity, id),
				entity,
				entity_id: id,
				kind: 'tombstone' as const
			}))
		);
	}
}

/**
 * Promote a batch of just-settled ids' parked pulls into the live mirror. Called once per
 * `ack()` batch in `engine.ts`'s `drainOutbox`, covering every terminal outcome `ack` already
 * covers (applied, duplicate, conflict, rejected): whichever local op made an id ineligible
 * during a prior `applyPull` is resolved now, so a page that arrived in the meantime -- parked
 * rather than dropped -- is safe to apply, unless a fresher local write (coalesced in after the
 * claim, or enqueued after the ack) has already taken its place.
 */
export async function flushDeferredPulls(db: EvertoldDb, entityIds: string[]): Promise<void> {
	if (entityIds.length === 0) return;
	await db.transaction(
		'rw',
		[db.entries, db.prompts, db.facts, db.reactions, db.deferredPulls, db.outbox],
		async () => {
			const deferred = await db.deferredPulls.where('entity_id').anyOf(entityIds).toArray();
			if (deferred.length === 0) return;
			const stillPending = await pendingEntityIds(
				db,
				deferred.map((row) => row.entity_id)
			);
			for (const row of deferred) {
				if (stillPending.has(row.entity_id)) continue;
				await applyDeferredRow(db, row);
				await db.deferredPulls.delete(row.key);
			}
		}
	);
}

async function applyDeferredRow(db: EvertoldDb, deferred: DeferredPull): Promise<void> {
	switch (deferred.entity) {
		case 'entry':
			if (deferred.kind === 'put') await db.entries.put(toMirrorEntry(deferred.row as Entry));
			else await db.entries.delete(deferred.entity_id);
			return;
		case 'prompt':
			if (deferred.kind === 'put') await db.prompts.put(toMirrorPrompt(deferred.row as Prompt));
			else await db.prompts.delete(deferred.entity_id);
			return;
		case 'fact':
			if (deferred.kind === 'put') await db.facts.put(toMirrorFact(deferred.row as LifeFact));
			else await db.facts.delete(deferred.entity_id);
			return;
		case 'reaction':
			if (deferred.kind === 'put')
				await db.reactions.put(toMirrorReaction(deferred.row as Reaction));
			else await db.reactions.delete(deferred.entity_id);
			return;
	}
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
 * `newestFirst`'s order, read straight off an index instead of sorted in JS.
 *
 * `index` must be a compound whose key is `[...prefix, created_at, id]` (db.ts version(9)).
 * Walking it in reverse over the `prefix` range yields `created_at desc, id desc` — the
 * server's order — so a caller can `filter()` and `limit()` without ever loading rows it will
 * not show. IndexedDB compares strings by UTF-16 code unit, which is the binary collation
 * SQLite's `ORDER BY` uses; for the ISO timestamps and lowercase UUIDv7 ids both sides store,
 * that is the same answer `newestFirst`'s `localeCompare` gives.
 *
 * A row missing `created_at` or `id` is absent from the index and so from the walk. The wire
 * types make both non-null, so this drops nothing real.
 *
 * The range is `[...prefix]` to `[...prefix, maxKey]`: arrays compare element by element and a
 * shorter array sorts first, so that spans exactly the prefix's rows. Not `[...prefix, minKey,
 * minKey]` / `[...prefix, maxKey, maxKey]` — `Dexie.maxKey` is one shared array object, and the
 * spec's key conversion rejects a key holding the same array twice with a `DataError`.
 */
function newestFirstWalk<T>(
	table: Table<T, string>,
	index: string,
	prefix: IndexableType[]
): Collection<T, string> {
	return table
		.where(index)
		.between([...prefix], [...prefix, Dexie.maxKey])
		.reverse();
}

/**
 * One screenful of a mirror list, and whether there is more past it.
 *
 * The mirror's answer to the REST lists' `Page<T>` (docs/ARCHITECTURE.md § REST list
 * pagination), minus `next_offset`: a screen widens its window and re-reads from the top
 * rather than following a cursor, so an entry that syncs in while the list is open lands in
 * its place instead of shifting a page boundary.
 */
export interface MirrorWindow<T> {
	items: T[];
	has_more: boolean;
}

/**
 * The window size the mirror-backed lists open at and widen by. Smaller than the server's
 * `DEFAULT_PAGE_SIZE` (100) because this one bounds a render on an elder's device, not a
 * response body.
 */
export const MIRROR_WINDOW = 50;

/**
 * `has_more` from a `limit + 1` read, never from "the window came back full" — the same rule
 * `paging.py::paginate` keeps, and for the same reason: a list of exactly `limit` rows and one
 * of forty pages look identical under that guess. Dexie applies `filter()` before `limit()`,
 * so `limit` counts rows that will actually be shown.
 */
async function takeWindow<T>(
	collection: Collection<T, string>,
	limit: number
): Promise<MirrorWindow<T>> {
	if (!Number.isInteger(limit) || limit < 1) {
		throw new RangeError(`A mirror window needs a positive whole-number limit, got ${limit}`);
	}
	const rows = await collection.limit(limit + 1).toArray();
	return { items: rows.slice(0, limit), has_more: rows.length > limit };
}

/**
 * Questions this person asked, newest first. Live rows only — a retired question is
 * tombstoned out of the mirror by `applyPull`, so nothing extra to filter but the soft-delete
 * flag and the hidden fan-out parents.
 *
 * The `id` tiebreak is not decoration: it is what the server's `list_asks` orders by. See
 * `newestFirst`; the order here comes from `newestFirstWalk`, which reads the same order off
 * `[author_person_id+is_deleted+created_at+id]`.
 */
export function myAsks(db: EvertoldDb, personId: string): Promise<MirrorPrompt[]> {
	return newestFirstWalk(db.prompts, '[author_person_id+is_deleted+created_at+id]', [personId, 0])
		.filter((row) => row.state !== 'template')
		.toArray();
}

/**
 * The shared body of `publicQuestionsAbout` and `publicQuestionsFor`: one filter decides which
 * family questions a reader sees, so the entry page and the Ask screen can never disagree.
 * Only the compound index (and its first key) differs between the two.
 */
async function publicQuestionsBy(
	db: EvertoldDb,
	index: '[about_entry_id+visibility]' | '[journal_id+visibility]',
	key: string,
	excludePersonId: string | null
): Promise<MirrorPrompt[]> {
	const rows = await db.prompts.where(index).equals([key, 'public']).toArray();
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
 * The public questions the family has asked about one story, newest first.
 *
 * Mirror-only, and that is the whole security model here: the server decides who receives a
 * public prompt row (`sync/pull.py::_prompt_visible_to`) and tombstones it out the moment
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
	return publicQuestionsBy(db, '[about_entry_id+visibility]', entryId, excludePersonId);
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
	return publicQuestionsBy(db, '[journal_id+visibility]', journalId, excludePersonId);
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

/** A caller-supplied narrowing of a list, applied before `limit()` counts. */
export type EntryFilter = (entry: MirrorEntry) => boolean;

/** Everything but an unresolved conflict copy, which stays hidden until its owner decides. */
async function listedEntries(db: EvertoldDb, include?: EntryFilter): Promise<EntryFilter> {
	const resolved = await readResolvedConflicts(db);
	return (row) =>
		(row.is_conflict === 0 || resolved.has(row.id)) && (include === undefined || include(row));
}

async function journalEntryWalk(
	db: EvertoldDb,
	journalId: string,
	trashed: boolean | undefined
): Promise<Collection<MirrorEntry, string>> {
	return newestFirstWalk(db.entries, '[journal_id+is_deleted+created_at+id]', [
		journalId,
		trashed === true ? 1 : 0
	]).filter(await listedEntries(db));
}

async function allEntryWalk(
	db: EvertoldDb,
	include: EntryFilter | undefined
): Promise<Collection<MirrorEntry, string>> {
	return newestFirstWalk(db.entries, '[is_deleted+created_at+id]', [0]).filter(
		await listedEntries(db, include)
	);
}

/**
 * My Journal's list: live entries, newest-written first, unresolved conflict copies excluded.
 *
 * The whole journal, for callers that must see all of it (`/write`'s resume picks among every
 * draft). A screen that renders the list reads `windowMirrorEntries` instead.
 */
export async function listMirrorEntries(
	db: EvertoldDb,
	journalId: string,
	options: { trashed?: boolean } = {}
): Promise<MirrorEntry[]> {
	return (await journalEntryWalk(db, journalId, options.trashed)).toArray();
}

/** Every mirrored entry in this group, unfiltered — `lib/tellings.ts::otherTellings` decides what shows. */
export async function entriesInTellingGroup(
	db: EvertoldDb,
	groupId: string
): Promise<MirrorEntry[]> {
	return db.entries.where('telling_group_id').equals(groupId).toArray();
}

/** The first `limit` rows of `listMirrorEntries`,in the same order, with the same filters. */
export async function windowMirrorEntries(
	db: EvertoldDb,
	journalId: string,
	options: { trashed?: boolean; limit: number }
): Promise<MirrorWindow<MirrorEntry>> {
	return takeWindow(await journalEntryWalk(db, journalId, options.trashed), options.limit);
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
 *
 * Unbounded, for local search, which must see everything. The feed screen reads
 * `windowAllMirrorEntries`.
 */
export async function listAllMirrorEntries(db: EvertoldDb): Promise<MirrorEntry[]> {
	return (await allEntryWalk(db, undefined)).toArray();
}

/**
 * The first `limit` rows of `listAllMirrorEntries` that `include` accepts, same order.
 *
 * `include` is how the feed hands over its own rule (`viewer/feed.ts::feedFilter`) without this
 * function learning it: applied inside the walk, before `limit()` counts, so a window of the
 * reader's own entries cannot push the family's off the screen or leave `has_more` lying.
 */
export async function windowAllMirrorEntries(
	db: EvertoldDb,
	options: { limit: number; include?: EntryFilter }
): Promise<MirrorWindow<MirrorEntry>> {
	return takeWindow(await allEntryWalk(db, options.include), options.limit);
}

/**
 * Live, listed entries stamped after `sinceRev`, in no promised order — the feed's unread set.
 *
 * Read off the `rev` index, so it costs what is new, not what is mirrored. It spans the whole
 * mirror on purpose: a windowed feed still has to count, and must never mark as seen, a new
 * memory that sits below the window (`viewer/feed.ts::seenWatermark`).
 */
export async function newMirrorEntries(
	db: EvertoldDb,
	sinceRev: number,
	include?: EntryFilter
): Promise<MirrorEntry[]> {
	const listed = await listedEntries(db, include);
	return db.entries
		.where('rev')
		.above(sinceRev)
		.filter((row) => row.is_deleted === 0 && listed(row))
		.toArray();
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
	// Only the pile's own rows are read; the sort stays in JS because "custom first" is not an
	// order any index holds.
	const rows = await db.prompts
		.where('[journal_id+is_deleted+state]')
		.anyOf([
			[journalId, 0, 'pile'],
			[journalId, 0, 'snoozed']
		])
		.toArray();
	return rows.sort((a, b) => {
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
	const rows = await db.prompts
		.where('[journal_id+is_deleted+state]')
		.equals([journalId, 0, 'offered'])
		.toArray();
	return rows.sort((a, b) => (b.offered_at ?? '').localeCompare(a.offered_at ?? ''))[0];
}

/**
 * Conflict copies awaiting a decision, newest first. Phase 5 renders these.
 *
 * Starts from the `is_conflict` index rather than the journal: conflict copies are a rare
 * handful on any device, a journal is every entry ever written.
 */
export async function listConflicts(db: EvertoldDb, journalId: string): Promise<MirrorEntry[]> {
	const resolved = await readResolvedConflicts(db);
	const rows = await db.entries
		.where('is_conflict')
		.equals(1)
		.filter((row) => row.journal_id === journalId && row.is_deleted === 0 && !resolved.has(row.id))
		.toArray();
	return rows.sort((a, b) => b.created_at.localeCompare(a.created_at));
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
 *
 * `created_at desc, id desc`, read off `[is_deleted+created_at+id]` by `newestFirstWalk`, so
 * tombstoned rows are never loaded and nothing is sorted in JS.
 */
export function listAllMirrorReactions(db: EvertoldDb): Promise<MirrorReaction[]> {
	return newestFirstWalk(db.reactions, '[is_deleted+created_at+id]', [0]).toArray();
}
