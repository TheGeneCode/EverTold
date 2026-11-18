import type { AdminDevice, AdminPerson } from '#lib/api/admin.ts';
import { strings } from '#lib/strings.ts';

/**
 * Whether this person can already open Evertold somewhere. Mirrors
 * `people/service.py::has_live_device` — `revoked_at === null` and nothing else, for the same
 * reason: a quiet session is still the phone in their hand.
 */
export function hasLiveDevice(devices: AdminDevice[]): boolean {
	return devices.some((device) => device.revoked_at === null);
}

/**
 * The sentence under "A journal of their own".
 *
 * The control is offered to anyone who doesn't write one yet, which is three different people:
 * the Steward who looks after the family, the Viewer who has been reading somebody else's
 * journal, and somebody holding nothing at all. One sentence cannot be true of all three, and
 * the Steward's was the only one ever written.
 *
 * Steward wins over reader when somebody is both: it is the more defining thing about them on
 * this screen, and `roles` orders journaler → viewer → steward for a different purpose.
 */
export function promotionExplain(person: AdminPerson): string {
	if (person.roles.includes('steward')) {
		return strings.admin.giveJournalExplainSteward(person.display_name);
	}
	if (person.roles.includes('viewer')) {
		return strings.admin.giveJournalExplainReader(person.display_name);
	}
	return strings.admin.giveJournalExplainNobody(person.display_name);
}

/**
 * What the Steward should expect to have to do afterwards, said *before* they tap.
 *
 * A person with a live device needs nothing sent; a person without one gets a link. Telling
 * them after the fact would be a surprise either way round.
 */
export function promotionDelivery(person: AdminPerson, devices: AdminDevice[]): string {
	return hasLiveDevice(devices)
		? strings.admin.giveJournalHasDevice(person.display_name)
		: strings.admin.giveJournalNeedsDevice(person.display_name);
}
