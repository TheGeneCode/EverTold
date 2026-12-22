import Dexie, { type Table } from 'dexie';
import type { Entry } from '#lib/api/entries.ts';
import type { LifeFact } from '#lib/api/facts.ts';
import type { Journal } from '#lib/api/journals.ts';
import type { Prompt } from '#lib/api/prompts.ts';
import type { Reaction } from '#lib/api/reactions.ts';

/**
 * A mirrored entry: the wire shape plus derived index columns.
 *
 * IndexedDB cannot index `null` or booleans, so `deleted_at` (nullable) and "is this a
 * conflict copy" get integer twins. Indexing `deleted_at` directly would leave every live
 * entry out of the index — the exact rows My Journal needs.
 *
 * `attachments` arrives nested inside the wire `Entry` and is mirrored as-is — metadata only,
 * a handful of strings and numbers per file. The BYTES are never stored here: a family's
 * photo library in IndexedDB would blow past the storage budget on exactly the devices whose
 * storage is evictable, and it would make a full re-pull expensive, which is the property
 * that makes this mirror disposable in the first place. Blobs are fetched on demand from
 * `#lib/api/attachments.ts::attachmentBlobUrl` and cached by the browser's HTTP cache.
 *
 * No Dexie version bump was needed for this and none should be added: `MirrorEntry extends
 * Entry`, so the nested array simply travels, and `applyPull`'s `bulkPut` replaces the whole
 * row — which is what makes a removed attachment vanish from the mirror with no tombstone
 * stream of its own.
 */
export interface MirrorEntry extends Entry {
	is_deleted: 0 | 1;
	is_conflict: 0 | 1;
}

/**
 * A mirrored prompt: the wire shape plus the same "IndexedDB can't index null" derived
 * column `MirrorEntry` needed for `deleted_at`.
 */
export interface MirrorPrompt extends Prompt {
	is_deleted: 0 | 1;
}

/** A mirrored life fact: the wire shape plus the indexable `is_deleted` twin. */
export interface MirrorFact extends LifeFact {
	is_deleted: 0 | 1;
}

/**
 * A mirrored reaction: the wire shape plus the indexable `is_deleted` twin, same reasoning as
 * `MirrorEntry`. The wire row's `label` ("a heart") is mirrored as-is — it is what the
 * Journaler's sentence is built from, and it has to be right with no signal.
 */
export interface MirrorReaction extends Reaction {
	is_deleted: 0 | 1;
}

/**
 * A pulled row or tombstone parked instead of applied, because `entity_id` had an unacked
 * local outbox op when the page arrived — applying it would have overwritten that write with
 * stale server state. `mirror.ts::flushDeferredPulls` promotes it into
 * the live mirror once the local op settles and no fresher local write has taken its place.
 */
export interface DeferredPull {
	/** `${entity}:${entity_id}` — ids are not namespaced across the four mirror tables. */
	key: string;
	entity: 'entry' | 'prompt' | 'fact' | 'reaction';
	entity_id: string;
	kind: 'put' | 'tombstone';
	/** The wire row this pull carried. Present only when `kind` is `'put'`. */
	row?: Entry | Prompt | LifeFact | Reaction;
}

/**
 * A mirrored journal. Unlike the other three this carries no `is_deleted` twin: journals are
 * never soft-deleted in v1, and they do not sync through `pull` — the boot path writes them
 * from `GET /api/journals` so the feed and the journal switcher have titles and names to
 * render with no signal.
 */
export type MirrorJournal = Journal;

export type OutboxAction =
	| 'create'
	| 'update'
	| 'publish'
	| 'trash'
	| 'restore'
	| 'set_visibility'
	| 'skip'
	| 'snooze'
	| 'reorder'
	| 'answer'
	| 'retire'
	| 'withdraw'
	| 'confirm'
	| 'set';

