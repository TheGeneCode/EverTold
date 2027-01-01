import type { PromptVisibility } from '#lib/api/prompts.ts';
import { db, type MirrorPrompt } from '#lib/sync/db.ts';
import { engine } from '#lib/sync/engine.ts';
import { uuidv7 } from '#lib/sync/ids.ts';
import { getMirrorPrompt, offeredPrompt, pilePrompts, putPrompt } from '#lib/sync/mirror.ts';
import { enqueue, localWrite } from '#lib/sync/outbox.ts';

/**
 * Every Journaler prompt read and write goes through here — the prompt half of
 * `entries.ts`. Reads are mirror-only; writes apply optimistically then queue an op on the
 * same durable outbox entries use, keyed `entity: 'prompt'` so the two never coalesce
 * together. Viewers write here too, through `askQuestion`, `editAsk`, and `setAskWithdrawn`.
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
	const updated = await localWrite(db, db.prompts, async () => {
		const current = await requirePrompt(promptId);
		const next: MirrorPrompt = { ...current, state: 'skipped' };
		await putPrompt(db, next);
		await enqueue(db, { entity: 'prompt', entity_id: promptId, action: 'skip', payload: {} });
		return next;
	});
	void engine.syncNow();
	return updated;
}

export async function snoozePrompt(promptId: string, untilIso: string): Promise<MirrorPrompt> {
	const updated = await localWrite(db, db.prompts, async () => {
		const current = await requirePrompt(promptId);
		const next: MirrorPrompt = { ...current, state: 'snoozed', snooze_until: untilIso };
		await putPrompt(db, next);
		await enqueue(db, {
			entity: 'prompt',
			entity_id: promptId,
			action: 'snooze',
			payload: { snooze_until: untilIso }
		});
		return next;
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
	const prompt = await localWrite(db, db.prompts, async () => {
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
			author_is_steward: false,
			state: 'pile',
			// A Journaler-composed question is never a Viewer's own ask, so it carries the
			// server's private default — only `askQuestion` ever mirrors `public`.
			visibility: 'private',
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
		await enqueue(db, {
			entity: 'prompt',
			entity_id: created.id,
			action: 'create',
			payload: { journal_id: journalId, text }
		});
		return created;
	});
	void engine.syncNow();
	return prompt;
}

/**
 * Ask a question — free-standing, or a follow-up about one entry.
 *
 * The Viewer twin of `composePrompt`, and deliberately a separate function rather than an
 * optional argument on it: `composePrompt` computes a pile position from the *journal's* pile,
 * which a Viewer does not mirror. A Viewer's optimistic row therefore carries `position: 0`
 * and lets the server's authoritative value arrive with the push ack — the position only
 * matters to the Journaler's ordering, and the asker never renders it.
 *
 * `source` is derived here exactly as the server derives it, so the optimistic row and the
 * row that comes back agree about what kind of question this is.
 *
 * One call per recipient: a question sent to several Journalers is several prompts, and the
 * caller mints one `tellingGroupId` and passes it to every call so the answers link up.
 */
export async function askQuestion(
	journalId: string,
	personId: string,
	text: string,
	aboutEntryId: string | null = null,
	visibility: PromptVisibility = 'public',
	tellingGroupId: string | null = null
): Promise<MirrorPrompt> {
	const nowIso = new Date().toISOString();
	const created: MirrorPrompt = {
		id: uuidv7(),
		journal_id: journalId,
		source: aboutEntryId === null ? 'custom' : 'followup',
		template_text: text,
		// No local render: a Viewer cannot read life facts, so the finished sentence is the
		// server's to produce. The push ack overwrites this with the rendered text.
		rendered_text: text,
		category: null,
		state: 'pile',
		// The value the server will confirm, so the mirror is right from the first keystroke,
		// offline included.
		visibility,
		snooze_until: null,
		offered_at: null,
		position: 0,
		about_entry_id: aboutEntryId,
		reservoir_prompt_id: null,
		parent_prompt_id: null,
		source_fact_id: null,
		telling_group_id: tellingGroupId,
		also_asked_names: null,
		author_person_id: personId,
		author_display_name: null,
		// A Viewer's own ask is never a Steward's `compose_custom` question.
		author_is_steward: false,
		render_context: {},
		created_at: nowIso,
		updated_at: nowIso,
		deleted_at: null,
		rev: 0,
		is_deleted: 0
	};
	await localWrite(db, db.prompts, async () => {
		await putPrompt(db, created);
		await enqueue(db, {
			entity: 'prompt',
			entity_id: created.id,
			action: 'create',
			payload: {
				journal_id: journalId,
				text,
				about_entry_id: aboutEntryId,
				visibility,
				telling_group_id: tellingGroupId
			}
		});
	});
	void engine.syncNow();
	return created;
}

/**
 * Reword a question this person asked. The server refuses it once answered
 * (prompts/authoring.py); a refused edit is corrected by the next pull, which carries the
 * answered row. `rendered_text` mirrors the typed words until the push ack brings the
 * server's render — same reasoning as `askQuestion`. Repeat edits coalesce (newest wins).
 */
export async function editAsk(promptId: string, text: string): Promise<MirrorPrompt> {
	const updated = await localWrite(db, db.prompts, async () => {
		const current = await requirePrompt(promptId);
		const next: MirrorPrompt = { ...current, template_text: text, rendered_text: text };
		await putPrompt(db, next);
		await enqueue(db, {
			entity: 'prompt',
			entity_id: promptId,
			action: 'update',
			payload: { text }
		});
		return next;
	});
	void engine.syncNow();
	return updated;
}

/**
 * Take a question back, or undo that. One verb carrying the desired state (the reaction `set`
 * pattern): the outbox coalesces same-action ops *in place*, so a withdraw/restore pair would
 * push remove → undo → remove as (withdraw, restore) and end up restored.
 *
 * Takes the row rather than an id: a pull may already have tombstoned a withdrawn question out
 * of the mirror by the time Undo is tapped, and the row the screen still holds puts it back.
 */
export async function setAskWithdrawn(
	prompt: MirrorPrompt,
	withdrawn: boolean
): Promise<MirrorPrompt> {
	const updated: MirrorPrompt = {
		...prompt,
		deleted_at: withdrawn ? new Date().toISOString() : null,
		is_deleted: withdrawn ? 1 : 0
	};
	await localWrite(db, db.prompts, async () => {
		await putPrompt(db, updated);
		await enqueue(db, {
			entity: 'prompt',
			entity_id: prompt.id,
			action: 'withdraw',
			payload: { withdrawn }
		});
	});
	void engine.syncNow();
	return updated;
}

export async function reorderPrompt(promptId: string, position: number): Promise<MirrorPrompt> {
	const updated = await localWrite(db, db.prompts, async () => {
		const current = await requirePrompt(promptId);
		const next: MirrorPrompt = { ...current, position };
		await putPrompt(db, next);
		await enqueue(db, {
			entity: 'prompt',
			entity_id: promptId,
			action: 'reorder',
			payload: { position }
		});
		return next;
	});
	void engine.syncNow();
	return updated;
}

export async function retirePrompt(promptId: string): Promise<MirrorPrompt> {
	const updated = await localWrite(db, db.prompts, async () => {
		const current = await requirePrompt(promptId);
		const next: MirrorPrompt = {
			...current,
			is_deleted: 1,
			deleted_at: new Date().toISOString()
		};
		await putPrompt(db, next);
		await enqueue(db, { entity: 'prompt', entity_id: promptId, action: 'retire', payload: {} });
		return next;
	});
	void engine.syncNow();
	return updated;
}
