import type { AdminDevice, AdminLink, AdminPerson, PersonJournal } from '$lib/api/admin';
import { strings } from '$lib/strings';

/**
 * Pure presentation logic for the Steward's screens: these functions choose which piece of
 * copy applies, they never author it. `now` is injectable so the tests need no clock
 * mocking, mirroring the `describeHealth` split.
 */

const dateFormat = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'long' });

export function formatDate(value: string): string {
	return dateFormat.format(new Date(value));
}

/** Whole calendar days between `value` and `now`, in the viewer's timezone: 0 for today, 1 for
 * yesterday, negative for a date not yet reached. Shared by device rows (`lastSeenLabel`) and
 * `admin/emailHealth.ts`'s job status labels, so the two screens never grow two ways of
 * bucketing "how long ago" from the same underlying date math. */
export function daysSince(value: string, now: Date = new Date()): number {
	const then = new Date(value);
	const startOfThen = new Date(then.getFullYear(), then.getMonth(), then.getDate());
	const startOfNow = new Date(now.getFullYear(), now.getMonth(), now.getDate());
	return Math.round((startOfNow.getTime() - startOfThen.getTime()) / 86_400_000);
}

/**
 * What this person is to the family, in as many words as it takes.
 *
 * A list, not a choice. `roleLabel` used to return one label from a cascade that checked
 * `is_steward` first, so a Steward who also wrote a journal read as "Helper" on every screen
 * and their journal was nowhere — `docs/FUTURE-IDEAS.md` item 1's most visible symptom.
 *
 * Falls back to the singular `role` for a response that predates `roles`, so a cached page or
 * an older server never renders a blank.
 */
export function roleLabel(person: AdminPerson): string {
	const roles = person.roles?.length ? person.roles : [person.role];
	const labels = roles.map((role) => {
		if (role === 'steward') return strings.admin.roleSteward;
		return role === 'journaler' ? strings.admin.roleJournaler : strings.admin.roleViewer;
	});
	return strings.admin.roleJoin(labels);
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
	// A calendar-day comparison, not a 24-hour one: 23:30 yesterday seen at 00:30 today is
	// "yesterday" to a human, however few hours ago it was.
	const days = daysSince(device.last_seen_at, now);
	if (days === 0) return strings.admin.lastSeenToday;
	if (days === 1) return strings.admin.lastSeenYesterday;

	return strings.admin.lastSeenOn(formatDate(device.last_seen_at));
}

export function deviceStatusLabel(device: AdminDevice, now: Date = new Date()): string {
	return device.revoked_at !== null ? strings.admin.deviceRevoked : lastSeenLabel(device, now);
}

// Journalers first — they are why the family is here — then viewers, then the Steward, who
// needs their own row least often.
const ROLE_ORDER: Record<AdminPerson['role'], number> = { journaler: 0, viewer: 1, steward: 2 };

/**
 * Rank on the *most-defining* role they hold, which is the first entry of `roles` —
 * `people/service.py::person_roles` orders them `journaler, viewer, steward` to match
 * `ROLE_ORDER` here, precisely so a Steward who also writes sorts with the writers rather
 * than to the bottom of the list where nobody looks for them.
 */
function roleRank(person: AdminPerson): number {
	const primary = person.roles?.[0] ?? person.role;
	return ROLE_ORDER[primary];
}

export function sortPeople(people: AdminPerson[]): AdminPerson[] {
	return [...people].sort(
		(a, b) => roleRank(a) - roleRank(b) || a.display_name.localeCompare(b.display_name)
	);
}

/** The journal this person *writes*, or null. Never a journal they were merely invited to. */
export function writtenJournalId(person: AdminPerson | null): string | null {
	return person?.journals?.find((entry) => entry.relation === 'writes')?.journal_id ?? null;
}

/** Journals this person may *read*. Empty for somebody who only writes. */
export function readJournals(person: AdminPerson | null): PersonJournal[] {
	return person?.journals?.filter((entry) => entry.relation === 'reads') ?? [];
}
