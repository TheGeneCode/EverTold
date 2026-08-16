import { ApiError, request } from '$lib/api/client';
import { strings } from '$lib/strings';

/** Mirrors `PersonJournalOut`. `relation` is what `journal_id` could never tell you. */
export interface PersonJournal {
	journal_id: string;
	journal_title: string;
	journaler_display_name: string;
	relation: 'writes' | 'reads';
}

/** Mirrors `AdminPersonOut` in backend/src/evertold/api/schemas.py. */
export interface AdminPerson {
	id: string;
	display_name: string;
	is_steward: boolean;
	email: string | null;
	/** Every role they hold, most-defining first. A person may hold two or three. */
	roles: ('steward' | 'journaler' | 'viewer')[];
	/** The *primary* role, by the historical steward-first cascade. Sorts the people list;
	 *  describe a person with `roles`. */
	role: 'steward' | 'journaler' | 'viewer';
	/** The journal that primary role concerns. Prefer `writtenJournalId` / `readJournals`. */
	journal_id: string | null;
	device_count: number;
	latest_link_state: 'active' | 'used' | 'expired' | null;
	nudge: boolean;
	digest: boolean;
	answered: boolean;
	asked: boolean;
	/** Every journal they write or may read. Use this, not `journal_id`. */
	journals: PersonJournal[];
	/** Which app they open first, or null for "work it out". */
	default_surface: 'admin' | 'journal' | 'feed' | null;
}

/** Mirrors `LinkOut`. Deliberately carries NO token and NO url. */
export interface AdminLink {
	id: string;
	purpose: 'claim' | 'invite';
	state: 'active' | 'used' | 'expired';
	created_at: string;
	expires_at: string;
	used_at: string | null;
}

/** Mirrors `IssuedLinkOut`. The only shape that ever carries a live url. */
export interface IssuedLink {
	id: string;
	purpose: 'claim' | 'invite';
	url: string;
	expires_at: string;
}

/** Mirrors `NewPersonOut`. */
export interface NewPerson {
	person: AdminPerson;
	link: IssuedLink;
}

/** Mirrors `DeviceOut`. */
export interface AdminDevice {
	id: string;
	label: string;
	created_at: string;
	last_seen_at: string;
	revoked_at: string | null;
	is_current: boolean;
}

/** Mirrors `AudienceOut`. */
export interface AdminAudience {
	id: string;
	journal_id: string;
	name: string;
	member_ids: string[];
	is_default: boolean;
	shared_entry_count: number;
}

/** Mirrors `PersonGrantOut`. One journal this person has been granted read access to. */
export interface PersonGrant {
	journal_id: string;
	journal_title: string;
	journaler_display_name: string;
	journaler_person_id: string;
}

export function listPeople(fetchFn?: typeof fetch): Promise<AdminPerson[]> {
	return request<AdminPerson[]>('/admin/people', { fetchFn });
}

export function createJournaler(input: {
	display_name: string;
	email?: string;
}): Promise<NewPerson> {
	return request<NewPerson>('/admin/people/journaler', { method: 'POST', body: input });
}

export function createViewer(input: {
	display_name: string;
	journal_id: string;
	audience_ids: string[];
	email?: string;
}): Promise<NewPerson> {
	return request<NewPerson>('/admin/people/viewer', { method: 'POST', body: input });
}

export function listPersonGrants(personId: string, fetchFn?: typeof fetch): Promise<PersonGrant[]> {
	return request<PersonGrant[]>(`/admin/people/${personId}/grants`, { fetchFn });
}

/**
 * Give somebody who already exists a journal of their own — the Steward who also writes.
 *
 * Returns the same `NewPerson` shape the two create flows return, one-time link included, so
 * the caller can hand it to `holdIssued` exactly as `routes/admin/+page.svelte` does.
 */
export function giveJournal(personId: string, journalTitle?: string): Promise<NewPerson> {
	return request<NewPerson>(`/admin/people/${personId}/journal`, {
		method: 'POST',
		body: journalTitle ? { journal_title: journalTitle } : {}
	});
}

