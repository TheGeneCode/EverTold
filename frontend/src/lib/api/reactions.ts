import { request } from '#lib/api/client.ts';

/** Mirrors `ReactionOut` in backend/src/evertold/api/schemas/reactions.py. */
export interface Reaction {
	id: string;
	entry_id: string;
	person_id: string;
	person_display_name: string | null;
	emoji: string;
	/**
	 * What the emoji is called, in words — "a heart". Server-derived and carried on the wire
	 * because the client has no Unicode name table and must render the sentence offline.
	 * Null for a sequence nobody can name; the copy layer says "something".
	 */
	label: string | null;
	rev: number;
	created_at: string;
	updated_at: string;
	deleted_at: string | null;
}

/** Leave an emoji on a memory, or take it back. Null means there was nothing to take back. */
export function setReaction(entryId: string, emoji: string, on = true): Promise<Reaction | null> {
	return request<Reaction | null>(`/entries/${entryId}/reactions`, {
		method: 'POST',
		body: { emoji, on }
	});
}

/** Every live reaction on one memory, oldest first. */
export function listReactions(entryId: string, fetchFn?: typeof fetch): Promise<Reaction[]> {
	return request<Reaction[]>(`/entries/${entryId}/reactions`, { fetchFn });
}
