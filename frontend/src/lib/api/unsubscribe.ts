import { request } from '#lib/api/client.ts';

/** The only unauthenticated write in the app — mirrors `unsubscribe.py::UnsubscribeIn/Out`. */
export function applyUnsubscribe(token: string, kind: string): Promise<{ ok: boolean }> {
	return request<{ ok: boolean }>('/unsubscribe', { method: 'POST', body: { token, kind } });
}