/**
 * Give an existing person read access to one more journal.
 *
 * `audience_ids` is deliberately omitted: the server defaults them into the journal's
 * standing audience, which is the same thing `routes/admin/+page.svelte::addViewer` does by
 * hand when creating a Viewer. Sending an empty array would mean something else entirely —
 * granted, but in no group, so nothing to read.
 *
 * Returns the person's full grant list, so callers re-render from the response.
 */
export function grantJournal(personId: string, journalId: string): Promise<PersonGrant[]> {
	return request<PersonGrant[]>(`/admin/people/${personId}/grants`, {
		method: 'POST',
		body: { journal_id: journalId }
	});
}

export function revokeJournal(personId: string, journalId: string): Promise<PersonGrant[]> {
	return request<PersonGrant[]>(`/admin/people/${personId}/grants/${journalId}`, {
		method: 'DELETE'
	});
}

/** `null` clears the choice back to "work it out from what they hold". */
export function setDefaultSurface(
	personId: string,
	surface: 'admin' | 'journal' | 'feed' | null
): Promise<AdminPerson> {
	return request<AdminPerson>(`/admin/people/${personId}/surface`, {
		method: 'PATCH',
		body: { default_surface: surface }
	});
}

export function listLinks(personId: string, fetchFn?: typeof fetch): Promise<AdminLink[]> {
	return request<AdminLink[]>(`/admin/people/${personId}/links`, { fetchFn });
}

export function issueLink(personId: string, purpose: 'claim' | 'invite'): Promise<IssuedLink> {
	return request<IssuedLink>(`/admin/people/${personId}/links`, {
		method: 'POST',
		body: { purpose }
	});
}

export function listDevices(personId: string, fetchFn?: typeof fetch): Promise<AdminDevice[]> {
	return request<AdminDevice[]>(`/admin/people/${personId}/devices`, { fetchFn });
}

export function revokeDevice(deviceId: string): Promise<void> {
	return request<void>(`/admin/devices/${deviceId}`, { method: 'DELETE' });
}

export function listAudiences(journalId: string, fetchFn?: typeof fetch): Promise<AdminAudience[]> {
	return request<AdminAudience[]>(`/admin/journals/${journalId}/audiences`, { fetchFn });
}

export function createAudience(journalId: string, name: string): Promise<AdminAudience> {
	return request<AdminAudience>(`/admin/journals/${journalId}/audiences`, {
		method: 'POST',
		body: { name }
	});
}

export function updateAudience(
	audienceId: string,
	patch: { name?: string; member_ids?: string[] }
): Promise<AdminAudience> {
	return request<AdminAudience>(`/admin/audiences/${audienceId}`, {
		method: 'PATCH',
		body: patch
	});
}

export function deleteAudience(audienceId: string): Promise<void> {
	return request<void>(`/admin/audiences/${audienceId}`, { method: 'DELETE' });
}

/** `null` clears the standing default, which is a real (if discouraged) state. */
export function setDefaultAudience(journalId: string, audienceId: string | null): Promise<void> {
	return request<void>(`/admin/journals/${journalId}/default-audience`, {
		method: 'PUT',
		body: { audience_id: audienceId }
	});
}

/**
 * Renders a claim URL as a QR code and returns a `data:` URI for `<img src>`.
 *
 * The URL goes in the POST body, never the request line, because it carries the raw token
 * in its fragment. A `data:` URI rather than `URL.createObjectURL` — an object URL would
 * need manual revocation and leaks on every re-render.
 */
export async function qrUrl(url: string, fetchFn: typeof fetch = fetch): Promise<string> {
	// Hand-rolled rather than routed through `request()` because the response is SVG text,
	// not JSON — but it still fails as an `ApiError`, so callers have one error type here
	// like everywhere else.
	let response: Response;
	try {
		response = await fetchFn('/api/admin/links/qr', {
			method: 'POST',
			credentials: 'same-origin',
			headers: { 'content-type': 'application/json' },
			body: JSON.stringify({ url })
		});
	} catch {
		throw new ApiError(0, strings.errors.offline);
	}
	if (!response.ok) throw new ApiError(response.status, strings.errors.generic);
	return `data:image/svg+xml,${encodeURIComponent(await response.text())}`;
}
