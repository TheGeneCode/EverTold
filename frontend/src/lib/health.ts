import { strings } from '#lib/strings.ts';

/** Mirrors `DatabaseHealth` in backend/src/evertold/api/health.py. */
export interface DatabaseHealth {
	connected: boolean;
	journal_mode: string;
	/** Applied Alembic revision, or null when the database has never been migrated. */
	schema_revision: string | null;
}

/** Mirrors `HealthReport` in backend/src/evertold/api/health.py. */
export interface HealthReport {
	status: string;
	version: string;
	database: DatabaseHealth;
}

export interface HealthView {
	headline: string;
	detail: string;
	ok: boolean;
}

/** Pure presentation logic: turns a raw health report into display copy. */
export function describeHealth(report: HealthReport): HealthView {
	const walActive = report.database.connected && report.database.journal_mode === 'wal';
	const base = walActive ? strings.health.databaseOk : strings.health.databaseWarn;
	const revision = report.database.schema_revision;
	return {
		headline: strings.health.connected(report.version),
		detail: revision ? `${base} ${strings.health.schemaRevision(revision)}` : base,
		ok: report.status === 'ok' && walActive
	};
}

/** Fetches `/api/health`; `fetchFn` is injectable so tests need no network. */
export async function fetchHealth(fetchFn: typeof fetch = fetch): Promise<HealthReport> {
	const response = await fetchFn('/api/health');
	if (!response.ok) {
		throw new Error(`health request failed: ${response.status}`);
	}
	return (await response.json()) as HealthReport;
}
