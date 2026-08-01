import { db, type MirrorPrompt } from '$lib/sync/db';
import { engine } from '$lib/sync/engine';
import { uuidv7 } from '$lib/sync/ids';
import { getMirrorPrompt, offeredPrompt, pilePrompts, putPrompt } from '$lib/sync/mirror';
import { enqueue } from '$lib/sync/outbox';

/**
 * Every Journaler prompt read and write goes through here — the prompt half of
 * `entries.ts`. Reads are mirror-only; writes apply optimistically then queue an op on the
 * same durable outbox entries use, keyed `entity: 'prompt'` so the two never coalesce
 * together.
 *
 * `answerPrompt` is deliberately absent: answering mints an *entry* carrying
 * `answered_prompt_id` (phase 6 threads it through `createEntry`), and the server marks the
 * prompt from that op. The client optimistically flips the mirror prompt to `state=answered`
 * at that same call site, not here.
 */
export function listPile(journalId: string): Promise<MirrorPrompt[]> {
	return pilePrompts(db, journalId);
}

export function getOffered(journalId: string): Promise<MirrorPrompt | undefined> {
	return offeredPrompt(db, journalId);
}

export function getPrompt(promptId: string): Promise<MirrorPrompt | undefined> {
	return getMirrorPrompt(db, promptId);
}

async function requirePrompt(promptId: string): Promise<MirrorPrompt> {
	const current = await getMirrorPrompt(db, promptId);
	if (current === undefined) throw new Error(`Prompt ${promptId} is not in the mirror`);
	return current;
}

/**
 * Optimistically mark a prompt answered with no outbox op: the entry's own `create` op is
 * what carries the truth to the server (per phase 4, the server marks the prompt from that
 * op), so this only needs to stop Home from offering it again before the next sync.
 */
export async function markAnswered(promptId: string): Promise<MirrorPrompt> {
	const current = await requirePrompt(promptId);
	const updated: MirrorPrompt = { ...current, state: 'answered' };
	await putPrompt(db, updated);
	return updated;
}

export async function skipPrompt(promptId: string): Promise<MirrorPrompt> {
	const current = await requirePrompt(promptId);
	const updated: MirrorPrompt = { ...current, state: 'skipped' };
	await putPrompt(db, updated);
	await enqueue(db, { entity: 'prompt', entity_id: promptId, action: 'skip', payload: {} });
	void engine.syncNow();
	return updated;
}

export async function snoozePrompt(promptId: string, untilIso: string): Promise<MirrorPrompt> {
	const current = await requirePrompt(promptId);
	const updated: MirrorPrompt = { ...current, state: 'snoozed', snooze_until: untilIso };
	await putPrompt(db, updated);
	await enqueue(db, {
		entity: 'prompt',
		entity_id: promptId,
		action: 'snooze',
		payload: { snooze_until: untilIso }
	});
	void engine.syncNow();
	return updated;
}

/**
 * Mint a custom question locally. Position lands one past the highest custom position in
 * the pile, mirroring `prompts.service.compose_custom`'s "add to the bottom" rule.
 *
 * The position read and the mirror write happen inside one `readwrite` transaction: IndexedDB
 * serializes overlapping readwrite transactions on the same store, so two `composePrompt`
 * calls racing (a double-tap, two tabs) can no longer both read the same snapshot and land on
 * the same position.
 */
export async function composePrompt(journalId: string, text: string): Promise<MirrorPrompt> {
	const prompt = await db.transaction('rw', db.prompts, async () => {
		const pile = await pilePrompts(db, journalId);
		const customPositions = pile.filter((p) => p.source === 'custom').map((p) => p.position);
		const position = customPositions.length === 0 ? 0 : Math.max(...customPositions) + 1;
		const nowIso = new Date().toISOString();
		const created: MirrorPrompt = {
			id: uuidv7(),
			journal_id: journalId,
			source: 'custom',
			template_text: text,
			rendered_text: text,
			category: null,
			// The server sets the author to the composing Journaler and fills the display name on
			// the next pull; the optimistic row carries no attribution rather than guessing it.
			author_person_id: null,
			author_display_name: null,
			state: 'pile',
			snooze_until: null,
			offered_at: null,
			position,
			about_entry_id: null,
			reservoir_prompt_id: null,
			// A locally composed question is never a fan-out child: fan-out is online-only
			// (see `api/prompts.ts`), so there is no parent, no source fact, and nothing was
			// rendered against life facts on this device.
			parent_prompt_id: null,
			source_fact_id: null,
			render_context: {},
			created_at: nowIso,
			updated_at: nowIso,
			deleted_at: null,
			rev: 0,
			is_deleted: 0
		};
		await putPrompt(db, created);
		return created;
	});
	await enqueue(db, {
		entity: 'prompt',
		entity_id: prompt.id,
		action: 'create',
		payload: { journal_id: journalId, text }
	});
	void engine.syncNow();
	return prompt;
}

export async function reorderPrompt(promptId: string, position: number): Promise<MirrorPrompt> {
	const current = await requirePrompt(promptId);
	const updated: MirrorPrompt = { ...current, position };
	await putPrompt(db, updated);
	await enqueue(db, {
		entity: 'prompt',
		entity_id: promptId,
		action: 'reorder',
		payload: { position }
	});
	void engine.syncNow();
	return updated;
}

export async function retirePrompt(promptId: string): Promise<MirrorPrompt> {
	const current = await requirePrompt(promptId);
	const updated: MirrorPrompt = {
		...current,
		is_deleted: 1,
		deleted_at: new Date().toISOString()
	};
	await putPrompt(db, updated);
	await enqueue(db, { entity: 'prompt', entity_id: promptId, action: 'retire', payload: {} });
	void engine.syncNow();
	return updated;
}
