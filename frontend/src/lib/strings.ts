// All user-facing copy lives here (CLAUDE.md frontend standards; eases future i18n).
export const strings = {
	appName: 'Evertold',
	health: {
		loading: 'Checking the connection…',
		connected: (version: string) => `Connected — Evertold v${version}`,
		databaseOk: 'Your memories are stored safely.',
		databaseWarn: 'The database is reachable but not in its safest mode.',
		schemaRevision: (revision: string) => `Schema ${revision}.`,
		error: 'We could not reach Evertold right now. Please try again in a moment.',
		placeholderAction: 'Placeholder action'
	}
} as const;
