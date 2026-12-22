import { request } from '#lib/api/client.ts';

export type PromptSource = 'reservoir' | 'custom' | 'followup';
// `template` is phase 5's fan-out parent state; modelled here first so the client never
// pulls an unmodelled state before that phase's server value lands.
export type PromptState = 'pile' | 'offered' | 'answered' | 'skipped' | 'snoozed' | 'template';
/** Mirrors `PromptVisibility` in backend/src/evertold/models/prompt.py. */
export type PromptVisibility = 'public' | 'private';

/** Mirrors `PromptOut` in backend/src/evertold/api/schemas/prompts.py. */
export interface Prompt {
	id: string;
	journal_id: string;
	source: PromptSource;
	template_text: string;
	rendered_text: string;
	category: string | null;
	/** Who asked. Null for a reservoir draw. The Journaler's pile renders "From Ruth" from this. */
	author_person_id: string | null;
	author_display_name: string | null;
	/** Whether the asker is a Steward, not a family member -- see `journaler/answerAudience.ts`. */
	author_is_steward: boolean;
	state: PromptState;
	/**
	 * Who else may see this question. `private` is the server's column default, so every
	 * reservoir draw and every Journaler- or Steward-composed question carries it; only a
	 * Viewer's own ask is ever `public`. Write-once — no client op changes it.
	 */
	visibility: PromptVisibility;
	snooze_until: string | null;
	offered_at: string | null;
	position: number;
	about_entry_id: string | null;
	reservoir_prompt_id: string | null;
	/** The `template` row a fan-out child was expanded from; null for every other prompt. */
	parent_prompt_id: string | null;
	/** The life fact a fan-out child is *about*; null for every other prompt. */
	source_fact_id: string | null;
	/** Shared-question link (server-set). See lib/tellings.ts. */
	telling_group_id?: string | null;
	/**
	 * Other Journalers this question also went to. Present only for the journal's writer;
	 * `null`/absent means not disclosed.
	 */
	also_asked_names?: string[] | null;
	/** Frozen render provenance: `{ fact_ids, missing, era?, engine }`. `{}` before phase 5. */
	render_context: Record<string, unknown>;
	created_at: string;
	updated_at: string;
	deleted_at: string | null;
	rev: number;
}

/** One concrete question a fan-out would queue. Mirrors `FanoutInstanceOut`. */
export interface FanoutInstance {
	fact_id: string;
	fact_name: string;
	text: string;
}

/**
 * What composing a template would do, before anything lands in the pile. Mirrors
 * `PromptPreviewOut`.
 *
 * `count` is what the composer renders as "This will become 4 questions". When `is_fanout` is
 * false the template is an ordinary one-question compose and `rendered_text` carries it.
 */
export interface PromptPreview {
	is_fanout: boolean;
	relation: string | null;
	count: number;
	instances: FanoutInstance[];
	resolved: boolean;
	missing: string[];
	rendered_text: string;
}

/** Mirrors `FanoutComposeOut`. `parent` is null when the template was not a fan-out. */
export interface FanoutComposeResult {
	parent: Prompt | null;
	prompts: Prompt[];
}

export function getToday(journalId: string): Promise<Prompt | null> {
	return request<Prompt | null>(`/journals/${journalId}/prompts/today`);
}

export function drawPrompt(journalId: string, shuffle = false): Promise<Prompt> {
	return request<Prompt>(`/journals/${journalId}/prompts/draw`, {
		method: 'POST',
		body: { shuffle }
	});
}

/**
 * Preview what a template would queue. Writes nothing server-side, so this is safe to call
 * behind a keystroke debounce.
 *
 * Online-only by design, like `composeFanout` — a fan-out expands against the journal's
 * life facts as they stand right now, which is not a decision a client mirror can make.
 */
export function previewPrompt(journalId: string, templateText: string): Promise<PromptPreview> {
	return request<PromptPreview>(`/journals/${journalId}/prompts/preview`, {
		method: 'POST',
		body: { template_text: templateText }
	});
}

/** Queue the questions the preview described — all of them, or none. Online-only. */
export function composeFanout(
	journalId: string,
	templateText: string
): Promise<FanoutComposeResult> {
	return request<FanoutComposeResult>(`/journals/${journalId}/prompts/fanout`, {
		method: 'POST',
		body: { template_text: templateText }
	});
}
