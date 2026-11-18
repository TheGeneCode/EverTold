import { strings } from '#lib/strings.ts';

/** Thrown for any non-2xx response. `detail` is the backend's plain-language copy. */
export class ApiError extends Error {
	constructor(
		readonly status: number,
		readonly detail: string,
		readonly body: unknown = null
	) {
		super(detail);
		this.name = 'ApiError';
	}
}

export interface RequestOptions {
	method?: 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE';
	body?: unknown;
	fetchFn?: typeof fetch;
}

/** Reads a JSON body, tolerating an empty or malformed one. */
async function readBody(response: Response): Promise<unknown> {
	try {
		return await response.json();
	} catch {
		return null;
	}
}

function detailOf(body: unknown): string | null {
	if (typeof body === 'object' && body !== null && 'detail' in body) {
		const detail = (body as { detail: unknown }).detail;
		if (typeof detail === 'string' && detail.length > 0) return detail;
	}
	return null;
}

/**
 * Calls `/api{path}`. Cookies ride along same-origin, which is the whole auth story.
 *
 * Every failure — HTTP or network — arrives as an `ApiError`, so a caller has exactly one
 * error type to handle. Being offline is a status the page shows, never a dialog.
 */
export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
	const { method = 'GET', body, fetchFn = fetch } = options;

	let response: Response;
	try {
		response = await fetchFn(`/api${path}`, {
			method,
			credentials: 'same-origin',
			headers: body === undefined ? undefined : { 'content-type': 'application/json' },
			body: body === undefined ? undefined : JSON.stringify(body)
		});
	} catch {
		throw new ApiError(0, strings.errors.offline);
	}

	if (!response.ok) {
		const failed = await readBody(response);
		throw new ApiError(response.status, detailOf(failed) ?? strings.errors.generic, failed);
	}

	// 204 carries no body at all; parsing it would throw on an empty string.
	if (response.status === 204) return undefined as T;
	return (await readBody(response)) as T;
}