export interface OutboxOp {
	/** Autoincrement. Push order, and what makes `update` -> `publish` stay in sequence. */
	seq?: number;
	/** The idempotency key the server ledgers in `sync_op`. Stable across every retry. */
	op_id: string;
	entity: 'entry' | 'prompt' | 'fact' | 'reaction';
	entity_id: string;
	action: OutboxAction;
	payload: Record<string, unknown>;
	/** Only set for `update`: the rev this edit was based on. Never bumped by coalescing. */
	base_rev: number | null;
	/** Failed pushes that were network errors. Drives the engine's backoff, not the UI. */
	attempts: number;
	/**
	 * Set by `claim()` while a push is in flight; cleared by `recordFailure()`. A
	 * coalescing `enqueue()` skips a claimed row instead of mutating it, so whatever `ack()`
	 * later removes by this op's `op_id` is always the exact payload that was pushed.
	 */
	claimed_at?: number | null;
	/**
	 * Which page load holds the claim above — `claim()` stamps its own `RUNTIME_ID`.
	 *
	 * The mark means "a push is in flight", but it outlives the runtime that made it: it is
	 * durable in IndexedDB, while the code that would release it (`recordFailure`) is not. A
	 * claim carrying somebody else's id is therefore abandoned by definition — no response
	 * can ever settle it — and `claim()` hands that op straight back out instead of waiting
	 * out `CLAIM_TIMEOUT_MS`. Not indexed and needs no Dexie version
	 * bump: `claim()` reads rows through a filter, never through an index on this field.
	 */
	claimed_by?: string | null;
	/**
	 * Who queued this op, stamped by `enqueue()` from the signed-in session. `claim()` only
	 * ever hands out the current person's ops, so another person's unsynced writes wait,
	 * intact, across a device handoff instead of being pushed under the wrong session and
	 * rejected. `null` for the rare op enqueued with no remembered session.
	 */
	person_id: string | null;
}

export interface MetaRow {
	key: string;
	value: unknown;
}

export const CURSOR_KEY = 'cursor';
export const AUTH_KEY = 'auth';
/** The sorted `string[]` of journal ids the mirror was last pruned against. */
export const REACHABLE_JOURNALS_KEY = 'reachable_journals';
/** The last `resync_rev` the server reported; echoed back as `resync_seen` on every pull. */
export const RESYNC_SEEN_KEY = 'resync_seen';

export type PendingUploadState = 'queued' | 'stuck';

/**
 * A recording the server has not confirmed yet. NOT the mirror: the substrate's "blobs never
 * in Dexie" rule is about caching server bytes; this is the outbox's sibling — the only copy
 * of something the person made — and the row is deleted the moment the server answers 201.
 */
export interface PendingUpload {
	/** The attachment id, client-minted (uuidv7); the server's idempotency key. */
	id: string;
	entry_id: string;
	person_id: string | null;
	blob: Blob;
	/** The queued file's mime: a recorder's, or `image/jpeg` for a prepared photo. */
	mime: string;
	/** e.g. `recording-2026-12-09.webm` or `photo-2026-12-10.jpg`. */
	filename: string;
	/** A recording's length; `null` for a photo. */
	duration_ms: number | null;
	/**
	 * A photo's pixel size after `photos/prepare.ts`. Optional because rows queued before photos
	 * existed lack them. Not indexed, so no `version()` bump: Dexie stores unindexed fields as-is.
	 */
	width?: number | null;
	height?: number | null;
	/** ISO timestamp. */
	created_at: string;
	state: PendingUploadState;
	attempts: number;
	/** Last HTTP status seen (0 = offline). */
	last_status: number | null;
}

/**
 * The mirror is disposable (docs/RESEARCH.md §2): iOS evicts script-writable storage, and a
 * Home-Screen PWA persists far better but is still not guaranteed. Everything here is
 * rebuildable from `/api/sync/pull {cursor: 0}`, so an eviction costs a re-pull and never a
 * memory. The outbox and `pendingUploads` are the exceptions — they hold writes and
 * recordings the server has not seen yet — which is why phase 4 asks for
 * `navigator.storage.persist()`.
 */
export class EvertoldDb extends Dexie {
	entries!: Table<MirrorEntry, string>;
	outbox!: Table<OutboxOp, number>;
	meta!: Table<MetaRow, string>;
	prompts!: Table<MirrorPrompt, string>;
	facts!: Table<MirrorFact, string>;
	journals!: Table<MirrorJournal, string>;
	reactions!: Table<MirrorReaction, string>;
	deferredPulls!: Table<DeferredPull, string>;
	pendingUploads!: Table<PendingUpload, string>;

