import { daysSince, formatDate } from '#lib/admin/people.ts';
import { strings } from '#lib/strings.ts';

/** When the Transcriber last called, in the Steward's words. `null` means it never has. */
export function helperSeenLabel(lastContactAt: string | null, now: Date = new Date()): string {
	if (lastContactAt === null) return strings.adminVoice.helperNeverSeen;
	const days = daysSince(lastContactAt, now);
	// `<= 0`: a server clock slightly ahead of this device must not name tomorrow's date.
	if (days <= 0) return strings.adminVoice.helperSeenToday;
	if (days === 1) return strings.adminVoice.helperSeenYesterday;
	return strings.adminVoice.helperSeenOn(formatDate(lastContactAt));
}
