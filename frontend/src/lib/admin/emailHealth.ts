import type { EmailJob, EmailStatus } from '#lib/api/adminEmail.ts';
import { daysSince } from '#lib/admin/people.ts';
import { strings } from '#lib/strings.ts';

/**
 * Pure presentation logic for the Steward's email screen: these functions choose which piece
 * of copy applies, they never author it. `now` is injectable so the tests need no clock
 * mocking, mirroring `#lib/admin/people.ts`'s split.
 */

export function jobStatusLabel(job: EmailJob, now: Date = new Date()): string {
	if (job.status === 'dead') return strings.admin.emailCouldNotSend;
	if (job.status === 'sent') {
		// `sent_at` is always set once `status` is 'sent' — the worker stamps both together
		// (`mail/queue.py::mark_sent`) — but a stray null still falls back to "today" rather
		// than crashing `daysSince` on a null date.
		const days = job.sent_at === null ? 0 : daysSince(job.sent_at, now);
		if (days <= 0) return strings.admin.emailSentToday;
		if (days === 1) return strings.admin.emailSentYesterday;
		return strings.admin.emailSentDaysAgo(days);
	}
	return job.attempts > 0 ? strings.admin.emailRetrying(job.attempts) : strings.admin.emailWaiting;
}

export function summaryLine(status: EmailStatus): string {
	if (!status.configured) return strings.admin.emailNotConfigured;
	if (status.dev_mailbox) return strings.admin.emailDevMailbox;
	return strings.admin.emailSummary(status.pending, status.dead, status.sent_last_7_days);
}

export function isRetryable(job: EmailJob): boolean {
	return job.status === 'dead';
}
