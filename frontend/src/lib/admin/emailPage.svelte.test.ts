import { fireEvent, render as mount, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import EmailPage from '../../routes/admin/email/+page.svelte';
import {
	fetchEmailStatus,
	listEmailJobs,
	retryEmailJob,
	type EmailJob,
	type EmailStatus
} from '#lib/api/adminEmail.ts';

/**
 * The Steward's `/admin/email` screen. Sits here rather than beside the route, mirroring
 * `factsPage.svelte.test.ts` and `importPage.svelte.test.ts`.
 */

vi.mock('$app/paths', () => import('#lib/testing/appPaths.ts').then((m) => m.appPaths()));
vi.mock('#lib/api/adminEmail.ts', () => ({
	fetchEmailStatus: vi.fn(),
	listEmailJobs: vi.fn(),
	retryEmailJob: vi.fn()
}));

function status(overrides: Partial<EmailStatus> = {}): EmailStatus {
	return {
		configured: true,
		dev_mailbox: false,
		pending: 0,
		dead: 0,
		sent_last_7_days: 0,
		...overrides
	};
}

function job(overrides: Partial<EmailJob> = {}): EmailJob {
	return {
		id: 'j1',
		person_id: 'p1',
		person_display_name: 'Grandma',
		to: 'grandma@example.com',
		kind: 'nudge',
		status: 'dead',
		attempts: 5,
		due_at: '2026-08-01T00:00:00Z',
		sent_at: null,
		error: 'boom',
		...overrides
	};
}

beforeEach(() => {
	vi.clearAllMocks();
});

describe('the email screen', () => {
	it('renders the not-configured banner and no table', async () => {
		vi.mocked(fetchEmailStatus).mockResolvedValue(status({ configured: false }));
		vi.mocked(listEmailJobs).mockResolvedValue([]);

		mount(EmailPage);

		await screen.findByTestId('email-status');
		expect(screen.queryByTestId('email-dead-row')).not.toBeInTheDocument();
		expect(screen.queryByTestId('email-empty')).not.toBeInTheDocument();
	});

	it('renders a retry button per dead letter', async () => {
		vi.mocked(fetchEmailStatus).mockResolvedValue(status({ dead: 2 }));
		vi.mocked(listEmailJobs).mockImplementation(async (filter) =>
			filter === 'dead' ? [job({ id: 'j1' }), job({ id: 'j2' })] : []
		);

		mount(EmailPage);

		const buttons = await screen.findAllByTestId('email-retry');
		expect(buttons).toHaveLength(2);
	});

	it('teaches on empty', async () => {
		vi.mocked(fetchEmailStatus).mockResolvedValue(status());
		vi.mocked(listEmailJobs).mockResolvedValue([]);

		mount(EmailPage);

		expect(await screen.findByTestId('email-empty')).toBeInTheDocument();
	});

	it('retrying a dead job calls retryEmailJob and refreshes the list', async () => {
		let deadJobs = [job()];
		vi.mocked(fetchEmailStatus).mockResolvedValue(status({ dead: 1 }));
		vi.mocked(listEmailJobs).mockImplementation(async (filter) =>
			filter === 'dead' ? deadJobs : []
		);
		vi.mocked(retryEmailJob).mockImplementation(async (jobId) => {
			deadJobs = [];
			return { ...job({ id: jobId }), status: 'pending', attempts: 0, error: null };
		});

		mount(EmailPage);
		await fireEvent.click(await screen.findByTestId('email-retry'));

		expect(retryEmailJob).toHaveBeenCalledWith('j1');
		await vi.waitFor(() => expect(screen.getByTestId('email-empty')).toBeInTheDocument());
	});
});

describe('retrying one of several failed emails', () => {
	it('retrying one email marks only its row', async () => {
		vi.mocked(fetchEmailStatus).mockResolvedValue(status({ dead: 2 }));
		vi.mocked(listEmailJobs).mockImplementation(async (filter) =>
			filter === 'dead' ? [job({ id: 'j1' }), job({ id: 'j2' })] : []
		);
		vi.mocked(retryEmailJob).mockReturnValue(new Promise(() => {}));
		mount(EmailPage);
		const [first, second] = await screen.findAllByTestId('email-retry');

		await fireEvent.click(first!);

		expect(first).toHaveAttribute('data-busy');
		expect(second).not.toHaveAttribute('data-busy');
	});
});
