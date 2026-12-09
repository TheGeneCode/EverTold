import { requestForm } from '#lib/api/client.ts';

/** Mirrors `PersonMatch` in `backend/src/evertold/importer/people.py`. */
export type PersonMatch = 'by_id' | 'by_name' | 'ambiguous' | 'none';

/** Mirrors `PersonAction`. */
export type PersonAction = 'map' | 'create' | 'skip';

/** Mirrors `ImportCountsOut`. */
export interface ImportCounts {
	new: number;
	updated: number;
	identical: number;
	conflict: number;
}

/** Mirrors `ImportConflictOut`. */
export interface ImportConflict {
	collection: string;
	key: string;
	title: string | null;
	reason: string;
}

/** Mirrors `ImportPersonOut`. */
export interface ImportPerson {
	archive_person_id: string;
	display_name: string;
	match: PersonMatch;
	local_person_id: string | null;
	is_journaler: boolean;
	has_grant_in_archive: boolean;
	suggested_action: PersonAction;
	suggested_restore_grant: boolean;
	new_audiences: string[];
}

/** Mirrors `ImportPlanOut`. */
export interface ImportPlan {
	format_version: number;
	archive_instance_id: string;
	local_instance_id: string;
	same_lineage: boolean;
	journal_id: string;
	journal_title: string;
	journaler_display_name: string;
	generated_at: string;
	totals: ImportCounts;
	by_collection: Record<string, ImportCounts>;
	conflicts: ImportConflict[];
	replacements: ImportConflict[];
	people: ImportPerson[];
}

/** Mirrors `ImportDecisionIn`, submitted back with `/apply` as the `decisions` form field. */
export interface ImportDecision {
	archive_person_id: string;
	action: PersonAction;
	local_person_id: string | null;
	restore_grant: boolean;
}

/** Mirrors `ImportResultOut`. */
export interface ImportResult {
	applied: Record<string, ImportCounts>;
	totals: ImportCounts;
	conflict_copy_ids: string[];
	created_person_ids: string[];
	restored_grant_person_ids: string[];
	skipped_person_ids: string[];
	dropped_references: number;
	imported_blob_count: number;
	preserved_copy_ids: string[];
	withheld_memberships: number;
}

export function previewImport(file: File): Promise<ImportPlan> {
	const form = new FormData();
	form.append('file', file);
	return requestForm<ImportPlan>('/admin/import/preview', form);
}

/**
 * `decisions` rides as a JSON string in a form field, not a JSON body — the request is
 * multipart because of the file, and `ImportDecisionIn` is read server-side with
 * `Form()` + `TypeAdapter(list[ImportDecisionIn]).validate_json(...)`.
 */
export function applyImport(file: File, decisions: ImportDecision[]): Promise<ImportResult> {
	const form = new FormData();
	form.append('file', file);
	form.append('decisions', JSON.stringify(decisions));
	return requestForm<ImportResult>('/admin/import/apply', form);
}