	constructor(name = 'evertold') {
		super(name);
		this.version(1).stores({
			entries: 'id, journal_id, is_deleted, is_conflict, conflict_of_entry_id, created_at',
			// `&op_id` is unique: a retried push must never enqueue a second row for one op.
			// The compound index is what `enqueue` coalesces on.
			outbox: '++seq, &op_id, [entity+entity_id+action], entity_id',
			meta: 'key'
		});
		// Additive store — no upgrade function needed, and version(1) is left untouched.
		this.version(2).stores({
			prompts: 'id, journal_id, state, is_deleted, offered_at, position'
		});
		// Additive store, same reasoning as version(2): no upgrade function, earlier versions
		// left untouched.
		this.version(3).stores({
			facts: 'id, journal_id, role, relation, status, is_deleted'
		});
		// Additive store plus one additive index, same reasoning as version(2) and version(3):
		// no upgrade function, earlier versions left untouched. `prompts.author_person_id` is
		// what makes "questions I asked" an index lookup rather than a full-table scan once a
		// Viewer's mirror holds their own asks (phase 8 widened `pull`).
		this.version(4).stores({
			journals: 'id, journaler_person_id',
			prompts: 'id, journal_id, state, is_deleted, offered_at, position, author_person_id'
		});
		// No index change -- `claim()` filters by person in JS, same as it already does for
		// claim-hold. The upgrade stamps every pre-existing row from whoever this device
		// currently remembers being signed in as: the one person-scoping question a bare
		// `person_id: null` default can't answer, and the common case (a device that has not
		// yet changed hands) gets the right owner rather than an unclaimable orphan.
		this.version(5)
			.stores({})
			.upgrade(async (tx) => {
				const authRow = await tx.table('meta').get('auth');
				const personId = (authRow?.value as { person_id?: string } | undefined)?.person_id ?? null;
				await tx.table('outbox').toCollection().modify({ person_id: personId });
			});
		// Additive store, same reasoning as versions 2-4: no upgrade function, earlier versions
		// left untouched. The compound `[entry_id+person_id+emoji]` index is load-bearing rather
		// than an optimisation — it is how `toggleReaction` finds the row this person already
		// holds for a triple, and reusing that row's id across toggles is what lets the outbox
		// coalesce a tap-untap-tap into one op instead of a queue of alternating intents.
		this.version(6).stores({
			reactions: 'id, entry_id, person_id, is_deleted, [entry_id+person_id+emoji]'
		});
		// Additive index change, same reasoning as version(2) and version(3): earlier versions
		// are left untouched and no upgrade function is needed — Dexie re-indexes existing rows
		// against the new key path, and a row written before phase 1 simply has no `visibility`
		// to index, which is correct (it is not public).
		//
		// `[journal_id+visibility]` and `[about_entry_id+visibility]` are what phase 5's two
		// readers query on; without them, "the public questions on this story" would be a full
		// table scan on every render of a reading screen. `author_person_id` is carried forward
		// from version(4) unchanged -- `myAsks` (mirror.ts) still queries on it, and Dexie's
		// `.stores()` replaces a table's whole index list per version rather than adding to it.
		this.version(7).stores({
			prompts:
				'id, journal_id, state, is_deleted, offered_at, position, author_person_id, visibility, about_entry_id, [journal_id+visibility], [about_entry_id+visibility]'
		});
		// Additive store, same reasoning as version(2)-(4): no upgrade function needed, earlier
		// versions untouched. `entity_id` is indexed (not unique) so `flushDeferredPulls` can
		// look up every parked row for a batch of just-acked ids in one query.
		this.version(8).stores({
			deferredPulls: 'key, entity_id'
		});
		// Additive indexes only: no upgrade function,
		// earlier versions untouched, every existing index carried forward because `.stores()`
		// replaces a table's whole list. Dexie re-indexes existing rows on open.
		//
		// The `...+created_at+id` compounds are what let a newest-first list *walk* the index in
		// reverse instead of loading a whole store and sorting it: the key order is the server's
		// `created_at desc, id desc` (see `mirror.ts::newestFirstWalk`), so `limit()` can stop
		// after one screenful. `id` is spelled out rather than left to IndexedDB's implicit
		// primary-key tiebreak, so the order never rests on an engine getting that detail right.
		// `entries.rev` is the feed's unread query — only rows above the seen watermark are read.
		// `[journal_id+is_deleted+state]` narrows the pile and the offered prompt to the handful
		// of rows in those states, instead of every prompt a journal has ever answered.
		// `myAsks` now walks `[author_person_id+is_deleted+created_at+id]`, so version(7)'s note
		// that it "still queries on" `author_person_id` is history; that single-column index, like
		// `prompts.journal_id`, is kept rather than dropped in the same version that adds these.
		this.version(9).stores({
			entries:
				'id, journal_id, is_deleted, is_conflict, conflict_of_entry_id, created_at, rev, [journal_id+is_deleted+created_at+id], [is_deleted+created_at+id]',
			prompts:
				'id, journal_id, state, is_deleted, offered_at, position, author_person_id, visibility, about_entry_id, [journal_id+visibility], [about_entry_id+visibility], [journal_id+is_deleted+state], [author_person_id+is_deleted+created_at+id]',
			reactions:
				'id, entry_id, person_id, is_deleted, [entry_id+person_id+emoji], [is_deleted+created_at+id]'
		});
		// Additive store, same reasoning as versions 2-4: no upgrade function needed, earlier
		// versions untouched. Holds recordings the server has not confirmed yet.
		this.version(10).stores({
			pendingUploads: 'id, entry_id, person_id, state, created_at'
		});
		// Upgrade only, no schema change. Entries gained writer-only `audience_ids`/`person_ids`
		// (`api/entries.ts::Entry`), but rows already mirrored would only receive them when their
		// `rev` next moves, and a `custom` entry left without them opens its picker unticked. Resetting
		// the cursor makes the next pull restart from 0, the same path a server `resync` takes
		// (`engine.ts::drainPull`). `applyPull` parks rows that have pending outbox ops in
		// `deferredPulls`, so no unsynced draft is overwritten.
		this.version(11)
			.stores({})
			.upgrade(async (tx) => {
				await tx.table('meta').put({ key: CURSOR_KEY, value: 0 });
			});
		// Additive index, no upgrade function: `telling_group_id` links the answers to one shared
		// question (lib/tellings.ts). Null keys stay out of the index, which is what a lookup by a
		// known group wants. No cursor reset — no group existed before this version, so no mirrored
		// row is missing a value it should have. `.stores()` replaces the table's whole index list,
		// so version(9)'s entries indexes are restated verbatim.
		this.version(12).stores({
			entries:
				'id, journal_id, is_deleted, is_conflict, conflict_of_entry_id, created_at, rev, telling_group_id, [journal_id+is_deleted+created_at+id], [is_deleted+created_at+id]'
		});
	}
}

