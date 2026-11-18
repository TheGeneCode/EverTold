import { request } from '#lib/api/client.ts';
import type { AdminPerson } from '#lib/api/admin.ts';

/** Mirrors `EmailJobOut`. */
export interface EmailJob {
	id: string;
	person_id: string;
	person_display_name: string;
	to: string | null;
	kind: string;
	status: string;
	attempts: number;
	due_at: string;
	sent_at: string | null;
	error: string | null;
}

/** Mirrors `EmailStatusOut`. */
export interface EmailStatus {
	configured: boolean;
	dev_mailbox: boolean;
	pending: number;
	dead: number;
	sent_last_7_days: number;
}

/** Mirrors `LinkSendOut`. Deliberately carries no url — see the schema's own docstring. */
export interface LinkSendResult {
	queued: boolean;
	to: string;
	link_state: 'active' | 'used' | 'expired';
}

export function sendLinkByEmail(
	personId: string,
	purpose: 'claim' | 'invite'
): Promise<LinkSendResult> {
	return request<LinkSendResult>(`/admin/people/${personId}/links/send`, {
		method: 'POST',
		body: { purpose }
	});
}

export function listEmailJobs(statusFilter?: 'dead', fetchFn?: typeof fetch): Promise<EmailJob[]> {
	const query = statusFilter ? `?status_filter=${statusFilter}` : '';
	return request<EmailJob[]>(`/admin/email/jobs${query}`, { fetchFn });
}

export function retryEmailJob(jobId: string): Promise<EmailJob> {
	return request<EmailJob>(`/admin/email/jobs/${jobId}/retry`, { method: 'POST' });
}

export function fetchEmailStatus(fetchFn?: typeof fetch): Promise<EmailStatus> {
	return request<EmailStatus>('/admin/email/status', { fetchFn });
}

export function patchPersonContact(
	personId: string,
	patch: { email?: string | null; nudge?: boolean; digest?: boolean; answered?: boolean }
): Promise<AdminPerson> {
	return request<AdminPerson>(`/admin/people/${personId}/contact`, {
		method: 'PATCH',
		body: patch
	});
}
