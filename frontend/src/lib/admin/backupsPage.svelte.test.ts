import { render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import BackupsPage from '../../routes/admin/backups/+page.svelte';
import { getBackupStatus, type BackupStatus, type BackupTarget } from '#lib/api/adminBackups.ts';
import { ApiError } from '#lib/api/client.ts';
import { strings } from '#lib/strings.ts';

/**
 * The Steward's `/admin/backups` screen. Sits here rather than beside the route, mirroring
 * `factsPage.svelte.test.ts` and `emailPage.svelte.test.ts`.
 */

vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/api/adminBackups.ts', () => ({
	getBackupStatus: vi.fn()
}));

function target(overrides: Partial<BackupTarget> = {}): BackupTarget {
	return {
		target: 'restic',
		staleness: 'fresh',
		ok: true,
		finished_at: '2026-08-01T12:00:00Z',
		age_seconds: 300,
		threshold_seconds: 3600,
		repository: null,
		error: null,
		...overrides
	};
}

function status(overrides: Partial<BackupStatus> = {}): BackupStatus {
	return {
		targets: [target({ target: 'litestream' }), target({ target: 'restic' })],
		overall: 'fresh',
		...overrides
	};
}

beforeEach(() => {
	vi.clearAllMocks();
});

describe('the backups screen', () => {
	it('renders the alarm banner when a target is missing', async () => {
		vi.mocked(getBackupStatus).mockResolvedValue(
			status({
				overall: 'missing',
				targets: [
					target({ target: 'litestream', staleness: 'fresh' }),
					target({ target: 'restic', staleness: 'missing' })
				]
			})
		);

		mount(BackupsPage);

		const alarmSection = await screen.findByTestId('backup-alarm');
		expect(alarmSection).toBeInTheDocument();
		expect(await screen.findByTestId('backup-remedy')).toBeInTheDocument();
	});

	it('renders no banner when healthy', async () => {
		vi.mocked(getBackupStatus).mockResolvedValue(status({ overall: 'fresh' }));

		mount(BackupsPage);

		await screen.findByTestId('backup-healthy');
		expect(screen.queryByTestId('backup-alarm')).not.toBeInTheDocument();
	});

	it('renders target cards for each backup', async () => {
		vi.mocked(getBackupStatus).mockResolvedValue(status());

		mount(BackupsPage);

		const targets = await screen.findAllByTestId('backup-target');
		expect(targets).toHaveLength(2);
	});

	it('shows the error field when present', async () => {
		vi.mocked(getBackupStatus).mockResolvedValue(
			status({
				targets: [
					target({ target: 'litestream', error: 'connection refused' }),
					target({ target: 'restic' })
				]
			})
		);

		mount(BackupsPage);

		const errorEl = await screen.findByTestId('backup-error');
		expect(errorEl).toHaveTextContent('connection refused');
	});

	it('shows the API error kindly', async () => {
		const error = new ApiError(500, 'The backup service is down');
		vi.mocked(getBackupStatus).mockRejectedValue(error);

		mount(BackupsPage);

		const errorEl = await screen.findByTestId('admin-error');
		expect(errorEl).toHaveTextContent('The backup service is down');
	});

	it('falls back to generic error copy on unknown error', async () => {
		vi.mocked(getBackupStatus).mockRejectedValue(new Error('Network error'));

		mount(BackupsPage);

		const errorEl = await screen.findByTestId('admin-error');
		expect(errorEl).toHaveTextContent(strings.errors.generic);
	});

	it('renders a quiet healthy line when fresh', async () => {
		vi.mocked(getBackupStatus).mockResolvedValue(status({ overall: 'fresh' }));

		mount(BackupsPage);

		expect(await screen.findByTestId('backup-healthy')).toBeInTheDocument();
		expect(screen.queryByTestId('backup-alarm')).not.toBeInTheDocument();
	});
});
