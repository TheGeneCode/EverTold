import type { AdminDevice, AdminLink, AdminPerson, PersonJournal } from '#lib/api/admin.ts';
import { strings } from '#lib/strings.ts';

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
 * and their journal was nowhere — the most visible symptom of
 * `plans/complete/15 - multi-role-people/`.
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

/** A device list split for display: what the person can use now, and what is history. */
export interface PartitionedDevices {
	live: AdminDevice[];
	previous: AdminDevice[];
}

/**
 * Split the device list into live devices and signed-out history.
 *
 * A revoked row can never come back and cannot be renamed or revoked again, so it belongs
 * behind a disclosure rather than inline — `BACKLOG.md` item 8. The server keeps returning
 * every row (it is the audit view, and `sync_op.device_session_id` means none of them can
 * ever be deleted); this is a presentation split and nothing more.
 *
 * Order is preserved from the server, which sorts newest-created first
 * (`people/service.py::list_devices`), so each list stays newest-first.
 */
export function partitionDevices(devices: readonly AdminDevice[]): PartitionedDevices {
	return {
		live: devices.filter((device) => device.revoked_at === null),
		previous: devices.filter((device) => device.revoked_at !== null)
	};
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

/**
 * Journals this person may *read*, right now. Empty for somebody who only writes.
 *
 * `retired` entries are excluded, not marked: a journal is retired because its Journaler was
 * removed, which already took it out of that Viewer's switcher and feed
 * (`journals/service.py::list_journals` filters the same column), so naming it here states
 * access the Viewer does not have. The Steward's grants section below already agrees —
 * `api/admin/people.py::_person_grants` drops the same rows server-side. The entry stays in
 * `person.journals` so the *removed Journaler's* own page can still resolve its export link.
 *
 * Restoring the Journaler un-retires the journal and the label returns on its own: the `Grant`
 * is never deleted, only the journal's `retired_at` is stamped.
 */
export function readJournals(person: AdminPerson | null): PersonJournal[] {
	return person?.journals?.filter((entry) => entry.relation === 'reads' && !entry.retired) ?? [];
}

/**
 * Every relationship this person has to a journal, in the order the person page has always
 * shown them: what they write, then what they read (`journals`-array order, never re-sorted —
 * see `readJournals`), then whether they steward the family. Named after the specific
 * journal(s) involved, never the bare "the journal" `roleLabel` used to say — that read fine
 * when a family had exactly one journal, but says nothing once a Viewer's `journals` can name
 * several.
 *
 * Empty for somebody who holds a role with nothing to name yet — a Viewer whose last grant was
 * revoked, for instance. Callers that need a line of text even then fall back to `roleLabel`.
 */
export function relationshipLabels(person: AdminPerson): string[] {
	const labels: string[] = [];
	if (writtenJournalId(person)) labels.push(strings.admin.writesJournal);
	for (const entry of readJournals(person)) {
		labels.push(strings.admin.readsJournal(entry.journaler_display_name));
	}
	if (person.is_steward) labels.push(strings.admin.isSteward);
	return labels;
}

/**
 * The lines that describe this person, never empty.
 *
 * `relationshipLabels` returns `[]` for somebody with a role but nothing to name — a Viewer
 * whose last grant was revoked, or one whose only grant is now retired. Both screens need a
 * sentence there, and it must not be `roleViewer` ("Reads the journal"), which is precisely
 * the claim that is false for them.
 *
 * The `journals`-array check is the distinction that matters: an array that is present and
 * carries no live read is a person we *know* reads nothing. An array missing entirely is a
 * stale or older-server payload where we know only the role — `roleLabel` is the honest answer
 * to that, and stays the fallback.
 */
export function personRelationshipLines(person: AdminPerson): string[] {
	const labels = relationshipLabels(person);
	if (labels.length > 0) return labels;
	const roles = person.roles?.length ? person.roles : [person.role];
	if (person.journals !== undefined && roles.includes('viewer')) {
		return [strings.admin.readsNothing];
	}
	return [roleLabel(person)];
}

/**
 * The people list's one-line role summary: `personRelationshipLines`, joined. The person's own
 * page renders the same lines as a list, so the row and the page never describe somebody
 * differently.
 */
export function personSummary(person: AdminPerson): string {
	return strings.admin.roleJoin(personRelationshipLines(person));
}
