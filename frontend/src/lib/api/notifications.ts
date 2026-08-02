import { request } from '$lib/api/client';

/** Mirrors `NotificationOut` in backend/src/evertold/api/schemas.py. */
export interface Notification {
	id: string;
	kind: string;
	entry_id: string;
	entry_title: string | null;
	journal_id: string;
	journaler_display_name: string;
	prompt_id: string | null;
	created_at: string;
	read_at: string | null;
}

/**
 * The bell's contents. Online-only by design: a notification is a claim that something is
 * readable *right now*, and the server re-checks that on every call — caching the list would
 * be caching a permission decision.
 */
export function listNotifications(fetchFn?: typeof fetch): Promise<Notification[]> {
	return request<Notification[]>('/notifications', { fetchFn });
}

export function markNotificationRead(id: string): Promise<void> {
	return request<void>(`/notifications/${id}/read`, { method: 'POST' });
}

export function markAllNotificationsRead(): Promise<{ marked: number }> {
	return request<{ marked: number }>('/notifications/read-all', { method: 'POST' });
}
