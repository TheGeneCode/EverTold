import type { AdminDevice, AdminLink, AdminPerson } from '$lib/api/admin';
import { strings } from '$lib/strings';

/**
 * Pure presentation logic for the Steward's screens: these functions choose which piece of
 * copy applies, they never author it. `now` is injectable so the tests need no clock
 * mocking, mirroring the `describeHealth` split.
 */

const dateFormat = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'long' });

function formatDate(value: string): string {
	return dateFormat.format(new Date(value));
}

/** Whether two instants fall on the same calendar day in the viewer's timezone. */
function sameDay(a: Date, b: Date): boolean {
	return (
		a.getFullYear() === b.getFullYear() &&
		a.getMonth() === b.getMonth() &&
		a.getDate() === b.getDate()
	);
}

export function roleLabel(person: AdminPerson): string {
	if (person.is_steward || person.role === 'steward') return strings.admin.roleSteward;
	return person.role === 'journaler' ? strings.admin.roleJournaler : strings.admin.roleViewer;
}

/**
 * The people list's one-line summary: `AdminPersonOut` only carries the coarse
 * `latest_link_state`, never a real link record, so this must never fabricate one to feed
 * `linkStatusLabel` — that function formats `expires_at` with `Intl.DateTimeFormat`, which
 * throws on the empty/placeholder date a fake link would carry (pinned in
 * `linkStatusLabel`'s own tests below). A person's own page has the real record and dates.
 */
export function personLinkSummary(state: AdminPerson['latest_link_state']): string {
	switch (state) {
		case null:
			return strings.admin.linkNone;
		case 'used':
			return strings.admin.linkUsed;
		case 'expired':
			return strings.admin.linkExpired;
		case 'active':
			return strings.admin.linkWaiting;
	}
}

export function linkStatusLabel(link: AdminLink | null, now: Date = new Date()): string {
	if (link === null) return strings.admin.linkNone;
	if (link.state === 'used' || link.used_at !== null) return strings.admin.linkUsed;
	// Expiry is exclusive, matching the backend: `expires_at === now` is already gone.
	if (link.state === 'expired' || new Date(link.expires_at).getTime() <= now.getTime()) {
		return strings.admin.linkExpired;
	}
	return strings.admin.linkActive(formatDate(link.expires_at));
}

export function lastSeenLabel(device: AdminDevice, now: Date = new Date()): string {
	const seen = new Date(device.last_seen_at);
	if (sameDay(seen, now)) return strings.admin.lastSeenToday;

	const yesterday = new Date(now);
	// A calendar-day comparison, not a 24-hour one: 23:30 yesterday seen at 00:30 today is
	// "yesterday" to a human, however few hours ago it was.
	yesterday.setDate(yesterday.getDate() - 1);
	if (sameDay(seen, yesterday)) return strings.admin.lastSeenYesterday;

	return strings.admin.lastSeenOn(formatDate(device.last_seen_at));
}

export function deviceStatusLabel(device: AdminDevice, now: Date = new Date()): string {
	return device.revoked_at !== null ? strings.admin.deviceRevoked : lastSeenLabel(device, now);
}

// Journalers first — they are why the family is here — then viewers, then the Steward, who
// needs their own row least often.
const ROLE_ORDER: Record<AdminPerson['role'], number> = { journaler: 0, viewer: 1, steward: 2 };

function roleRank(person: AdminPerson): number {
	return person.is_steward ? ROLE_ORDER.steward : ROLE_ORDER[person.role];
}

export function sortPeople(people: AdminPerson[]): AdminPerson[] {
	return [...people].sort(
		(a, b) => roleRank(a) - roleRank(b) || a.display_name.localeCompare(b.display_name)
	);
}
