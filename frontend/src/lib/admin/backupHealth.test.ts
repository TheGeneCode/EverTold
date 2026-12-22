import { describe, expect, it } from 'vitest';
import { ageLabel, banner, remedy, targetSummary, tone } from '#lib/admin/backupHealth.ts';
import { strings } from '#lib/strings.ts';
import type { BackupStatus, BackupTarget } from '#lib/api/adminBackups.ts';

function target(overrides: Partial<BackupTarget> = {}): BackupTarget {
	return {
		target: 'restic',
		staleness: 'fresh',
		ok: true,
		finished_at: '2026-08-01T12:00:00Z',
		age_seconds: 300,
		threshold_seconds: 3600,
		repository: null,
		error: null,
		...overrides
	};
}

function status(overrides: Partial<BackupStatus> = {}): BackupStatus {
	return {
		targets: [target({ target: 'litestream' }), target({ target: 'restic' })],
		overall: 'fresh',
		...overrides
	};
}

describe('tone', () => {
	it('maps fresh to ok', () => {
		expect(tone('fresh')).toBe('ok');
	});

	it('maps late to warn', () => {
		expect(tone('late')).toBe('warn');
	});

	it('maps stale to alarm', () => {
		expect(tone('stale')).toBe('alarm');
	});

	it('maps missing to alarm', () => {
		expect(tone('missing')).toBe('alarm');
	});
});

describe('ageLabel', () => {
	it('says never for null', () => {
		expect(ageLabel(null)).toBe(strings.admin.backupNeverRunAge);
	});

	it('says just now for seconds under 60', () => {
		expect(ageLabel(30)).toBe(strings.admin.backupAgeJustNow);
	});

	it('rounds down and says 1 minute for 90 seconds', () => {
		const label = ageLabel(90);
		expect(label).toContain('1');
		expect(label.toLowerCase()).toContain('minute');
	});

	it('says 1 hour for 3700 seconds', () => {
		const label = ageLabel(3700);
		expect(label).toContain('1');
		expect(label.toLowerCase()).toContain('hour');
	});

	it('says 2 days for 200000 seconds', () => {
		const label = ageLabel(200000);
		expect(label).toContain('2');
		expect(label.toLowerCase()).toContain('day');
	});
});

describe('targetSummary', () => {
	it('returns litestream copy when fresh', () => {
		const t = target({
			target: 'litestream',
			staleness: 'fresh',
			finished_at: '2026-08-01T12:00:00Z'
		});
		const now = new Date('2026-08-01T12:05:00Z');

		const summary = targetSummary(t, now);

		expect(summary).toBe(strings.admin.backupLitestreamFresh('5 minutes ago'));
	});

	it('returns litestream stale copy when stale', () => {
		const t = target({
			target: 'litestream',
			staleness: 'stale',
			finished_at: '2026-08-01T12:00:00Z'
		});
		const now = new Date('2026-08-01T14:00:00Z');

		const summary = targetSummary(t, now);

		expect(summary.toLowerCase()).not.toContain('continuous');
	});

	it('names litestream never run when finished_at is null', () => {
		const t = target({ target: 'litestream', finished_at: null });

		const summary = targetSummary(t);

		expect(summary.toLowerCase()).toContain('never');
	});
});

describe('banner', () => {
	it('returns null when overall is fresh', () => {
		const st = status({ overall: 'fresh' });

		expect(banner(st)).toBeNull();
	});

	it('names the worst target when stale', () => {
		const st = status({
			overall: 'stale',
			targets: [
				target({ target: 'litestream', staleness: 'fresh' }),
				target({ target: 'restic', staleness: 'stale' })
			]
		});

		const result = banner(st);

		expect(result).toContain(strings.admin.backupNameRestic);
	});

	it('names litestream when it is worst', () => {
		const st = status({
			overall: 'stale',
			targets: [
				target({ target: 'litestream', staleness: 'stale' }),
				target({ target: 'restic', staleness: 'fresh' })
			]
		});

		const result = banner(st);

		expect(result).toContain(strings.admin.backupNameLitestream);
	});

	it('names the missing target', () => {
		const st = status({
			overall: 'missing',
			targets: [
				target({ target: 'litestream', staleness: 'fresh' }),
				target({ target: 'restic', staleness: 'missing' })
			]
		});

		const result = banner(st);

		expect(result).toContain(strings.admin.backupNameRestic);
	});
});

