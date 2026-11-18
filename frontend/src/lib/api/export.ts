import { ApiError } from '#lib/api/client.ts';
import { strings } from '#lib/strings.ts';

export interface ExportSelection {
	entryIds?: string[];
	occurredFrom?: string; // YYYY-MM-DD
	occurredTo?: string;
	eraLabel?: string;
}

/** `/api/journals/{id}/export` with the selection as query parameters. */
export function journalExportUrl(journalId: string, selection: ExportSelection = {}): string {
	const params = new URLSearchParams();
	for (const entryId of selection.entryIds ?? []) params.append('entry_id', entryId);
	if (selection.occurredFrom) params.set('occurred_from', selection.occurredFrom);
	if (selection.occurredTo) params.set('occurred_to', selection.occurredTo);
	if (selection.eraLabel) params.set('era_label', selection.eraLabel);
	const query = params.toString();
	return `/api/journals/${journalId}/export${query ? `?${query}` : ''}`;
}

export function entryExportUrl(entryId: string): string {
	return `/api/entries/${entryId}/export`;
}

/** A filename this instance actually produced. Anything else is a header worth ignoring. */
const SAFE_FILENAME = /^[A-Za-z0-9._-]+$/;

function filenameFrom(response: Response, fallbackName: string): string {
	const header = response.headers.get('content-disposition') ?? '';
	const match = /filename="([^"]+)"/.exec(header);
	const candidate = match?.[1];
	return candidate && SAFE_FILENAME.test(candidate) ? candidate : fallbackName;
}

async function detailFrom(response: Response): Promise<string> {
	try {
		const body = (await response.json()) as { detail?: unknown };
		if (typeof body.detail === 'string' && body.detail.length > 0) return body.detail;
	} catch {
		// Fall through to the generic message below.
	}
	return strings.errors.generic;
}

/**
 * Fetch an archive and hand it to the browser as a download.
 *
 * A blob rather than `window.location = url`: navigating away would tear down the service
 * worker's page and, on iOS, can drop the session cookie's `SameSite` context. The object URL
 * is revoked in a `finally` — an un-revoked one pins the whole archive in memory for the life
 * of the tab.
 */
export async function downloadArchive(
	url: string,
	fallbackName: string,
	fetchFn: typeof fetch = fetch
): Promise<void> {
	let response: Response;
	try {
		response = await fetchFn(url, { credentials: 'same-origin' });
	} catch {
		throw new ApiError(0, strings.errors.offline);
	}

	if (!response.ok) {
		throw new ApiError(response.status, await detailFrom(response));
	}

	const filename = filenameFrom(response, fallbackName);
	const blob = await response.blob();
	const objectUrl = URL.createObjectURL(blob);
	try {
		const anchor = document.createElement('a');
		anchor.href = objectUrl;
		anchor.download = filename;
		document.body.appendChild(anchor);
		anchor.click();
		anchor.remove();
	} finally {
		URL.revokeObjectURL(objectUrl);
	}
}
