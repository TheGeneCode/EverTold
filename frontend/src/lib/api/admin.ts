import { ApiError, request } from '#lib/api/client.ts';
import { strings } from '#lib/strings.ts';

/** Mirrors `PersonJournalOut`. `relation` is what `journal_id` could never tell you. */
export interface PersonJournal {
	journal_id: string;
	journal_title: string;
	journaler_display_name: string;
	relation: 'writes' | 'reads';
	/** Retired because its writer was removed. Gone from every Viewer's app; entries and export intact. */
	retired: boolean;
}

/** Mirrors `AdminPersonOut` in backend/src/evertold/api/schemas/admin.py. */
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
	/** When a Steward took them out of the family, or null. Only `listPeople(true)` returns
	 *  anyone with this set. */
	removed_at: string | null;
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

/** Mirrors `GivenJournalOut`. Its `link` is null when the person is already signed in somewhere. */
export interface GivenJournal {
	person: AdminPerson;
	link: IssuedLink | null;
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

/** Mirrors `RemovalImpactOut`. What removing this person would do — read before the control. */
export interface RemovalImpact {
	person_id: string;
	display_name: string;
	writes_journal_id: string | null;
	writes_journal_title: string | null;
	entry_count: number;
	reader_count: number;
	reads_count: number;
	device_count: number;
	blocked: 'last_steward' | 'self' | null;
}

export function listPeople(includeRemoved = false, fetchFn?: typeof fetch): Promise<AdminPerson[]> {
	const query = includeRemoved ? '?include_removed=true' : '';
	return request<AdminPerson[]>(`/admin/people${query}`, { fetchFn });
}

export function fetchRemovalImpact(
	personId: string,
	fetchFn?: typeof fetch
): Promise<RemovalImpact> {
	return request<RemovalImpact>(`/admin/people/${personId}/removal-impact`, { fetchFn });
}

/** Take somebody out of the family. Reversible — deletes nothing. Returns them with
 *  `removed_at` set, so the caller re-renders from the response rather than guessing. */
export function removePerson(personId: string): Promise<AdminPerson> {
	return request<AdminPerson>(`/admin/people/${personId}`, { method: 'DELETE' });
}

export function restorePerson(personId: string): Promise<AdminPerson> {
	return request<AdminPerson>(`/admin/people/${personId}/restore`, { method: 'POST' });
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
 * Give somebody who already exists a journal of their own — the Steward who also writes, or a
 * Viewer starting one after years of reading.
 *
 * `link` is null when the person already has a live device session: there is nothing to send,
 * and the journal reaches them through the app they already hold.
 */
export function giveJournal(personId: string, journalTitle?: string): Promise<GivenJournal> {
	return request<GivenJournal>(`/admin/people/${personId}/journal`, {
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

export function revokeDevice(deviceId: string): Promise<AdminDevice> {
	return request<AdminDevice>(`/admin/devices/${deviceId}`, { method: 'DELETE' });
}

export function renameDevice(deviceId: string, label: string): Promise<AdminDevice> {
	return request<AdminDevice>(`/admin/devices/${deviceId}`, {
		method: 'PATCH',
		body: { label }
	});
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
