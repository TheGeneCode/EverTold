import type { BackupStaleness, BackupStatus, BackupTarget } from '#lib/api/adminBackups.ts';
import { strings } from '#lib/strings.ts';

/**
 * Pure presentation logic for the Steward's backups screen: these functions choose which
 * piece of copy applies, they never author it. `now` is injectable so tests need no clock
 * mocking, mirroring `#lib/admin/emailHealth.ts`'s split.
 */

export type Tone = 'ok' | 'warn' | 'alarm';

const LITESTREAM = 'litestream';
const RESTIC = 'restic';

//: Worst-first, matching the backend's own ordering (`evertold.ops.backup_status._SEVERITY`).
const SEVERITY: Record<BackupStaleness, number> = { fresh: 0, late: 1, stale: 2, missing: 3 };

/** Visual weight for a target's state. `late` is a warning; `stale` and `missing` are both
 *  alarms — a backup that has never run is not less urgent than one that stopped. */
export function tone(staleness: BackupStaleness): Tone {
	if (staleness === 'fresh') return 'ok';
	if (staleness === 'late') return 'warn';
	return 'alarm';
}

/** Human duration from seconds: "4 minutes", "18 hours", "3 days". Rounds down, never
 *  shows "0 minutes" (says "just now"). */
export function ageLabel(seconds: number | null): string {
	if (seconds === null) return strings.admin.backupNeverRunAge;
	if (seconds < 60) return strings.admin.backupAgeJustNow;
	const minutes = Math.floor(seconds / 60);
	if (minutes < 60) return strings.admin.backupAgeMinutes(minutes);
	const hours = Math.floor(minutes / 60);
	if (hours < 24) return strings.admin.backupAgeHours(hours);
	const days = Math.floor(hours / 24);
	return strings.admin.backupAgeDays(days);
}

function secondsSince(finishedAt: string, now: Date): number {
	return Math.max(Math.floor((now.getTime() - new Date(finishedAt).getTime()) / 1000), 0);
}

/** `ageLabel` plus " ago" — except "just now", which already reads fine standing alone
 *  ("last change just now" vs. the double-word "last change just now ago"). */
function agoPhrase(seconds: number): string {
	const label = ageLabel(seconds);
	return seconds < 60 ? label : `${label} ago`;
}

/** "Copied continuously — last change 4 minutes ago" / "No snapshot for 3 days". Plain
 *  language, no jargon: the Steward is family, not an operator. */
export function targetSummary(target: BackupTarget, now: Date = new Date()): string {
	if (target.finished_at === null) {
		return target.target === LITESTREAM
			? strings.admin.backupLitestreamNeverRun
			: strings.admin.backupResticNeverRun;
	}
	const seconds = secondsSince(target.finished_at, now);
	const age = agoPhrase(seconds);
	if (target.target === LITESTREAM) {
		return target.staleness === 'fresh'
			? strings.admin.backupLitestreamFresh(age)
			: strings.admin.backupLitestreamStale(age);
	}
	return target.staleness === 'fresh'
		? strings.admin.backupResticFresh(age)
		: strings.admin.backupResticStale(ageLabel(seconds));
}

function targetName(target: string): string {
	return target === LITESTREAM
		? strings.admin.backupNameLitestream
		: strings.admin.backupNameRestic;
}

function worstTarget(targets: BackupTarget[]): BackupTarget | null {
	if (targets.length === 0) return null;
	return targets.reduce((worst, next) =>
		SEVERITY[next.staleness] > SEVERITY[worst.staleness] ? next : worst
	);
}

/** The single banner line, from `overall`. Returns null when everything is fresh — a
 *  healthy screen must be quiet, or the banner stops meaning anything. */
export function banner(status: BackupStatus): string | null {
	if (status.overall === 'fresh') return null;
	const worst = worstTarget(status.targets);
	if (worst === null) return null;
	const name = targetName(worst.target);
	if (worst.staleness === 'missing') return strings.admin.backupBannerMissing(name);
	if (worst.staleness === 'stale') return strings.admin.backupBannerStale(name);
	return strings.admin.backupBannerLate(name);
}

/** What to actually do about it, per worst target. Names the target and the fix
 *  ("the desktop PC may be asleep — wake it and check back tomorrow"). */
export function remedy(status: BackupStatus): string | null {
	if (status.overall === 'fresh') return null;
	const worst = worstTarget(status.targets);
	if (worst === null) return null;
	return worst.target === RESTIC
		? strings.admin.backupRemedyRestic
		: strings.admin.backupRemedyLitestream;
}
