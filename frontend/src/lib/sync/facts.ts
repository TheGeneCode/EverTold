import type { LifeFactInput } from '#lib/api/facts.ts';
import { db, type MirrorFact } from '#lib/sync/db.ts';
import { engine } from '#lib/sync/engine.ts';
import { uuidv7 } from '#lib/sync/ids.ts';
import { confirmedFacts, getMirrorFact, listMirrorFacts, putFact } from '#lib/sync/mirror.ts';
import { enqueue, localWrite } from '#lib/sync/outbox.ts';

/**
 * Every Journaler life-fact read and write goes through here — the fact half of `prompts.ts`.
 * Reads are mirror-only; writes apply optimistically then queue an op on the same durable
 * outbox entries and prompts use, keyed `entity: 'fact'` so the three never coalesce together.
 *
 * A guided-form answer typed offline ("When were you born?" -> 1942) is a local unsynced draft
 * CLAUDE.md forbids losing, so it lands in the mirror and the outbox before any network call.
 */
export function listFacts(journalId: string): Promise<MirrorFact[]> {
	return listMirrorFacts(db, journalId);
}

/** The facts that may personalize a prompt — live and confirmed. Phase 7's preview input. */
export function listConfirmedFacts(journalId: string): Promise<MirrorFact[]> {
	return confirmedFacts(db, journalId);
}

export function getFact(factId: string): Promise<MirrorFact | undefined> {
	return getMirrorFact(db, factId);
}

async function requireFact(factId: string): Promise<MirrorFact> {
	const current = await getMirrorFact(db, factId);
	if (current === undefined) throw new Error(`Fact ${factId} is not in the mirror`);
	return current;
}

/**
 * Record or correct one of the Journaler's facts. A brand-new fact mints a `uuidv7` and
 * queues a `create`; an edit of an existing one queues an `update`.
 *
 * The mirror read (does this id exist?) and the mirror write happen inside one `readwrite`
 * transaction, exactly as `composePrompt` does: IndexedDB serializes overlapping readwrite
 * transactions on the same store, so two rapid saves of the same fact cannot both mint a row.
 */
export async function saveFact(
	journalId: string,
	input: LifeFactInput,
	factId?: string
): Promise<MirrorFact> {
	const nowIso = new Date().toISOString();
	const fact = await localWrite(db, db.facts, async () => {
		const existing = factId === undefined ? undefined : await getMirrorFact(db, factId);
		const id = existing?.id ?? factId ?? uuidv7();
		const merged: MirrorFact = {
			id,
			journal_id: journalId,
			kind: input.kind,
			role: input.role ?? null,
			relation: input.relation ?? null,
			name: input.name,
			birth_year: input.birth_year ?? null,
			death_year: input.death_year ?? null,
			start_year: input.start_year ?? null,
			end_year: input.end_year ?? null,
			details: input.details ?? {},
			status: existing?.status ?? 'confirmed',
			suggested_by_person_id: existing?.suggested_by_person_id ?? null,
			created_at: existing?.created_at ?? nowIso,
			updated_at: nowIso,
			deleted_at: existing?.deleted_at ?? null,
			rev: existing?.rev ?? 0,
			is_deleted: existing?.deleted_at != null ? 1 : 0
		};
		await putFact(db, merged);
		const isCreate = existing === undefined;
		await enqueue(db, {
			entity: 'fact',
			entity_id: id,
			action: isCreate ? 'create' : 'update',
			payload: isCreate ? { journal_id: journalId, ...factPayload(input) } : factPayload(input)
		});
		return merged;
	});
	void engine.syncNow();
	return fact;
}

/** The wire fields a create/update op carries. `null`s are omitted only where absent. */
function factPayload(input: LifeFactInput): Record<string, unknown> {
	return {
		kind: input.kind,
		name: input.name,
		role: input.role ?? null,
		relation: input.relation ?? null,
		birth_year: input.birth_year ?? null,
		death_year: input.death_year ?? null,
		start_year: input.start_year ?? null,
		end_year: input.end_year ?? null,
		details: input.details ?? {}
	};
}

export async function trashFact(factId: string): Promise<MirrorFact> {
	const updated = await localWrite(db, db.facts, async () => {
		const current = await requireFact(factId);
		const next: MirrorFact = {
			...current,
			is_deleted: 1,
			deleted_at: new Date().toISOString()
		};
		await putFact(db, next);
		await enqueue(db, { entity: 'fact', entity_id: factId, action: 'trash', payload: {} });
		return next;
	});
	void engine.syncNow();
	return updated;
}

export async function restoreFact(factId: string): Promise<MirrorFact> {
	const updated = await localWrite(db, db.facts, async () => {
		const current = await requireFact(factId);
		const next: MirrorFact = { ...current, is_deleted: 0, deleted_at: null };
		await putFact(db, next);
		await enqueue(db, { entity: 'fact', entity_id: factId, action: 'restore', payload: {} });
		return next;
	});
	void engine.syncNow();
	return updated;
}

export async function confirmFact(factId: string): Promise<MirrorFact> {
	const updated = await localWrite(db, db.facts, async () => {
		const current = await requireFact(factId);
		const next: MirrorFact = { ...current, status: 'confirmed' };
		await putFact(db, next);
		await enqueue(db, { entity: 'fact', entity_id: factId, action: 'confirm', payload: {} });
		return next;
	});
	void engine.syncNow();
	return updated;
}