/** The app's single connection. Tests construct their own named instance instead. */
export const db = new EvertoldDb();

/** Wire row -> mirror row. The derived columns exist only to be indexable. */
export function toMirrorEntry(entry: Entry): MirrorEntry {
	return {
		...entry,
		is_deleted: entry.deleted_at === null ? 0 : 1,
		is_conflict: entry.conflict_of_entry_id === null ? 0 : 1
	};
}

/** Wire row -> mirror row, same reasoning as `toMirrorEntry`. */
export function toMirrorPrompt(prompt: Prompt): MirrorPrompt {
	return {
		...prompt,
		is_deleted: prompt.deleted_at === null ? 0 : 1
	};
}

/** Wire row -> mirror row, same reasoning as `toMirrorEntry`. */
export function toMirrorFact(fact: LifeFact): MirrorFact {
	return {
		...fact,
		is_deleted: fact.deleted_at === null ? 0 : 1
	};
}

/**
 * Wire row -> mirror row. A copy rather than the caller's object, for symmetry with the other
 * three converters; a journal needs no derived column because it has nothing nullable to index.
 */
export function toMirrorJournal(journal: Journal): MirrorJournal {
	return { ...journal };
}

/** Wire row -> mirror row, same reasoning as `toMirrorEntry`. */
export function toMirrorReaction(reaction: Reaction): MirrorReaction {
	return {
		...reaction,
		is_deleted: reaction.deleted_at === null ? 0 : 1
	};
}
