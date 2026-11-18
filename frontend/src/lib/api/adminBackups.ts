import { request } from '#lib/api/client.ts';

/** Mirrors `Staleness`. */
export type BackupStaleness = 'fresh' | 'late' | 'stale' | 'missing';

/** Mirrors `BackupTargetOut`. */
export interface BackupTarget {
	target: string;
	staleness: BackupStaleness;
	ok: boolean;
	finished_at: string | null;
	age_seconds: number | null;
	threshold_seconds: number;
	repository: string | null;
	error: string | null;
}

/** Mirrors `BackupStatusOut`. */
export interface BackupStatus {
	targets: BackupTarget[];
	overall: BackupStaleness;
}

export function getBackupStatus(fetchFn?: typeof fetch): Promise<BackupStatus> {
	return request<BackupStatus>('/admin/backups/status', { fetchFn });
}
