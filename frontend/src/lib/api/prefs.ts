import { request } from '#lib/api/client.ts';

/** Mirrors `NotificationPrefsOut` in backend/src/evertold/api/schemas/notifications.py. */
export interface NotificationPrefs {
	email: string | null;
	nudge: boolean;
	digest: boolean;
	answered: boolean;
	asked: boolean;
}

export function fetchMyPrefs(fetchFn?: typeof fetch): Promise<NotificationPrefs> {
	return request<NotificationPrefs>('/me/notifications', { fetchFn });
}

/** Set-only, like `patchPersonContact`: an omitted key leaves that toggle alone. */
export function saveMyPrefs(
	patch: Partial<Pick<NotificationPrefs, 'nudge' | 'digest' | 'answered' | 'asked'>>
): Promise<NotificationPrefs> {
	return request<NotificationPrefs>('/me/notifications', { method: 'PATCH', body: patch });
}
