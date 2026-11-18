import { request } from '#lib/api/client.ts';
import type { Page } from '#lib/api/page.ts';

/** Mirrors `NotificationOut` in backend/src/evertold/api/schemas/notifications.py. */
export interface Notification {
	id: string;
	kind: string;
	journal_id: string;
	journaler_display_name: string;
	created_at: string;
	read_at: string | null;
	/** `answered` rows only — a question has no entry, which is why it needs telling. */
	entry_id: string | null;
	entry_title: string | null;
	prompt_id: string | null;
	/** `asked` rows only. */
	prompt_text: string | null;
	asker_display_name: string | null;
}

/**
 * The bell's contents. Online-only by design: a notification is a claim that something is
 * readable *right now*, and the server re-checks that on every call — caching the list would
 * be caching a permission decision.
 */
export function listNotifications(fetchFn?: typeof fetch): Promise<Page<Notification>> {
	return request<Page<Notification>>('/notifications', { fetchFn });
}

export function markNotificationRead(id: string): Promise<void> {
	return request<void>(`/notifications/${id}/read`, { method: 'POST' });
}

export function markAllNotificationsRead(): Promise<{ marked: number }> {
	return request<{ marked: number }>('/notifications/read-all', { method: 'POST' });
}
