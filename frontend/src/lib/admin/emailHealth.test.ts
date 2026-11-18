import { describe, expect, it } from 'vitest';
import { isRetryable, jobStatusLabel, summaryLine } from '#lib/admin/emailHealth.ts';
import type { EmailJob, EmailStatus } from '#lib/api/adminEmail.ts';

function job(overrides: Partial<EmailJob> = {}): EmailJob {
	return {
		id: 'j1',
		person_id: 'p1',
		person_display_name: 'Grandma',
		to: 'grandma@example.com',
		kind: 'nudge',
		status: 'pending',
		attempts: 0,
		due_at: '2026-08-01T00:00:00Z',
		sent_at: null,
		error: null,
		...overrides
	};
}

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

describe('jobStatusLabel', () => {
	it('names a dead job in plain language', () => {
		const label = jobStatusLabel(job({ status: 'dead', error: 'boom' }));

		expect(label.toLowerCase()).not.toContain('dead');
	});

	it('counts attempts on a retrying job', () => {
		const label = jobStatusLabel(job({ status: 'pending', attempts: 3 }));

		expect(label).toContain('3');
	});

	it('says a fresh pending job is waiting, not retrying', () => {
		const label = jobStatusLabel(job({ status: 'pending', attempts: 0 }));

		expect(label).toBe('Waiting to send');
	});

	it('names a job sent earlier today as sent today', () => {
		const now = new Date('2026-08-06T12:00:00Z');

		const label = jobStatusLabel(job({ status: 'sent', sent_at: '2026-08-06T08:00:00Z' }), now);

		expect(label).toBe('Sent today');
	});

	it('counts the days for an older sent job', () => {
		const now = new Date('2026-08-06T12:00:00Z');

		const label = jobStatusLabel(job({ status: 'sent', sent_at: '2026-08-01T08:00:00Z' }), now);

		expect(label).toContain('5');
	});
});

describe('summaryLine', () => {
	it('leads with not-configured', () => {
		const line = summaryLine(status({ configured: false }));

		expect(line.toLowerCase()).toContain('set up');
	});

	it('names the dev mailbox, distinguishable from the real-SMTP summary', () => {
		const devLine = summaryLine(status({ configured: true, dev_mailbox: true }));
		const realLine = summaryLine(status({ configured: true, dev_mailbox: false, pending: 1 }));

		expect(devLine).not.toBe(realLine);
		expect(devLine.toLowerCase()).toContain('test mailbox');
	});
});

describe('isRetryable', () => {
	it('is true only for dead', () => {
		expect(isRetryable(job({ status: 'dead' }))).toBe(true);
		expect(isRetryable(job({ status: 'pending' }))).toBe(false);
		expect(isRetryable(job({ status: 'sent' }))).toBe(false);
	});
});