describe('remedy', () => {
	it('returns null when overall is fresh', () => {
		const st = status({ overall: 'fresh' });

		expect(remedy(st)).toBeNull();
	});

	it('returns a string when stale', () => {
		const st = status({
			overall: 'stale',
			targets: [target({ staleness: 'stale' })]
		});

		const result = remedy(st);

		expect(result).not.toBeNull();
		expect(typeof result).toBe('string');
	});

	it('returns restic remedy for restic worst target', () => {
		const st = status({
			overall: 'stale',
			targets: [
				target({ target: 'litestream', staleness: 'fresh' }),
				target({ target: 'restic', staleness: 'stale' })
			]
		});

		const result = remedy(st);

		expect(result).toBe(strings.admin.backupRemedyRestic);
	});

	it('returns litestream remedy for litestream worst target', () => {
		const st = status({
			overall: 'stale',
			targets: [
				target({ target: 'litestream', staleness: 'stale' }),
				target({ target: 'restic', staleness: 'fresh' })
			]
		});

		const result = remedy(st);

		expect(result).toBe(strings.admin.backupRemedyLitestream);
	});
});

describe('ageLabel boundaries', () => {
	it('says just now at exactly 0 seconds', () => {
		expect(ageLabel(0)).toBe(strings.admin.backupAgeJustNow);
	});

	it('says just now at 59 seconds (one below the minute boundary)', () => {
		expect(ageLabel(59)).toBe(strings.admin.backupAgeJustNow);
	});

	it('switches to minutes at exactly 60 seconds', () => {
		const label = ageLabel(60);
		expect(label).not.toBe(strings.admin.backupAgeJustNow);
		expect(label).toContain('1');
		expect(label.toLowerCase()).toContain('minute');
	});

	it('stays in minutes at 3599 seconds (one below the hour boundary)', () => {
		const label = ageLabel(3599);
		expect(label.toLowerCase()).toContain('minute');
	});

	it('switches to hours at exactly 3600 seconds', () => {
		const label = ageLabel(3600);
		expect(label).toContain('1');
		expect(label.toLowerCase()).toContain('hour');
	});

	it('stays in hours at 86399 seconds (one below the day boundary)', () => {
		const label = ageLabel(86399);
		expect(label.toLowerCase()).toContain('hour');
	});

	it('switches to days at exactly 86400 seconds', () => {
		const label = ageLabel(86400);
		expect(label).toContain('1');
		expect(label.toLowerCase()).toContain('day');
	});
});

describe('targetSummary restic phrasing asymmetry', () => {
	it('does not append "ago" for a non-fresh restic target ("No snapshot for X" reads badly with it)', () => {
		const t = target({
			target: 'restic',
			staleness: 'stale',
			finished_at: '2026-08-01T12:00:00Z'
		});
		const now = new Date('2026-08-04T12:00:00Z');

		const summary = targetSummary(t, now);

		expect(summary.toLowerCase()).not.toContain('ago');
	});

	it('does append "ago" for a non-fresh litestream target', () => {
		const t = target({
			target: 'litestream',
			staleness: 'stale',
			finished_at: '2026-08-01T12:00:00Z'
		});
		const now = new Date('2026-08-04T12:00:00Z');

		const summary = targetSummary(t, now);

		expect(summary.toLowerCase()).toContain('ago');
	});
});

describe('worstTarget tie-break (via banner/remedy)', () => {
	it('favors the first target in array order when both are equally stale', () => {
		const st = status({
			overall: 'stale',
			targets: [
				target({ target: 'litestream', staleness: 'stale' }),
				target({ target: 'restic', staleness: 'stale' })
			]
		});

		expect(banner(st)).toContain(strings.admin.backupNameLitestream);
		expect(remedy(st)).toBe(strings.admin.backupRemedyLitestream);
	});

	it('favors whichever equally-stale target is first even when restic leads the array', () => {
		const st = status({
			overall: 'stale',
			targets: [
				target({ target: 'restic', staleness: 'stale' }),
				target({ target: 'litestream', staleness: 'stale' })
			]
		});

		expect(banner(st)).toContain(strings.admin.backupNameRestic);
		expect(remedy(st)).toBe(strings.admin.backupRemedyRestic);
	});

	it('picks the strictly-worse severity over array position (restic late, litestream stale)', () => {
		const st = status({
			overall: 'stale',
			targets: [
				target({ target: 'restic', staleness: 'late' }),
				target({ target: 'litestream', staleness: 'stale' })
			]
		});

		expect(remedy(st)).toBe(strings.admin.backupRemedyLitestream);
	});

	it('banner and remedy are both null for an empty targets array even if overall is not fresh', () => {
		const st = status({ overall: 'stale', targets: [] });

		expect(banner(st)).toBeNull();
		expect(remedy(st)).toBeNull();
	});
});
