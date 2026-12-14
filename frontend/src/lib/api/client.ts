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
 * The one place a network or HTTP failure becomes the copy a person sees. `request` and
 * `requestForm` only differ in how they build `init`; everything after the fetch lives here
 * so a new status mapping cannot reach one path and miss the other.
 *
 * Every failure — HTTP or network — arrives as an `ApiError`, so a caller has exactly one
 * error type to handle. Being offline is a status the page shows, never a dialog.
 */
async function send<T>(path: string, init: RequestInit, fetchFn: typeof fetch): Promise<T> {
	let response: Response;
	try {
		response = await fetchFn(`/api${path}`, { ...init, credentials: 'same-origin' });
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

/** Calls `/api{path}` with a JSON body. Cookies ride along same-origin — the whole auth story. */
export function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
	const { method = 'GET', body, fetchFn = fetch } = options;
	return send<T>(
		path,
		{
			method,
			headers: body === undefined ? undefined : { 'content-type': 'application/json' },
			body: body === undefined ? undefined : JSON.stringify(body)
		},
		fetchFn
	);
}

/**
 * Calls `/api{path}` with a `FormData` body — the multipart sibling of `request`.
 *
 * Deliberately sets **no** `content-type` header: the browser must generate one itself so the
 * multipart boundary is included, and a hand-set header here breaks the upload with a
 * confusing 422 rather than the plain error every other failure in this app produces.
 */
export function requestForm<T>(
	path: string,
	form: FormData,
	fetchFn: typeof fetch = fetch
): Promise<T> {
	return send<T>(path, { method: 'POST', body: form }, fetchFn);
}
