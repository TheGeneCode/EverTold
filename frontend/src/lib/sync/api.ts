import { request } from '#lib/api/client.ts';
import type { Entry } from '#lib/api/entries.ts';
import type { LifeFact } from '#lib/api/facts.ts';
import type { Prompt } from '#lib/api/prompts.ts';
import type { Reaction } from '#lib/api/reactions.ts';
import type { OutboxOp } from '#lib/sync/db.ts';
import type { PullResponse } from '#lib/sync/mirror.ts';

export type OpStatus = 'applied' | 'duplicate' | 'conflict' | 'rejected';

/** Mirrors `SyncOpResult` in backend/src/evertold/api/schemas/sync.py. */
export interface OpResult {
	op_id: string;
	status: OpStatus;
	/**
	 * Exactly one of `entry`/`prompt`/`fact`/`reaction` is set, matching the op's `entity` —
	 * except `reaction`, which is also null on an applied `clear` that had nothing to clear.
	 */
	entry: Entry | null;
	conflict_entry: Entry | null;
	prompt: Prompt | null;
	fact: LifeFact | null;
	reaction: Reaction | null;
	detail: string | null;
}

export function syncPull(cursor: number, resyncSeen = 0, limit = 200): Promise<PullResponse> {
	// `resync_ok`: this client can restart from cursor 0, see `engine.ts::drainPull`.
	// `resync_seen`: the last marker we were told about, so a restart sweep is not resynced again.
	return request<PullResponse>('/sync/pull', {
		method: 'POST',
		body: { cursor, limit, resync_ok: true, resync_seen: resyncSeen }
	});
}

export function syncPush(ops: OutboxOp[]): Promise<{ results: OpResult[] }> {
	return request<{ results: OpResult[] }>('/sync/push', {
		method: 'POST',
		// `seq`, `attempts`, `claimed_at` and `claimed_by` are local bookkeeping; sending them
		// would fail the envelope's validation.
		body: {
			ops: ops.map((op) => ({
				op_id: op.op_id,
				entity: op.entity,
				action: op.action,
				entity_id: op.entity_id,
				payload: op.payload,
				base_rev: op.base_rev
			}))
		}
	});
}
